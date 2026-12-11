"""Shared authentication and error primitives for the Agent runtime API."""

from collections.abc import Mapping
from dataclasses import dataclass, field
import json
import logging
import re

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404
from django.utils import timezone
from djangorestframework_camel_case.parser import CamelCaseJSONParser
from rest_framework import status
from rest_framework.exceptions import (
    APIException,
    AuthenticationFailed,
    NotAuthenticated,
    NotFound,
    ParseError,
    PermissionDenied,
    Throttled,
)
from rest_framework.response import Response

from api.models import Agent, AgentToken, AgentWorkflow, OrganisationMember
from api.utils.access.permissions import account_can_access_workflow
from api.utils.agent_runtime import AGENT_ACTIVITY_RESOLUTION


logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
# The label a CLI gives one start of its proxy.
_RUN = re.compile(r"^[A-Za-z0-9._:/-]{8,128}$")
_MAX_CLIENT_BYTES = 8192
# Postgres refuses NUL, and a lone surrogate has no UTF-8 encoding.
UNSTORABLE_CHARACTERS = re.compile(r"[\x00\ud800-\udfff]")


@dataclass
class AgentRuntimeError(Exception):
    code: str
    message: str
    http_status: int = status.HTTP_400_BAD_REQUEST
    retryable: bool = False
    details: dict | None = None


def _holds_unstorable_text(data):
    pending = [data]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            if UNSTORABLE_CHARACTERS.search(item):
                return True
        elif isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return False


class AgentJSONParser(CamelCaseJSONParser):
    """The Agent API's JSON parser: a body nested too deeply to read is a
    malformed body, as any other JSON that cannot be parsed is. A body with
    text the database cannot store is refused whole."""

    refuse_unstorable_text = True

    def parse(self, stream, media_type=None, parser_context=None):
        try:
            data = super().parse(
                stream, media_type=media_type, parser_context=parser_context
            )
        except RecursionError as exc:
            raise ParseError("JSON parse error - nested too deeply") from exc
        if self.refuse_unstorable_text and _holds_unstorable_text(data):
            raise AgentRuntimeError(
                "invalid_request_body",
                "The request body contains a NUL character or an unpaired "
                "surrogate, which cannot be stored.",
            )
        return data


def error_response(exc):
    if not isinstance(exc, AgentRuntimeError):
        exc = AgentRuntimeError(
            "agent_runtime_error",
            "The Agent runtime request could not be completed.",
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            True,
        )
    return Response(
        {
            "error": {
                "code": exc.code,
                "message": exc.message,
                "retryable": exc.retryable,
                "details": exc.details or {},
            }
        },
        status=exc.http_status,
    )


def authentication_error_response(exc):
    """Return the versioned Agent error envelope for DRF auth failures."""

    if not isinstance(exc, (AuthenticationFailed, NotAuthenticated)):
        return None
    response = error_response(
        AgentRuntimeError(
            "agent_authentication_failed",
            (
                "The Phase authentication token is invalid, expired, deleted, "
                "or no longer active. Authenticate again with a current token."
            ),
            status.HTTP_401_UNAUTHORIZED,
        )
    )
    response["WWW-Authenticate"] = "Bearer"
    return response


def exception_error_response(exc):
    """Return the Agent error envelope for any other failure."""

    if isinstance(exc, Http404):
        exc = NotFound()
    elif isinstance(exc, DjangoPermissionDenied):
        exc = PermissionDenied()
    if not isinstance(exc, APIException):
        logger.exception("Unhandled exception in Agent runtime view", exc_info=exc)
        return error_response(exc)
    codes = exc.get_codes()
    message = exc.detail if isinstance(exc.detail, str) else exc.default_detail
    response = error_response(
        AgentRuntimeError(
            codes if isinstance(codes, str) else exc.default_code,
            str(message),
            exc.status_code,
            isinstance(exc, Throttled) or exc.status_code >= 500,
        )
    )
    if getattr(exc, "wait", None):
        response["Retry-After"] = str(exc.wait)
    return response


