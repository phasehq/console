"""Bounded, idempotent audit-event ingestion for Agent proxies.

Writes are serialized per Workflow and deduplicated by event ID. The batch commits before the
202, so no acknowledged event is lost if Redis is down.
"""

from __future__ import annotations

from datetime import timedelta
from io import BytesIO
import math
import re

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from djangorestframework_camel_case.render import CamelCaseJSONRenderer
from rest_framework import exceptions, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.auth import AgentAPIAuthentication, AgentUser
from api.models import (
    Agent,
    AgentEvent,
    AgentToken,
    AgentWorkflow,
    AgentWorkflowGrant,
    AgentWorkflowMembership,
)
from api.throttling import PlanBasedRateThrottle
from api.utils.access.middleware import IsIPAllowed
from api.utils.access.permissions import (
    account_can_access_workflow,
    role_has_global_access,
    role_has_permission,
)
from api.utils.agent_config.access_policy import (
    CREDENTIAL_MINTING,
    EFFECTS,
    USER_CLASSES,
    PolicyError,
    validate_match,
)
from api.utils.agents import hash_agent_token_lookup
from api.utils.rest import _parse_auth_token
from api.views.agents.base import (
    UNSTORABLE_CHARACTERS as _UNSTORABLE_CHARACTERS,
    AgentCaller,
    AgentJSONParser,
    AgentRuntimeError,
    SCHEMA_VERSION,
    _read_caller,
    authentication_error_response,
    error_response,
    exception_error_response,
    read_envelope,
    resolve_runtime_caller,
)


# A proxy learns that its access ended only at its next config refresh.
_LATE_UPLOAD_WINDOW = timedelta(minutes=10)
# It serves calls until that refresh, and its clock is not the Console's.
_LATE_EVENT_GRACE = timedelta(seconds=60)
# Only the Console sets this: the detail a proxy sends never keeps it.
_RECEIVED_LATE = "received_after_access_ended"
_IN_USE_BEFORE_END = timedelta(minutes=2)

_MAX_BODY_BYTES = 1024 * 1024
_MAX_BATCH_SIZE = 250
_MAX_DETAIL_KEYS = 16
_MAX_DETAIL_VALUE_LENGTH = 512
_MAX_PATH_LENGTH = 4096
_MAX_BIGINT = (1 << 63) - 1
_MAX_POSITIVE_INTEGER = (1 << 31) - 1

_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:/-]+$")
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")

# Event types only the Console writes, which a proxy may not report.
_CONSOLE_EVENT_TYPES = frozenset(
    {
        "app_secrets",
        "connection_configuration_error",
        "credential_release",
        "credential_resolution_error",
    }
)
# So a proxy cannot take an id the Console derives for its own events first.
_CONSOLE_EVENT_ID_PREFIX = "console-"
# The detail members the CLI sends, as the parser spells them, by the kind of
# value each holds. ``rule`` is checked on its own. Any other member is
# dropped, so an event stores nothing the Console does not know how to read.
_DETAIL_TEXT = frozenset(
    {
        "aws_sigv4_failure",
        "capture",
        "class",
        "connection_id",
        "connection_name",
        "harness",
        "labels",
        "method",
        "mode",
        "operation",
        "path",
        "placeholders",
        "scope",
        "severity",
        "where",
    }
)
_DETAIL_NUMBERS = frozenset(
    {
        "inventory_hits",
        "placeholder_count",
        "replaced_count",
        "rule_alerts",
        "rule_redactions",
        "scrubbed_values",
        "signed_findings",
        "window_seconds",
    }
)
# Numbers that count something, so never below zero. ``repeats`` is how many
# identical calls the CLI left out since its last row of the kind.
_DETAIL_COUNTS = frozenset({"repeats"})
_DETAIL_FLAGS = frozenset({"placeholders_capped"})

# What every runtime call carries, then the batch itself.
_TOP_LEVEL_FIELDS = {
    "schema_version",
    "workflow_id",
    "client",
    "run",
    "harness_label",
    "batch_id",
    "events",
}
_EVENT_FIELDS = {
    "event_id",
    "created_at",
    "grant_id",
    "event_type",
    "protocol",
    "method",
    "host",
    "port",
    "path",
    "provider",
    "status_code",
    "proxy_decision",
    "outcome",
    "latency_ms",
    "credential_action",
    "bytes_in",
    "bytes_out",
    "reason",
    "detail",
}


