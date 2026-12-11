"""The REST contract consumed by the Phase proxy and SDK.

No call depends on an earlier one: each is authenticated by its token alone and
says which Workflow it is for.
"""

from collections.abc import Mapping
from datetime import timedelta
import json
import re
from urllib.parse import quote, urlencode

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from djangorestframework_camel_case.render import CamelCaseJSONRenderer
from djangorestframework_camel_case.util import camelize
from nacl.encoding import RawEncoder
from nacl.hash import blake2b
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.auth import AgentAPIAuthentication
from api.models import (
    Agent,
    AgentConnection,
    AgentRequest,
    AgentWorkflow,
    AgentWorkflowGrant,
    AuditEvent,
    ProviderCredentials,
)
from api.throttling import PlanBasedRateThrottle
from api.utils.access.middleware import IsIPAllowed
from api.utils.audit_logging import get_actor_info, log_audit_event
from api.utils.rest import get_resolver_request_meta
from api.utils.agent_access import (
    DurationError,
    applied_access,
    requested_duration,
)
from api.utils.agents import (
    REQUEST_LIFETIME,
    close_agent_request,
    expire_overdue_requests,
    file_action_request,
)
from api.utils.agent_config import (
    CLIENT_MATCHER_SCHEMA_VERSION,
    ConfigCompatibilityError,
    ConfigRegistryError,
    get_config_registry,
    is_app_service,
    is_custom_service,
)
from api.utils.request_actions import (
    CREDENTIAL_TEXT as _CREDENTIAL_TEXT,
    ActionError,
    action_handler,
    fit_title,
    has_format_character,
)
from api.utils.request_actions.agent_connections import _grant_changed
from api.views.agents.base import (
    AgentJSONParser,
    AgentRuntimeError,
    SCHEMA_VERSION,
    authentication_error_response,
    current_caller,
    error_response,
    exception_error_response,
    require_workflow_permission,
    resolve_caller,
    resolve_runtime_caller,
)
from api.views.agents.runtime import (
    compose_context,
    client_can_enforce,
    negotiate_client,
    prepare_workflow,
    record_releases,
    resolve_runtime_capabilities,
    resolve_workflow_config,
)


_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")
_REQUEST_SERVICE_TYPE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
# Request bodies and query strings arrive snake_cased by the camelCase parser
# and middleware, so only snake_case names need handling here.
_REQUEST_FIELDS = frozenset(
    {
        "schema_version",
        "workflow_id",
        "kind",
        "service_type",
        "credential_provider",
        "credential_name",
        "credential_id",
        "connection_id",
        "markdown",
        "dedup_key",
        "related_request_id",
        "title",
        "action",
        "duration_seconds",
    }
)
# A request that carries an action names its target there.
_PACKAGED_TARGET_FIELDS = (
    "service_type",
    "credential_provider",
    "credential_name",
    "credential_id",
    "connection_id",
)
_MAX_REQUEST_MARKDOWN = 20000


def _packaged_request_title(kind, name):
    """The title of a request for a packaged service, which carries no action."""

    name = name or "a Connection"
    if kind == AgentRequest.SETUP:
        return fit_title(f"Add Connection: {name}")
    return fit_title(f"Update the credential for {name}")

_MAX_REQUEST_TITLE = 120
_TITLE_CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_MAX_PENDING_REQUESTS = 20
# How long a denial answers a repeated ask before the human can be asked again
_DENIAL_COOLDOWN = timedelta(hours=1)
_REQUEST_PAGE_SIZE = 100


class AgentRuntimeAPIView(APIView):
    authentication_classes = [AgentAPIAuthentication]
    permission_classes = [IsAuthenticated, IsIPAllowed]
    throttle_classes = [PlanBasedRateThrottle]
    parser_classes = [AgentJSONParser]
    renderer_classes = [CamelCaseJSONRenderer]

    def handle_exception(self, exc):
        if isinstance(exc, AgentRuntimeError):
            return error_response(exc)
        if response := authentication_error_response(exc):
            return response
        return exception_error_response(exc)


class ProviderRulesJSONRenderer(CamelCaseJSONRenderer):
    """Leaves the keys of a manifest's data maps as written.

    They are provider names, not schema keys, and the client looks them up exactly.
    """

    json_underscoreize = {
        **CamelCaseJSONRenderer.json_underscoreize,
        "ignore_fields": ("operations",),
    }


class AgentIdentityView(AgentRuntimeAPIView):
    """Return the workflow-scoped identity represented by an Agent token."""

    def get(self, request):
        if request.auth.get("auth_type") != "Agent":
            raise AgentRuntimeError(
                "agent_identity_forbidden",
                "Agent identity is available only to Agent tokens.",
                status.HTTP_403_FORBIDDEN,
            )

        agent = request.auth["agent"]
        workflow = request.auth["workflow"]
        organisation = request.auth["organisation"]
        return Response(
            {
                "schema_version": SCHEMA_VERSION,
                "principal_type": "agent",
                "agent": {"id": str(agent.id), "name": agent.name},
                "workflow": {
                    "id": str(workflow.id),
                    "name": workflow.name,
                },
                "organization": {
                    "id": str(organisation.id),
                    "name": organisation.name,
                },
            }
        )