@dataclass(frozen=True)
class AgentCaller:
    """Who is calling the runtime and for which Workflow, as one call says it.

    The Console keeps nothing between calls: the token (or the member, for a
    person's login) and the Workflow are checked on each one, and ``client``
    and ``run`` are whatever this call carried.
    """

    organisation: object
    workflow: object
    # Exactly one of these is set.
    agent_token: object = None
    member: object = None
    client: dict = field(default_factory=dict)
    run: str = ""
    # The token of a person's login, when the call carried one.
    user_token: object = None

    @property
    def agent(self):
        return self.workflow.agent

    @property
    def id(self):
        """The Agent token's id, or the member's for a person's login."""

        return str((self.agent_token or self.member).pk)

    @property
    def human_account(self):
        """The person behind the caller: the member, or the member who made
        the Agent token."""

        if self.agent_token is not None:
            return self.agent_token.created_by
        return self.member


def require_workflow_permission(
    caller,
    action,
    resource,
    *,
    code="agent_workflow_forbidden",
    message="The authenticated principal cannot use this Agent Workflow.",
):
    """Check both the person's role and their membership of the Workflow."""

    if not account_can_access_workflow(
        caller.human_account,
        caller.workflow,
        action,
        resource=resource,
    ):
        raise AgentRuntimeError(code, message, status.HTTP_403_FORBIDDEN)


def _access_revoked(message):
    return AgentRuntimeError(
        "agent_access_revoked", message, status.HTTP_401_UNAUTHORIZED
    )


def require_caller_access(caller):
    """What every runtime call checks: the token is active, the Agent is
    active, the Workflow exists, and the person behind the caller may still
    run the Workflow."""

    token = caller.agent_token
    workflow = caller.workflow
    if token is not None and (
        token.deleted_at is not None
        or (token.expires_at is not None and token.expires_at <= timezone.now())
        or str(token.workflow_id) != str(workflow.id)
    ):
        raise _access_revoked("The Agent token is no longer active.")
    # Access that has ended is reported before any role denial: the CLI
    # treats it as final.
    agent = workflow.agent
    if (
        agent.deleted_at is not None
        or agent.status != Agent.ACTIVE
        or workflow.deleted_at is not None
    ):
        raise _access_revoked("The Agent or its Workflow is no longer active.")
    require_workflow_permission(caller, "create", "AgentSessions")


def _read_caller(
    organisation, workflow_id, *, token_id, member_id, client, run, user_token=None
):
    """The caller's Workflow, Agent, token and member as the database has them
    now. None when the organisation has no such Workflow."""

    workflow = (
        AgentWorkflow.objects.select_related("agent")
        .filter(pk=workflow_id, organisation=organisation)
        .first()
    )
    if workflow is None:
        return None
    token = member = None
    if token_id is not None:
        token = (
            AgentToken.objects.select_related("created_by__role")
            .filter(pk=token_id)
            .first()
        )
        if token is None:
            raise _access_revoked("The Agent token is no longer active.")
    elif member_id is not None:
        member = (
            OrganisationMember.objects.select_related("role")
            .filter(pk=member_id)
            .first()
        )
    return AgentCaller(
        organisation=organisation,
        workflow=workflow,
        agent_token=token,
        member=member,
        client=client,
        run=run,
        user_token=user_token,
    )


def current_caller(caller):
    """The caller read again from the database and checked as on a new call."""

    current = _read_caller(
        caller.organisation,
        caller.workflow.pk,
        token_id=getattr(caller.agent_token, "pk", None),
        member_id=getattr(caller.member, "pk", None),
        client=caller.client,
        run=caller.run,
        user_token=caller.user_token,
    )
    if current is None:
        raise _access_revoked("The Agent or its Workflow is no longer active.")
    require_caller_access(current)
    return current