class BoundedAgentEventJSONParser(AgentJSONParser):
    """Camel-case parser that caps the decoded request before JSON parsing."""

    # Each event is checked field by field, and what it does not keep is dropped.
    refuse_unstorable_text = False

    def parse(self, stream, media_type=None, parser_context=None):
        body = stream.read(_MAX_BODY_BYTES + 1)
        if len(body) > _MAX_BODY_BYTES:
            raise AgentRuntimeError(
                "agent_event_body_too_large",
                f"Event batches must not exceed {_MAX_BODY_BYTES} bytes.",
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )
        return super().parse(
            BytesIO(body), media_type=media_type, parser_context=parser_context
        )


def _may_still_run(account, workflow):
    """Whether the person behind a caller may run the Workflow, as every
    runtime call checks it. The memberships that the Agent's or the
    Workflow's own deletion ended with it still count."""

    deleted = [
        moment
        for moment in (workflow.deleted_at, workflow.agent.deleted_at)
        if moment is not None
    ]
    if not deleted:
        return account_can_access_workflow(
            account, workflow, "create", resource="AgentSessions"
        )
    if (
        account is None
        or account.deleted_at is not None
        or str(account.organisation_id) != str(workflow.organisation_id)
        or not role_has_permission(account.role, "create", "AgentSessions")
    ):
        return False
    if role_has_global_access(account.role):
        return True
    return AgentWorkflowMembership.objects.filter(
        Q(deleted_at__isnull=True) | Q(deleted_at__in=deleted),
        Q(agent_membership__deleted_at__isnull=True)
        | Q(agent_membership__deleted_at__in=deleted),
        workflow=workflow,
        agent_membership__agent=workflow.agent,
        agent_membership__member=account,
    ).exists()


def _access_ended_at(caller):
    """When the caller's access to its Workflow ended, if its proxy's last
    upload is still taken: at most ``_LATE_UPLOAD_WINDOW`` ago, and only
    because the Agent was disabled or deleted, the Workflow deleted, or the
    Agent token expired or retired. None in every other case."""

    workflow, token = caller.workflow, caller.agent_token
    agent = workflow.agent
    if agent.status not in (Agent.ACTIVE, Agent.DISABLED) or (
        token is not None and str(token.workflow_id) != str(workflow.id)
    ):
        return None
    now = timezone.now()
    ends = [agent.deleted_at, workflow.deleted_at]
    if agent.status == Agent.DISABLED:
        # A later save moves updated_at, so the Agent must have been in use then.
        seen = agent.last_seen_at
        if seen is None or seen < agent.updated_at - _IN_USE_BEFORE_END:
            return None
        ends.append(agent.updated_at)
    if token is not None:
        ends.append(token.deleted_at)
        if token.expires_at is not None and token.expires_at <= now:
            ends.append(token.expires_at)
    ends = [end for end in ends if end is not None]
    if (
        not ends
        or now - min(ends) > _LATE_UPLOAD_WINDOW
        or str(agent.organisation_id) != str(workflow.organisation_id)
        or workflow.organisation.deleted_at is not None
        or not _may_still_run(caller.human_account, workflow)
    ):
        return None
    return min(ends)


class _AgentEventAuthentication(AgentAPIAuthentication):
    """The runtime's authentication, except that an Agent token whose access
    ended lately gets in with the refusal it had: the events view takes its
    proxy's last upload and refuses anything else with that refusal."""

    def _authenticate_agent(self, auth_token, auth):
        try:
            return super()._authenticate_agent(auth_token, auth)
        except exceptions.AuthenticationFailed as refusal:
            _, token_value = _parse_auth_token(auth_token)
            token = (
                AgentToken.objects.select_related(
                    "workflow__agent__organisation", "created_by__role"
                )
                .filter(token=hash_agent_token_lookup(token_value))
                .first()
            )
            if token is None:
                raise
            agent = token.workflow.agent
            caller = AgentCaller(
                organisation=agent.organisation,
                workflow=token.workflow,
                agent_token=token,
            )
            if _access_ended_at(caller) is None:
                raise
            auth.update(
                {
                    "agent": agent,
                    "agent_token": token,
                    "workflow": token.workflow,
                    "organisation": agent.organisation,
                    "org_only": True,
                    "access_ended": refusal,
                }
            )
            return AgentUser(agent), auth