def _same_request_target(
    agent_request,
    *,
    kind,
    connection,
    service_type,
    credential_provider,
    credential_name,
    credential_id=None,
    related_request_id=None,
    action=None,
    duration_seconds=None,
):
    """Whether a request reusing a dedupKey asks for the same thing. A value the
    Agent left out is not compared: what the Console filled in may have changed."""

    if (
        duration_seconds is not None
        and agent_request.duration_seconds != duration_seconds
    ):
        return False
    if action or agent_request.action:
        return (
            agent_request.action == action
            and agent_request.kind == kind
            and str(agent_request.related_request_id or "")
            == str(related_request_id or "")
        )
    stored = [
        agent_request.kind,
        agent_request.related_request_id,
        agent_request.service_type,
    ]
    requested = [kind, related_request_id, service_type]
    if kind != AgentRequest.SETUP:
        stored.append(agent_request.connection_id)
        requested.append(getattr(connection, "id", None))
    if agent_request.status != AgentRequest.APPROVED:
        # Fulfilling a request replaces these with the credential a member
        # chose, so they say what was asked only until then.
        for was, asked in (
            (agent_request.credential_provider, credential_provider),
            (agent_request.credential_name, credential_name),
        ):
            if asked not in (None, ""):
                stored.append(was)
                requested.append(asked)
        if kind != AgentRequest.SETUP:
            stored.append(agent_request.credential_id)
            requested.append(credential_id)
    return [str(value or "") for value in stored] == [
        str(value or "") for value in requested
    ]


def _answers_repeated_ask(agent_request, now):
    """Whether an earlier request with this dedupKey answers a repeated ask."""

    if agent_request.status == AgentRequest.PENDING:
        return True
    if agent_request.status == AgentRequest.APPROVED:
        if agent_request.action:
            # An action changes something a member can undo, so once carried
            # out it answers nothing: the same ask reaches a member again.
            return False
        if agent_request.kind == AgentRequest.CREDENTIAL_UPDATE:
            # A credential can stop working again after it was replaced.
            return False
        # An approval answers only while the access it gave is in force. Once
        # that expires or a member takes it away, the same ask has to reach a
        # member again.
        return bool(
            agent_request.grant_id
            and AgentWorkflowGrant.objects.active(now)
            .filter(id=agent_request.grant_id)
            .exists()
        )
    return bool(
        agent_request.status == AgentRequest.DENIED
        and agent_request.resolved_at
        and agent_request.resolved_at > now - _DENIAL_COOLDOWN
    )


def _out_of_date(agent_request):
    if agent_request.action:
        return action_handler(agent_request.action).out_of_date(agent_request)
    # What fulfilling a credential update checks before it swaps the credential.
    connection = agent_request.connection
    baseline = (agent_request.progress or {}).get("baseline_authentication_id")
    return (
        connection is None
        or connection.deleted_at is not None
        or connection.state != AgentConnection.ACTIVE
        or connection.authentication_id is None
        or not baseline
        or str(connection.authentication_id) != str(baseline)
        or _grant_changed(agent_request)
    )


def _close_if_out_of_date(requests, now, target):
    """Cancel the pending request that would answer this ask when it can no longer
    be approved as it was made, so that the ask is filed again."""

    with transaction.atomic():
        agent_request = (
            requests.select_for_update(of=("self",)).order_by("-created_at").first()
        )
        if (
            agent_request is not None
            and agent_request.status == AgentRequest.PENDING
            and (
                agent_request.action
                or agent_request.kind == AgentRequest.CREDENTIAL_UPDATE
            )
            and _same_request_target(agent_request, **target)
            and _out_of_date(agent_request)
        ):
            close_agent_request(agent_request, AgentRequest.CANCELLED, now)


_PROGRESS_FIELDS = frozenset({
    "revision", "stage", "credential_id", "credential_name",
    "credential_provider", "credential_revision", "connection_id", "grant_id",
})
# ``follow_on_request_id``: the pending request that carries the part of an
# approved request its approver could not decide.
_RESOLUTION_FIELDS = _PROGRESS_FIELDS | frozenset(
    {"runtime_action", "follow_on_request_id"}
)


def _safe_request_metadata(value, allowed_fields):
    """The allowlisted identifier fields of saved request state."""

    if not isinstance(value, Mapping):
        return {}
    return {
        key: item
        for key, item in value.items()
        if key in allowed_fields and isinstance(item, str)
    }


def _request_queryset(caller):
    return AgentRequest.objects.filter(
        workflow=caller.workflow,
        organisation=caller.organisation,
    )


def _request_approval_url(agent_request):
    """Console page where a human reviews this request."""

    origins = settings.CORS_ALLOWED_ORIGINS
    origin = str(origins[0]).strip().rstrip("/") if origins else ""
    if not origin:
        return None
    organisation_path = quote(agent_request.organisation.name, safe="")
    # The console opens the same dialog for setup and credential replacement.
    query = urlencode({"request": str(agent_request.id), "action": "setup"})
    return f"{origin}/{organisation_path}/agents/requests?{query}"


# Only Agent and User tokens reach these views (AgentAPIAuthentication).
_PRINCIPAL_TYPES = (
    ("Agent", "agent", "agent"),
    ("User", "user", "org_member"),
)


def _caller_identity(request, caller):
    """Ids of the caller's own organisation and principal, so a client can
    keep organisations apart."""

    identity = {"organisation": {"id": str(caller.organisation.id)}}
    auth_type = request.auth.get("auth_type")
    for wire_auth_type, principal_type, auth_key in _PRINCIPAL_TYPES:
        principal = request.auth.get(auth_key)
        if auth_type == wire_auth_type and principal is not None:
            identity["principal"] = {"type": principal_type, "id": str(principal.id)}
    return identity