def resolve_caller(request, workflow_id, *, client=None, run=""):
    """The checked caller of one call, from its token alone.

    The Workflow is the Agent token's own, or the one a person's login names.
    Nothing an earlier call left behind is read: the Workflow, the Agent, the
    token and the person behind it are read from the database and checked on
    every call.
    """

    auth_type = request.auth.get("auth_type")
    organisation = request.auth.get("organisation")
    rows = {"token_id": None, "member_id": None, "client": client or {}, "run": run}
    if auth_type == "Agent":
        token = request.auth.get("agent_token")
        if token is None:
            raise _access_revoked("The Agent token is no longer active.")
        if workflow_id and str(workflow_id) != str(token.workflow_id):
            raise AgentRuntimeError(
                "workflow_scope_mismatch",
                "The Agent token is scoped to a different Workflow.",
                status.HTTP_403_FORBIDDEN,
            )
        caller = _read_caller(
            organisation, token.workflow_id, **{**rows, "token_id": token.pk}
        )
        if caller is None:
            raise _access_revoked("The Agent or its Workflow is no longer active.")
    elif auth_type == "User":
        if not workflow_id or not isinstance(workflow_id, str):
            raise AgentRuntimeError(
                "workflow_required",
                "workflowId is required for User authentication.",
            )
        member = request.auth.get("org_member")
        caller = _read_caller(
            organisation,
            workflow_id,
            **{**rows, "member_id": getattr(member, "pk", None)},
            user_token=request.auth.get("user_token"),
        )
        if caller is None:
            # Organisation-scoping intentionally avoids a cross-tenant
            # existence oracle.
            raise AgentRuntimeError(
                "workflow_not_found",
                "The Agent Workflow was not found.",
                status.HTTP_404_NOT_FOUND,
            )
    else:
        raise AgentRuntimeError(
            "unsupported_authentication",
            "This authentication mode cannot use the Agent runtime.",
            status.HTTP_403_FORBIDDEN,
        )
    require_caller_access(caller)

    now = timezone.now()
    agent = caller.agent
    if agent.last_seen_at is None or agent.last_seen_at < now - AGENT_ACTIVITY_RESOLUTION:
        Agent.objects.filter(id=agent.id).update(last_seen_at=now)
    return caller


def read_envelope(data, *, run_required=False):
    """Validate what every runtime call's body carries.

    Returns ``(workflow_id, client, run)``. ``run`` is a label only: it
    authorizes nothing and no row is kept for it.
    """

    if not isinstance(data, Mapping):
        raise AgentRuntimeError(
            "invalid_request_body", "The request body must be a JSON object."
        )
    schema_version = data.get("schema_version")
    if isinstance(schema_version, bool) or schema_version != SCHEMA_VERSION:
        raise AgentRuntimeError(
            "unsupported_schema_version",
            "schemaVersion 1 is required.",
            details={"supported": [SCHEMA_VERSION]},
        )
    run = data.get("run")
    if run is None and not run_required:
        run = ""
    elif not isinstance(run, str) or not _RUN.fullmatch(run):
        raise AgentRuntimeError(
            "invalid_run", "run must be 8-128 URL-safe characters."
        )
    harness_label = data.get("harness_label", "")
    if not isinstance(harness_label, str) or len(harness_label) > 128:
        raise AgentRuntimeError(
            "invalid_harness_label",
            "harnessLabel must be a string of at most 128 characters.",
        )
    client = data.get("client", {})
    if not isinstance(client, dict):
        raise AgentRuntimeError("invalid_client", "client must be an object.")
    if (
        len(str(client.get("name", ""))) > 128
        or len(str(client.get("version", ""))) > 64
        or len(json.dumps(client)) > _MAX_CLIENT_BYTES
    ):
        raise AgentRuntimeError("invalid_client", "client metadata is too long.")
    return data.get("workflow_id"), client, run


def resolve_runtime_caller(request, *, run_required=False):
    """The checked caller of a runtime call, from its token and its body."""

    workflow_id, client, run = read_envelope(request.data, run_required=run_required)
    return resolve_caller(request, workflow_id, client=client, run=run)