class _AgentEventAPIView(APIView):
    authentication_classes = [_AgentEventAuthentication]
    permission_classes = [IsAuthenticated, IsIPAllowed]
    throttle_classes = [PlanBasedRateThrottle]
    parser_classes = [BoundedAgentEventJSONParser]
    renderer_classes = [CamelCaseJSONRenderer]

    def handle_exception(self, exc):
        if isinstance(exc, AgentRuntimeError):
            return error_response(exc)
        if response := authentication_error_response(exc):
            return response
        return exception_error_response(exc)


def _invalid(message, *, index=None, field=None, code="invalid_agent_event_batch"):
    details = {}
    if index is not None:
        details["event_index"] = index
    if field is not None:
        details["field"] = field
    raise AgentRuntimeError(code, message, details=details)


def _strict_fields(value, allowed, *, index=None):
    if not isinstance(value, dict):
        _invalid(
            (
                "Each event must be an object."
                if index is not None
                else "Body must be an object."
            ),
            index=index,
        )
    unknown = sorted(set(value) - allowed)
    if unknown:
        # A name with a lone surrogate cannot be sent back in the reply.
        named = not _UNSTORABLE_CHARACTERS.search(unknown[0])
        _invalid(
            "Unknown fields are not accepted.",
            index=index,
            field=unknown[0] if named else None,
            code="unknown_agent_event_field",
        )


def _string(
    event,
    field,
    *,
    index,
    maximum,
    required=False,
    default="",
    identifier=False,
    control_safe=False,
    without_query=False,
):
    value = event.get(field, default)
    if value is None and not required:
        return default
    if not isinstance(value, str) or (required and not value):
        _invalid(
            f"{field} must be a{' non-empty' if required else ''} string.",
            index=index,
            field=field,
        )
    if len(value) > maximum:
        _invalid(
            f"{field} exceeds its {maximum}-character limit.",
            index=index,
            field=field,
        )
    if identifier and value and not _ID_PATTERN.fullmatch(value):
        _invalid(
            f"{field} contains unsupported characters.", index=index, field=field
        )
    if (identifier or control_safe) and _CONTROL_CHARACTERS.search(value):
        _invalid(f"{field} contains control characters.", index=index, field=field)
    if without_query:
        value = _path(value)
    if _UNSTORABLE_CHARACTERS.search(value):
        _invalid(
            f"{field} contains unsupported characters.", index=index, field=field
        )
    return value


def _integer(
    event,
    field,
    *,
    index,
    default=None,
    minimum=0,
    maximum=_MAX_POSITIVE_INTEGER,
):
    value = event.get(field, default)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        _invalid(f"{field} must be an integer.", index=index, field=field)
    if value < minimum or value > maximum:
        _invalid(
            f"{field} is outside the supported range.", index=index, field=field
        )
    return value


def _policy_rule(value):
    """The rule that stopped a call, as the proxy reports it, cut to the parts
    this Console knows: an effect and one class or match. None when it has no
    such part."""

    if not isinstance(value, dict):
        return None
    rule = {}
    if value.get("effect") in EFFECTS:
        rule["effect"] = value["effect"]
    targets = {}
    if value.get("class") in (*USER_CLASSES, CREDENTIAL_MINTING):
        targets["class"] = value["class"]
    if "match" in value:
        try:
            targets["match"] = validate_match(value["match"], "rule.match")
        except PolicyError:
            pass
    # A rule has one target; two cannot be shown as one rule.
    if len(targets) == 1:
        rule.update(targets)
    return rule or None


def _path(value):
    """A path without its query string, which can carry a credential."""

    return value.split("?", 1)[0]


def _whole_number(item):
    return isinstance(item, int) and not isinstance(item, bool)


def _known_detail(key, item):
    """Whether a detail member is one the CLI sends, holding its kind of value."""

    if key == "rule":
        return isinstance(item, (str, dict))
    if key in _DETAIL_TEXT:
        return isinstance(item, str)
    if key in _DETAIL_NUMBERS:
        return _whole_number(item)
    if key in _DETAIL_COUNTS:
        return _whole_number(item) and item >= 0
    return key in _DETAIL_FLAGS and item is True


def _unstorable(item):
    """Whether a detail value holds text the database cannot store."""

    if isinstance(item, str):
        return bool(_UNSTORABLE_CHARACTERS.search(item))
    if isinstance(item, dict):
        item = list(item.values())
    return isinstance(item, list) and any(_unstorable(part) for part in item)