# How many times a config is built when changes keep landing while it is
# being built.
_CONFIG_BUILDS = 3


def _confirmed_config(caller, build):
    """Build a Workflow's config and confirm it is still current before it is
    sent: the Agent and Workflow live, each grant it released still active,
    and the Workflow's generation unmoved, which every grant, Connection,
    policy, member and Agent change moves.

    A build that a change overtook is built again, once the caller's access
    has been checked as on a new call. Returns the generation the config was
    built at, with the config. Reading config never moves the generation.
    """

    for _ in range(_CONFIG_BUILDS):
        generation = (
            AgentWorkflow.objects.filter(pk=caller.workflow.pk)
            .values_list("config_generation", flat=True)
            .first()
        )
        config = build(caller)
        now = timezone.now()
        released = {
            connection["grant_id"]
            for connection in config["connections"]
            if connection["authorization"]["state"] == "allowed"
        }
        unchanged = AgentWorkflow.objects.filter(
            pk=caller.workflow.pk,
            deleted_at__isnull=True,
            agent__deleted_at__isnull=True,
            agent__status=Agent.ACTIVE,
            config_generation=generation,
        )
        if (
            AgentWorkflowGrant.objects.active(now).filter(id__in=released).count()
            == len(released)
            and unchanged.exists()
        ):
            return generation, config
        # Access that ended while the config was being built releases nothing.
        caller = current_caller(caller)
    raise AgentRuntimeError(
        "agent_config_changed",
        "This Workflow's Connections kept changing while its configuration "
        "was being built. Try again.",
        status.HTTP_409_CONFLICT,
        True,
    )


def _request_response(agent_request, *, cooldown=False):
    credential = agent_request.credential
    if credential is None and agent_request.connection_id:
        credential = agent_request.connection.authentication
    pending = agent_request.status == AgentRequest.PENDING
    payload = {
        "schema_version": SCHEMA_VERSION,
        "id": str(agent_request.id),
        "revision": str(agent_request.revision),
        "workflow_id": str(agent_request.workflow_id),
        "status": agent_request.status,
        "kind": agent_request.kind,
        "markdown": agent_request.markdown,
        "service_type": agent_request.service_type,
        "credential_provider": (
            credential.provider
            if credential and not pending
            else agent_request.credential_provider
        ),
        "credential_name": (
            credential.name
            if credential and not pending
            else agent_request.credential_name
        ),
        "connection_id": (
            str(agent_request.connection_id) if agent_request.connection_id else None
        ),
        "grant_id": str(agent_request.grant_id) if agent_request.grant_id else None,
        "credential_id": str(credential.id) if credential else None,
        "credential_revision": str(credential.revision) if credential else None,
        "progress": _safe_request_metadata(agent_request.progress, _PROGRESS_FIELDS),
        "resolution": _safe_request_metadata(
            agent_request.resolution, _RESOLUTION_FIELDS
        ),
        "related_request_id": (
            str(agent_request.related_request_id)
            if agent_request.related_request_id
            else None
        ),
        "resolution_note": agent_request.resolution_note,
        "resolved_at": agent_request.resolved_at,
        "request_expires_at": agent_request.expires_at,
        "created_at": agent_request.created_at,
        "updated_at": agent_request.updated_at,
    }
    payload["title"] = agent_request.title
    if agent_request.duration_seconds is not None:
        # How long the access this request ends in was asked to last.
        payload["duration_seconds"] = agent_request.duration_seconds
    access = applied_access(agent_request.applied_action)
    if agent_request.status == AgentRequest.APPROVED and access:
        # What was asked for and what the member granted.
        payload["access"] = access
    if agent_request.action:
        # Stored in the wire's own spelling; the renderer leaves it as it is.
        payload["action"] = agent_request.action
        if agent_request.applied_action:
            payload["applied_action"] = agent_request.applied_action
    runtime_action = (agent_request.resolution or {}).get("runtime_action")
    if agent_request.status == AgentRequest.APPROVED and runtime_action in {
        "retry", "restart_required"
    }:
        payload["runtime_action"] = runtime_action
    if agent_request.status == AgentRequest.PENDING:
        approval_url = _request_approval_url(agent_request)
        if approval_url:
            payload["approval_url"] = approval_url
    if cooldown:
        payload["cooldown"] = True
    return payload


def _request_reply(caller, agent_request, *, cooldown=False):
    """The request, for a caller who may read requests. Any other caller gets
    its id and status alone: being allowed to file or cancel a request does
    not read one."""

    try:
        require_workflow_permission(caller, "read", "AgentRequests")
    except AgentRuntimeError:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "id": str(agent_request.id),
            "status": agent_request.status,
        }
        if cooldown:
            payload["cooldown"] = True
        return payload
    return _request_response(agent_request, cooldown=cooldown)


def _audit_request(request, caller, agent_request, event_type, verb):
    """Record a change to a request in the organisation's audit log.

    The audit log names people and service accounts, so an Agent token is
    recorded as the member who made it, with the token and its Agent beside them.
    """

    actor_type, actor_id, actor_metadata = get_actor_info(request)
    if actor_type == "agent":
        member = caller.human_account
        actor_metadata = {
            "email": getattr(member.user, "email", ""),
            "username": getattr(member.user, "username", ""),
            "token": actor_metadata.get("token"),
            "agent": {"id": actor_id, "name": actor_metadata.get("name", "")},
            "workflow": actor_metadata.get("workflow"),
        }
        actor_type, actor_id = "user", str(member.id)
    requested = (agent_request.progress or {}).get("requested_title")
    ip_address, user_agent = get_resolver_request_meta(request)
    log_audit_event(
        organisation=caller.organisation,
        event_type=event_type,
        resource_type=AuditEvent.AGENT_REQUEST,
        resource_id=str(agent_request.id),
        actor_type=actor_type,
        actor_id=actor_id,
        actor_metadata=actor_metadata,
        resource_metadata={
            "workflow_id": str(agent_request.workflow_id),
            "kind": agent_request.kind,
            "status": agent_request.status,
            **({"requested_title": requested} if requested else {}),
        },
        description=f"{verb} Agent request '{agent_request.title}'",
        ip_address=ip_address,
        user_agent=user_agent,
    )


class AgentRuntimeConfigView(AgentRuntimeAPIView):
    """``POST /v1/agents/runtime/config/``: what a proxy needs to run a
    Workflow, secrets included. A proxy calls it when it starts and whenever
    it refreshes.

    A proxy that is starting is refused when its client cannot enforce every
    Connection of the Workflow, and told what it lacks. One that is already
    running says ``refresh: true``: a Connection its client cannot enforce is
    then left out and the rest keep working, so a Connection granted later
    never stops a proxy that could run before it.
    """

    renderer_classes = [ProviderRulesJSONRenderer]

    def post(self, request):
        caller = resolve_runtime_caller(request, run_required=True)
        refresh = request.data.get("refresh", False)
        if not isinstance(refresh, bool):
            raise AgentRuntimeError("invalid_refresh", "refresh must be true or false.")

        def build(caller):
            prepared = prepare_workflow(caller.workflow)
            if refresh:
                # The client itself is still checked; only what it cannot
                # enforce is left out.
                negotiate_client(caller.client, [])
                prepared = [
                    item for item in prepared if client_can_enforce(caller.client, item)
                ]
            else:
                negotiate_client(caller.client, prepared)
            return resolve_workflow_config(caller, prepared)

        generation, config = _confirmed_config(caller, build)
        # Not caught: a value whose release cannot be recorded is not sent.
        record_releases(request, caller, config)
        return Response(
            {
                "schema_version": SCHEMA_VERSION,
                "run": caller.run,
                "config_generation": generation,
                **config,
                **_caller_identity(request, caller),
            }
        )


class AgentRuntimeContextView(AgentRuntimeAPIView):
    """``POST /v1/agents/runtime/context/``: what the Agent reads about its
    Workflow's Connections, as they are now."""

    def post(self, request):
        caller = resolve_runtime_caller(request)
        service_type = request.data.get("service_type")
        if service_type is not None:
            if (
                not isinstance(service_type, str)
                or not _REQUEST_SERVICE_TYPE.fullmatch(service_type)
            ):
                raise AgentRuntimeError(
                    "invalid_context_service_type",
                    "serviceType must be a valid service identifier.",
                )
            service_type = service_type.lower()
            try:
                service = (
                    None
                    if is_custom_service(service_type)
                    else get_config_registry().get_service(service_type)
                )
            except ConfigRegistryError as exc:
                raise AgentRuntimeError(
                    "unknown_context_service_type",
                    "The requested serviceType is not supported.",
                    status.HTTP_404_NOT_FOUND,
                ) from exc
            if service is not None and not service["credential_providers"]:
                raise AgentRuntimeError(
                    "unknown_context_service_type",
                    "The requested serviceType is not available for Agent Connections.",
                    status.HTTP_404_NOT_FOUND,
                )
        payload = {
            "schema_version": SCHEMA_VERSION,
            "markdown": compose_context(caller, service_type=service_type),
        }
        if service_type is not None:
            payload["service_type"] = service_type
        return Response(payload)


class AgentRuntimeCapabilitiesView(AgentRuntimeAPIView):
    """``POST /v1/agents/runtime/capabilities/``: the services this Workflow
    can use."""

    def post(self, request):
        caller = resolve_runtime_caller(request)
        return Response(
            {
                "schema_version": SCHEMA_VERSION,
                "matcher_schema_version": CLIENT_MATCHER_SCHEMA_VERSION,
                "kind": "phase.ai.capabilities",
                "services": resolve_runtime_capabilities(caller.workflow),
            }
        )


def _request_caller(request, request_id, workflow_id):
    """The caller of a call on one request, and that request's own Workflow.

    The request is looked for in the Agent token's Workflow, or anywhere in
    the organisation of a person's login. ``workflow_id`` is optional and, if
    sent, has to be the request's.
    """

    organisation = request.auth.get("organisation")
    requests = AgentRequest.objects.filter(organisation=organisation)
    if request.auth.get("auth_type") == "Agent":
        requests = requests.filter(workflow=request.auth["workflow"])
    try:
        found = requests.only("workflow_id").get(id=request_id)
    except (AgentRequest.DoesNotExist, ValueError):
        found = None
    not_found = AgentRuntimeError(
        "agent_request_not_found",
        "The Agent request was not found in this Workflow.",
        status.HTTP_404_NOT_FOUND,
    )
    if found is None or (
        workflow_id is not None and str(workflow_id) != str(found.workflow_id)
    ):
        raise not_found
    try:
        return resolve_caller(request, str(found.workflow_id))
    except AgentRuntimeError as exc:
        if exc.code != "agent_workflow_forbidden":
            raise
        # A request the caller may not act on is not theirs to learn of.
        raise not_found from exc