def _detail(event, *, index):
    """A flat object of short scalar values for an event's metadata.

    ``rule`` is the only field that may be an object, and only the parts of it
    this Console knows are kept. Only the members the CLI sends are kept.
    """

    value = event.get("detail")
    if value is None:
        return {}
    if not isinstance(value, dict):
        _invalid("detail must be an object.", index=index, field="detail")
    if len(value) > _MAX_DETAIL_KEYS:
        _invalid(
            f"detail must not have more than {_MAX_DETAIL_KEYS} keys.",
            index=index,
            field="detail",
        )
    for key, item in value.items():
        if len(key) > 64 or not _ID_PATTERN.fullmatch(key):
            _invalid(
                "detail keys must be identifiers of at most 64 characters.",
                index=index,
                field="detail",
            )
        if key == "rule" and not isinstance(item, str):
            # The proxy resends a refused batch for good, so a rule from another
            # CLI version is cut to what this Console reads, never refused.
            value = {**value, "rule": _policy_rule(item)}
        elif isinstance(item, str):
            limit = _MAX_PATH_LENGTH if key == "path" else _MAX_DETAIL_VALUE_LENGTH
            if len(item) > limit:
                _invalid(
                    f"detail.{key} must not exceed {limit} characters.",
                    index=index,
                    field="detail",
                )
        elif isinstance(item, float) and not math.isfinite(item):
            _invalid(
                "detail must contain finite JSON numbers.",
                index=index,
                field="detail",
            )
        elif item is not None and not isinstance(item, (bool, int, float)):
            _invalid(
                "detail values must be strings, numbers, booleans or null.",
                index=index,
                field="detail",
            )
    kept = {
        key: _path(item) if key == "path" else item
        for key, item in value.items()
        if _known_detail(key, item)
    }
    for key, item in kept.items():
        if _unstorable(item):
            _invalid(
                f"detail.{key} contains unsupported characters.",
                index=index,
                field="detail",
            )
    return kept


def _timestamp(event, *, index):
    value = event.get("created_at")
    if not isinstance(value, str):
        _invalid(
            "created_at must be an ISO-8601 string.",
            index=index,
            field="created_at",
        )
    try:
        parsed = parse_datetime(value)
    except ValueError:
        parsed = None
    if parsed is None or timezone.is_naive(parsed):
        _invalid(
            "created_at must include a valid timezone offset.",
            index=index,
            field="created_at",
        )
    # A time ahead of the Console's would sort above every newer event. It is
    # stored as now rather than refused: the proxy keeps resending a refused batch.
    return min(parsed, timezone.now())


def _validate_event(event, index):
    _strict_fields(event, _EVENT_FIELDS, index=index)
    event_id = _string(
        event,
        "event_id",
        index=index,
        maximum=128,
        required=True,
        identifier=True,
    )
    if event_id.startswith(_CONSOLE_EVENT_ID_PREFIX):
        _invalid(
            "event_id uses a prefix only the Console writes.",
            index=index,
            field="event_id",
        )
    grant_id = event.get("grant_id")
    if grant_id is not None:
        grant_id = _string(
            event,
            "grant_id",
            index=index,
            maximum=128,
            required=True,
            identifier=True,
        )
    proxy_decision = _string(
        event,
        "proxy_decision",
        index=index,
        maximum=32,
        required=True,
        identifier=True,
    )
    if proxy_decision not in dict(AgentEvent.DECISION_CHOICES):
        _invalid(
            "proxy_decision is not supported.",
            index=index,
            field="proxy_decision",
        )
    event_type = _string(
        event,
        "event_type",
        index=index,
        maximum=64,
        required=True,
        identifier=True,
    )
    if event_type in _CONSOLE_EVENT_TYPES:
        _invalid(
            "event_type names an event only the Console records.",
            index=index,
            field="event_type",
        )

    return {
        "event_id": event_id,
        "proxy_created_at": _timestamp(event, index=index),
        "grant_id": grant_id,
        "event_type": event_type,
        "protocol": _string(
            event,
            "protocol",
            index=index,
            maximum=32,
            required=True,
            identifier=True,
        ),
        "method": _string(
            event, "method", index=index, maximum=32, identifier=True
        ),
        "host": _string(
            event,
            "host",
            index=index,
            maximum=512,
            required=True,
            control_safe=True,
        ),
        "port": _integer(
            event, "port", index=index, minimum=1, maximum=65535
        ),
        "path": _string(
            event,
            "path",
            index=index,
            maximum=_MAX_PATH_LENGTH,
            without_query=True,
        ),
        "provider": _string(
            event,
            "provider",
            index=index,
            maximum=64,
            required=True,
            identifier=True,
        ),
        "status_code": _integer(
            event, "status_code", index=index, minimum=0, maximum=999
        ),
        "proxy_decision": proxy_decision,
        "outcome": _string(
            event, "outcome", index=index, maximum=32, identifier=True
        ),
        "latency_ms": _integer(event, "latency_ms", index=index),
        "credential_action": _string(
            event,
            "credential_action",
            index=index,
            maximum=64,
            identifier=True,
        ),
        "bytes_in": _integer(
            event, "bytes_in", index=index, default=0, maximum=_MAX_BIGINT
        ),
        "bytes_out": _integer(
            event, "bytes_out", index=index, default=0, maximum=_MAX_BIGINT
        ),
        "reason": _string(event, "reason", index=index, maximum=512),
        "detail": _detail(event, index=index),
    }