class AgentRequestCollectionView(AgentRuntimeAPIView):
    def get(self, request):
        if set(request.query_params) - {"workflow_id", "status"}:
            raise AgentRuntimeError(
                "unsupported_request_field", "The query contains an unsupported field."
            )
        if any(
            len(request.query_params.getlist(key)) != 1
            for key in request.query_params
        ):
            raise AgentRuntimeError(
                "invalid_request_query", "Query fields must occur exactly once."
            )
        caller = resolve_caller(request, request.query_params.get("workflow_id"))
        require_workflow_permission(
            caller,
            "read",
            "AgentRequests",
            code="agent_request_forbidden",
            message=(
                "The authenticated principal cannot read Agent requests for this "
                "Workflow."
            ),
        )
        requested_status = request.query_params.get("status", AgentRequest.PENDING)
        if requested_status not in dict(AgentRequest.STATUS_CHOICES):
            raise AgentRuntimeError(
                "invalid_request_status", "The requested status is unsupported."
            )
        queryset = _request_queryset(caller)
        expire_overdue_requests(queryset, timezone.now())
        requests = (
            queryset.filter(status=requested_status)
            .select_related(
                "organisation", "connection__authentication", "grant", "credential"
            )
            .order_by("-created_at", "id")[:_REQUEST_PAGE_SIZE]
        )
        return Response(
            {
                "schema_version": SCHEMA_VERSION,
                "requests": [_request_response(item) for item in requests],
            }
        )

    def post(self, request):
        if not isinstance(request.data, Mapping):
            raise AgentRuntimeError(
                "invalid_request_body", "The request body must be a JSON object."
            )
        caller = resolve_caller(request, request.data.get("workflow_id"))
        require_workflow_permission(
            caller,
            "create",
            "AgentRequests",
            code="agent_request_forbidden",
            message=(
                "The authenticated principal cannot create Agent requests for this "
                "Workflow."
            ),
        )
        unknown_fields = sorted(set(request.data) - _REQUEST_FIELDS)
        if unknown_fields:
            raise AgentRuntimeError(
                "unsupported_request_field",
                "The request contains an unsupported field.",
                details={"field": unknown_fields[0]},
            )
        if "schema_version" in request.data:
            schema_version = request.data["schema_version"]
            if isinstance(schema_version, bool) or schema_version != SCHEMA_VERSION:
                raise AgentRuntimeError(
                    "unsupported_schema_version",
                    "schemaVersion 1 is required.",
                    details={"supported": [SCHEMA_VERSION]},
                )

        kind = request.data.get("kind")
        action = request.data.get("action")
        if action is not None:
            if kind is not None and (
                not isinstance(kind, str)
                or kind not in dict(AgentRequest.KIND_CHOICES)
            ):
                raise AgentRuntimeError(
                    "invalid_request_kind", "kind is not a supported request kind."
                )
            unexpected = [
                field for field in _PACKAGED_TARGET_FIELDS if field in request.data
            ]
            if unexpected:
                raise AgentRuntimeError(
                    "unexpected_request_field",
                    "A request that carries an action names its target there.",
                    details={"field": unexpected[0]},
                )
            # The parser renamed the action's members; give them back the
            # spelling the action is stored and reviewed in.
            action = camelize(action)
        elif isinstance(kind, str) and kind in {
            AgentRequest.CONNECTION_UPDATE,
            AgentRequest.CONNECTION_REMOVAL,
            AgentRequest.ACCESS_CHANGE,
            AgentRequest.CONTEXT_UPDATE,
        }:
            raise AgentRuntimeError(
                "action_required", f"A {kind} request must carry an action."
            )
        elif not isinstance(kind, str) or kind not in {
            AgentRequest.SETUP,
            AgentRequest.CREDENTIAL_UPDATE,
        }:
            raise AgentRuntimeError(
                "invalid_request_kind",
                "kind must be setup or credential_update.",
            )
        markdown = request.data.get("markdown", "")
        if markdown is None and action is not None:
            markdown = ""
        # An action says what is being asked; free text is then optional.
        if (
            not isinstance(markdown, str)
            or (action is None and not markdown.strip())
            or len(markdown) > _MAX_REQUEST_MARKDOWN
        ):
            raise AgentRuntimeError(
                "invalid_request_markdown",
                (
                    "markdown must contain 1-20,000 characters."
                    if action is None
                    else "markdown must contain at most 20,000 characters."
                ),
            )
        if _CREDENTIAL_TEXT.search(markdown):
            raise AgentRuntimeError(
                "credential_in_request_markdown",
                "Request markdown must not contain credential-shaped values.",
            )
        title = request.data.get("title") or ""
        if (
            not isinstance(title, str)
            or len(title.strip()) > _MAX_REQUEST_TITLE
            or _TITLE_CONTROL_CHARACTER.search(title.strip())
            or has_format_character(title)
        ):
            raise AgentRuntimeError(
                "invalid_request_title",
                "title must be plain text of at most 120 characters.",
            )
        title = title.strip()
        if _CREDENTIAL_TEXT.search(title):
            raise AgentRuntimeError(
                "credential_in_request_title",
                "Request title must not contain credential-shaped values.",
            )

        dedup_key = request.data.get("dedup_key", "")
        if not isinstance(dedup_key, str) or len(dedup_key) > 128:
            raise AgentRuntimeError("invalid_dedup_key", "dedupKey is too long.")
        related_request_id = request.data.get("related_request_id")
        if related_request_id is not None and (
            not isinstance(related_request_id, str)
            or not _REQUEST_ID.fullmatch(related_request_id)
        ):
            raise AgentRuntimeError(
                "invalid_related_request",
                "relatedRequestId must be a valid request identifier.",
            )

        # Only a request that ends in access takes a duration: a setup, a
        # renewal, or an allow. It is checked once the request's kind is known.
        duration_seconds = None

        def requested(value):
            try:
                return requested_duration(caller.organisation, value)
            except DurationError as exc:
                raise AgentRuntimeError("invalid_duration", str(exc)) from exc

        def refuse_duration():
            if request.data.get("duration_seconds") is not None:
                raise AgentRuntimeError(
                    "unexpected_request_field",
                    "durationSeconds applies only to a request that ends in "
                    "access.",
                    details={"field": "durationSeconds"},
                )

        def refuse_credential_name(value):
            # The name becomes the request's title and its Connection's name.
            if _TITLE_CONTROL_CHARACTER.search(value):
                raise AgentRuntimeError(
                    "invalid_credential_name",
                    "credentialName must not contain control characters.",
                )
            if has_format_character(value):
                raise AgentRuntimeError(
                    "invalid_credential_name",
                    "credentialName must not contain invisible formatting "
                    "characters.",
                )
            if _CREDENTIAL_TEXT.search(value):
                raise AgentRuntimeError(
                    "credential_in_request_name",
                    "credentialName must not contain credential-shaped values.",
                )

        service_type = request.data.get("service_type")
        credential_provider = request.data.get("credential_provider")
        credential_name = request.data.get("credential_name", "")
        credential_id = request.data.get("credential_id")
        connection_id = request.data.get("connection_id")
        if credential_provider is not None and not isinstance(
            credential_provider, str
        ):
            raise AgentRuntimeError(
                "credential_provider_not_supported",
                "credentialProvider must be a string.",
            )

        connection = None
        grant = None
        requested_credential = None
        if action is None and kind == AgentRequest.SETUP:
            if connection_id is not None or credential_id is not None:
                raise AgentRuntimeError(
                    "unexpected_request_field",
                    "setup creates its own pending Connection and cannot target an "
                    "existing credential.",
                )
            if (
                not isinstance(service_type, str)
                or not _REQUEST_SERVICE_TYPE.fullmatch(service_type)
            ):
                raise AgentRuntimeError(
                    "service_type_required",
                    "serviceType must be a 1-64 character identifier.",
                )
            service_type = service_type.lower()
            if is_custom_service(service_type):
                raise AgentRuntimeError(
                    "action_required",
                    "Ask for a custom HTTP Connection with an "
                    "agent_connection.create action.",
                )
            if is_app_service(service_type):
                raise AgentRuntimeError(
                    "action_required",
                    "Ask for an app's secrets with an "
                    "agent_connection.app_access action.",
                )
            try:
                service = get_config_registry().get_service(service_type)
            except ConfigRegistryError as exc:
                raise AgentRuntimeError(
                    "service_not_supported",
                    str(exc),
                ) from exc
            compatible_providers = set(service.get("credential_providers") or [])
            if credential_provider not in compatible_providers:
                raise AgentRuntimeError(
                    "credential_provider_not_supported",
                    "credentialProvider is incompatible with this service.",
                )
            if (
                not isinstance(credential_name, str)
                or not credential_name.strip()
                or len(credential_name.strip()) > 64
            ):
                raise AgentRuntimeError(
                    "invalid_credential_name",
                    "credentialName must contain 1-64 characters.",
                )
            credential_name = credential_name.strip()
            refuse_credential_name(credential_name)
            duration_seconds = requested(request.data.get("duration_seconds"))
        elif action is None:
            refuse_duration()
            if "service_type" in request.data:
                raise AgentRuntimeError(
                    "unexpected_service_type",
                    "serviceType is valid only for setup requests.",
                )
            if (
                not isinstance(connection_id, str)
                or not _REQUEST_ID.fullmatch(connection_id)
            ):
                raise AgentRuntimeError(
                    "connection_id_required",
                    "credential_update requires connectionId.",
                )
            grant = (
                caller.workflow.grants.select_related(
                    "connection__authentication"
                )
                .active()
                .filter(
                    connection_id=connection_id,
                    connection__deleted_at__isnull=True,
                )
                .first()
            )
            if grant is None:
                raise AgentRuntimeError(
                    "connection_not_in_workflow",
                    "The requested Connection is not bound to this Workflow.",
                    status.HTTP_404_NOT_FOUND,
                )
            connection = grant.connection
            service_type = connection.service_type
            if is_custom_service(service_type):
                # A custom Connection has no integration credential to swap:
                # the same ask is for a member to enter its secret again.
                if credential_id is not None or credential_provider is not None:
                    raise AgentRuntimeError(
                        "unexpected_request_field",
                        "A custom Connection has no integration credential.",
                    )
                action = {
                    "type": "agent_connection.secret_update",
                    "version": 1,
                    "connectionId": connection_id,
                }
        # A repeated ask is recognised by what the Agent sent, not what is filled in.
        asked_provider, asked_name = credential_provider, credential_name or ""
        if action is None and kind == AgentRequest.CREDENTIAL_UPDATE:
            try:
                service = get_config_registry().get_service(service_type)
            except ConfigRegistryError as exc:
                raise AgentRuntimeError(
                    "service_not_supported", str(exc)
                ) from exc
            compatible_providers = set(service.get("credential_providers") or [])
            if credential_provider is None:
                credential_provider = connection.authentication.provider
            if credential_provider not in compatible_providers:
                raise AgentRuntimeError(
                    "credential_provider_not_supported",
                    "credentialProvider is incompatible with this Connection.",
                )
            named = credential_name not in (None, "")
            if not named:
                credential_name = connection.authentication.name
            if not isinstance(credential_name, str) or len(credential_name) > 64:
                raise AgentRuntimeError(
                    "invalid_credential_name", "credentialName is too long."
                )
            if named:
                refuse_credential_name(credential_name)
            if credential_id is not None:
                # An Agent knows one credential, the one its Connection uses,
                # and may name only that one: which credential replaces it is
                # for the member who answers to choose.
                requested_credential = connection.authentication
                if (
                    str(credential_id) != str(requested_credential.id)
                    or requested_credential.deleted_at is not None
                    or requested_credential.provider not in compatible_providers
                ):
                    raise AgentRuntimeError(
                        "credential_not_found",
                        "The requested integration credential is unavailable.",
                        status.HTTP_404_NOT_FOUND,
                    )

        draft = None
        if action is not None:
            # The handler for the action's type finds and checks its own target,
            # and records it on the request that is about to be filed.
            draft = AgentRequest(
                organisation=caller.organisation,
                workflow=caller.workflow,
            )
            author = caller.human_account
            try:
                handler = action_handler(action)
                if kind not in (None, handler.kind):
                    raise ActionError(
                        f"A {handler.type} request uses kind {handler.kind}.",
                        code="request_kind_mismatch",
                    )
                kind = draft.kind = handler.kind
                if handler.takes_duration:
                    duration_seconds = requested(
                        request.data.get("duration_seconds")
                    )
                else:
                    refuse_duration()
                draft.duration_seconds = duration_seconds
                action = handler.validate(draft, action, author)
                # A request with an action is headed by what approving it
                # does, in the Console's words. A title the Agent gave it is
                # kept beside it, for the audit record.
                derived_title = handler.describe(draft, action, author)["title"]
                if title and title != derived_title:
                    draft.progress = {
                        **(draft.progress or {}),
                        "requested_title": title,
                    }
                title = derived_title
            except ActionError as exc:
                raise AgentRuntimeError(
                    exc.code,
                    str(exc),
                    (
                        status.HTTP_404_NOT_FOUND
                        if exc.not_found
                        else status.HTTP_400_BAD_REQUEST
                    ),
                ) from exc

        # ``duration_seconds`` holds the organisation's default when none was sent.
        asked_duration = (
            duration_seconds
            if request.data.get("duration_seconds") is not None
            else None
        )
        if not dedup_key:
            intent = (
                {
                    "kind": kind,
                    "connection": str(connection_id or ""),
                    "service": service_type,
                    "credential_provider": asked_provider,
                    "credential_name": asked_name,
                    "credential_id": str(credential_id or ""),
                    "related_request": str(related_request_id or ""),
                }
                if action is None
                else {
                    "kind": kind,
                    "action": action,
                    "related_request": str(related_request_id or ""),
                }
            )
            if asked_duration is not None:
                intent["duration"] = asked_duration
            dedup_key = "intent-" + blake2b(
                json.dumps(intent, sort_keys=True).encode(),
                encoder=RawEncoder,
                digest_size=32,
            ).hex()

        target = {
            "kind": kind,
            "connection": connection,
            "service_type": service_type,
            "credential_provider": asked_provider,
            "credential_name": asked_name,
            "credential_id": credential_id,
            "related_request_id": related_request_id,
            "action": action,
            "duration_seconds": asked_duration,
        }
        now = timezone.now()
        scoped_requests = _request_queryset(caller)
        # Commit expiry on its own so a later error in this request can't undo it.
        expire_overdue_requests(scoped_requests, now)
        # Before the Workflow is locked: an approval locks its request first.
        _close_if_out_of_date(scoped_requests.filter(dedup_key=dedup_key), now, target)

        with transaction.atomic():
            try:
                workflow = AgentWorkflow.objects.select_for_update().get(
                    id=caller.workflow.id,
                    organisation=caller.organisation,
                    agent=caller.agent,
                    deleted_at__isnull=True,
                )
            except AgentWorkflow.DoesNotExist as exc:
                raise AgentRuntimeError(
                    "agent_workflow_not_found",
                    "The Agent Workflow is no longer active.",
                    status.HTTP_404_NOT_FOUND,
                ) from exc

            related_request = None
            if related_request_id:
                related_request = scoped_requests.filter(
                    id=related_request_id
                ).first()
                if related_request is None:
                    raise AgentRuntimeError(
                        "related_request_not_found",
                        "The related request was not found in this Workflow.",
                        status.HTTP_404_NOT_FOUND,
                    )

            existing = scoped_requests.filter(dedup_key=dedup_key).order_by(
                "-created_at"
            ).first()
            if existing is not None and _answers_repeated_ask(existing, now):
                if not _same_request_target(existing, **target):
                    raise AgentRuntimeError(
                        "dedup_key_conflict",
                        "dedupKey is already in use for a different request target.",
                        status.HTTP_409_CONFLICT,
                    )
                return Response(_request_reply(caller, existing, cooldown=True))

            pending_count = scoped_requests.filter(
                status=AgentRequest.PENDING
            ).count()
            if pending_count >= _MAX_PENDING_REQUESTS:
                raise AgentRuntimeError(
                    "pending_request_limit",
                    f"This Workflow already has {_MAX_PENDING_REQUESTS} pending "
                    "requests.",
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    True,
                )

            if draft is not None:
                agent_request = file_action_request(
                    draft,
                    workflow=workflow,
                    title=title,
                    action=action,
                    markdown=markdown,
                    dedup_key=dedup_key,
                    related_request=related_request,
                    now=now,
                )
            else:
                if kind == AgentRequest.SETUP:
                    connection = AgentConnection(
                        organisation=caller.organisation,
                        name=credential_name,
                        service_type=service_type,
                        # Required endpoint config is derived from the selected
                        # ProviderCredential when a human fulfills the request.
                        config={},
                        state=AgentConnection.PENDING_CREDENTIALS,
                    )
                    connection.full_clean()
                    connection.save()

                progress = {
                    "stage": "awaiting_credentials",
                    "connection_id": str(connection.id),
                    "credential_provider": credential_provider,
                    "credential_name": credential_name,
                }
                # Headed in the Console's words, as a request with an action
                # is; a title the Agent gave it is kept beside it.
                derived_title = _packaged_request_title(
                    kind,
                    connection.name
                    if kind == AgentRequest.CREDENTIAL_UPDATE
                    else credential_name or service_type,
                )
                if title and title != derived_title:
                    progress["requested_title"] = title
                if kind == AgentRequest.CREDENTIAL_UPDATE:
                    progress.update(
                        {
                            "baseline_authentication_id": str(
                                connection.authentication_id
                            ),
                            "baseline_grant_id": str(grant.id),
                        }
                    )
                agent_request = AgentRequest(
                    organisation=caller.organisation,
                    workflow=workflow,
                    connection=connection,
                    grant=grant,
                    credential=requested_credential,
                    kind=kind,
                    service_type=service_type,
                    credential_provider=credential_provider,
                    credential_name=credential_name,
                    title=derived_title,
                    markdown=markdown.strip(),
                    dedup_key=dedup_key,
                    related_request=related_request,
                    progress=progress,
                    duration_seconds=duration_seconds,
                    expires_at=now + REQUEST_LIFETIME,
                )
                agent_request.full_clean()
                agent_request.save()

        # A request does not record who filed it; a member's filing is logged here.
        if caller.member is not None:
            _audit_request(
                request, caller, agent_request, AuditEvent.CREATE, "Created"
            )
        return Response(
            _request_response(agent_request), status=status.HTTP_201_CREATED
        )


class AgentRequestDetailView(AgentRuntimeAPIView):
    def get(self, request, request_id):
        caller = _request_caller(
            request, request_id, request.query_params.get("workflow_id")
        )
        require_workflow_permission(
            caller,
            "read",
            "AgentRequests",
            code="agent_request_forbidden",
            message=(
                "The authenticated principal cannot read Agent requests for this "
                "Workflow."
            ),
        )
        queryset = _request_queryset(caller)
        expire_overdue_requests(queryset.filter(id=request_id), timezone.now())
        try:
            agent_request = queryset.select_related(
                "connection__authentication", "grant", "credential"
            ).get(
                id=request_id,
            )
        except (AgentRequest.DoesNotExist, ValueError):
            raise AgentRuntimeError(
                "agent_request_not_found",
                "The Agent request was not found in this Workflow.",
                status.HTTP_404_NOT_FOUND,
            )
        return Response(_request_response(agent_request))


class AgentRequestCancelView(AgentRuntimeAPIView):
    """Cancel only pending work; an approval that won the race stays intact."""

    def post(self, request, request_id):
        if not isinstance(request.data, Mapping) or set(request.data) - {
            "workflow_id"
        }:
            raise AgentRuntimeError(
                "invalid_request_body",
                "Cancellation takes a JSON object with no field but workflowId.",
            )
        caller = _request_caller(
            request, request_id, request.data.get("workflow_id")
        )
        require_workflow_permission(
            caller,
            "delete",
            "AgentRequests",
            code="agent_request_forbidden",
            message=(
                "The authenticated principal cannot cancel Agent requests for this "
                "Workflow."
            ),
        )
        with transaction.atomic():
            try:
                agent_request = (
                    _request_queryset(caller)
                    .select_for_update(of=("self",))
                    .get(id=request_id)
                )
            except (AgentRequest.DoesNotExist, ValueError) as exc:
                raise AgentRuntimeError(
                    "agent_request_not_found",
                    "The Agent request was not found in this Workflow.",
                    status.HTTP_404_NOT_FOUND,
                ) from exc
            cancelled = False
            if agent_request.status == AgentRequest.PENDING:
                now = timezone.now()
                expired = agent_request.expires_at and agent_request.expires_at <= now
                cancelled = not expired
                close_agent_request(
                    agent_request,
                    AgentRequest.EXPIRED if expired else AgentRequest.CANCELLED,
                    now,
                    resolved_by=caller.member if cancelled else None,
                )
            payload = _request_reply(caller, agent_request)
        if cancelled:
            _audit_request(
                request, caller, agent_request, AuditEvent.UPDATE, "Cancelled"
            )
        return Response(payload)