def validate_event_batch(data):
    _strict_fields(data, _TOP_LEVEL_FIELDS)
    schema_version = data.get("schema_version")
    if isinstance(schema_version, bool) or schema_version != SCHEMA_VERSION:
        raise AgentRuntimeError(
            "unsupported_schema_version",
            "schemaVersion 1 is required.",
            details={"supported": [SCHEMA_VERSION]},
        )
    batch_id = data.get("batch_id")
    if (
        not isinstance(batch_id, str)
        or not 8 <= len(batch_id) <= 128
        or not _ID_PATTERN.fullmatch(batch_id)
    ):
        _invalid(
            "batchId must be an 8-128 character URL-safe identifier.",
            field="batch_id",
        )
    events = data.get("events")
    if not isinstance(events, list) or not events:
        _invalid("events must be a non-empty array.", field="events")
    if len(events) > _MAX_BATCH_SIZE:
        raise AgentRuntimeError(
            "agent_event_batch_too_large",
            f"Event batches must contain at most {_MAX_BATCH_SIZE} events.",
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
        )
    return batch_id, [
        _validate_event(event, index) for index, event in enumerate(events)
    ]


def _grant_connections(workflow, events):
    grant_ids = {event["grant_id"] for event in events if event["grant_id"]}
    if not grant_ids:
        return {}
    # This names the Connection an event belongs to; it gives no access. A
    # grant that expired or was removed is still the right one for the calls
    # made under it, and so is one whose Connection has since been deleted.
    # The proxy sends an event after the call it describes, so any grant of
    # the caller's own Workflow is accepted, ended or not.
    grants = AgentWorkflowGrant.objects.filter(
        id__in=grant_ids,
        workflow=workflow,
        organisation=workflow.organisation_id,
    ).values_list("id", "connection_id")
    mapping = {str(grant_id): connection_id for grant_id, connection_id in grants}
    missing = sorted(
        str(grant_id)
        for grant_id in grant_ids
        if str(grant_id) not in mapping
    )
    if missing:
        # Do not disclose whether the ID exists in another Workflow or tenant.
        raise AgentRuntimeError(
            "agent_event_grant_not_found",
            "An event references a grant outside this Agent Workflow.",
            status.HTTP_404_NOT_FOUND,
            details={
                "event_indexes": [
                    index
                    for index, event in enumerate(events)
                    if event["grant_id"] is not None
                    and str(event["grant_id"]) in missing
                ]
            },
        )
    return mapping


def persist_event_batch(caller, events, *, after_access_ended=False):
    """Persist one validated batch and return ``(accepted, duplicates)``.

    ``after_access_ended`` stores the last upload of a caller whose access
    ended, each row marked so.
    """

    active = {
        "deleted_at__isnull": True,
        "agent__deleted_at__isnull": True,
        "agent__status": Agent.ACTIVE,
    }
    with transaction.atomic():
        # Serializing per Workflow makes accepted/duplicate counts exact even
        # when a proxy retries the same batch concurrently.
        try:
            workflow = AgentWorkflow.objects.select_for_update(of=("self",)).get(
                pk=caller.workflow.pk, **({} if after_access_ended else active)
            )
        except AgentWorkflow.DoesNotExist as exc:
            raise AgentRuntimeError(
                "agent_access_revoked",
                "The Agent or its Workflow is no longer active.",
                status.HTTP_401_UNAUTHORIZED,
            ) from exc

        grant_connections = _grant_connections(workflow, events)
        event_ids = [event["event_id"] for event in events]
        existing_ids = set(
            AgentEvent.objects.filter(
                workflow=workflow, event_id__in=event_ids
            ).values_list("event_id", flat=True)
        )
        seen = set()
        duplicates = 0
        rows = []
        arrived = timezone.now()
        for event in events:
            event_id = event["event_id"]
            if event_id in existing_ids or event_id in seen:
                duplicates += 1
                continue
            seen.add(event_id)
            event_data = dict(event)
            grant_id = event_data.pop("grant_id")
            # No event is older than its Workflow. A time that says so would
            # sort below everything a member looks at, and one from before the
            # calendar starts could not be read back at all, so it is stored
            # as the time it arrived.
            if event_data["proxy_created_at"] < workflow.created_at:
                event_data["proxy_created_at"] = arrived
            if after_access_ended:
                event_data["detail"] = {**event_data["detail"], _RECEIVED_LATE: True}
            rows.append(
                AgentEvent(
                    organisation_id=workflow.organisation_id,
                    agent_id=workflow.agent_id,
                    workflow=workflow,
                    connection_id=(
                        grant_connections.get(str(grant_id)) if grant_id else None
                    ),
                    run=caller.run,
                    **event_data,
                )
            )

        if rows:
            AgentEvent.objects.bulk_create(rows, batch_size=_MAX_BATCH_SIZE)
        return len(rows), duplicates


def _ended_caller(request, workflow_id, *, client, run):
    """The caller as ``resolve_caller`` reads it, without its checks. None
    when the upload names a Workflow that is not the caller's to name."""

    auth = request.auth
    organisation = auth.get("organisation")
    rows = {"token_id": None, "member_id": None, "client": client, "run": run}
    if auth.get("auth_type") == "Agent":
        token = auth.get("agent_token")
        if token is None or (
            workflow_id and str(workflow_id) != str(token.workflow_id)
        ):
            return None
        return _read_caller(
            organisation, token.workflow_id, **{**rows, "token_id": token.pk}
        )
    member = auth.get("org_member")
    if (
        auth.get("auth_type") != "User"
        or member is None
        or not workflow_id
        or not isinstance(workflow_id, str)
    ):
        return None
    return _read_caller(
        organisation,
        workflow_id,
        **{**rows, "member_id": member.pk},
        user_token=auth.get("user_token"),
    )


class AgentRuntimeEventsView(_AgentEventAPIView):
    """POST ``/v1/agents/runtime/events/``.

    A caller whose access ended lately may still upload what its proxy
    recorded until then. Anything else such a caller sends gets the refusal
    it would have had.
    """

    refusal = None

    def perform_authentication(self, request):
        super().perform_authentication(request)
        self.refusal = (request.auth or {}).get("access_ended")
        if self.refusal is not None and request.method != "POST":
            raise self.refusal

    def handle_exception(self, exc):
        if self.refusal is not None and isinstance(
            exc, (AgentRuntimeError, exceptions.APIException)
        ):
            exc = self.refusal
        return super().handle_exception(exc)

    def post(self, request):
        try:
            caller = resolve_runtime_caller(request, run_required=True)
            batch_id, events = validate_event_batch(request.data)
            accepted, duplicates = persist_event_batch(caller, events)
        except AgentRuntimeError as exc:
            if exc.code != "agent_access_revoked":
                raise
            if self.refusal is None:
                self.refusal = exc
            batch_id, accepted, duplicates = self._post_after_access_ended(request)
        return Response(
            {
                "schema_version": SCHEMA_VERSION,
                "batch_id": batch_id,
                "accepted": accepted,
                "duplicates": duplicates,
            },
            status=status.HTTP_202_ACCEPTED,
        )

    def _post_after_access_ended(self, request):
        workflow_id, client, run = read_envelope(request.data, run_required=True)
        caller = _ended_caller(request, workflow_id, client=client, run=run)
        ended_at = None if caller is None else _access_ended_at(caller)
        if ended_at is None:
            raise self.refusal
        batch_id, events = validate_event_batch(request.data)
        # An event dated before its Workflow would be stored as dated on arrival.
        if any(
            not caller.workflow.created_at
            <= event["proxy_created_at"]
            <= ended_at + _LATE_EVENT_GRACE
            for event in events
        ):
            raise self.refusal
        accepted, duplicates = persist_event_batch(
            caller, events, after_access_ended=True
        )
        return batch_id, accepted, duplicates
