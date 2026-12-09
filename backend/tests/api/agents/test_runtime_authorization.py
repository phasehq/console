from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.test import RequestFactory
from django.utils import timezone
from graphql import GraphQLError
from rest_framework.test import APIClient

from api.auth import AgentUser
from api.throttling import PlanBasedRateThrottle
from api.utils.access.middleware import IsIPAllowed
from api.models import (
    Agent,
    AgentConnection,
    AgentMembership,
    AgentRequest,
    AgentToken,
    AgentWorkflow,
    AgentWorkflowGrant,
    AgentWorkflowMembership,
    CustomUser,
    Organisation,
    OrganisationMember,
    ProviderCredentials,
    Role,
)
from api.utils.agent_credentials import (
    CredentialResolutionError,
    resolve_agent_credential,
)
from api.utils.agents import create_agent_with_default_workflow, mint_agent_token
from api.utils.rest import get_agent_token
from api.views.agents.base import AgentCaller
from backend.graphene.agents.mutations import (
    RevokeAgentTokenMutation,
    UpdateAgentMutation,
)


CLIENT = {
    "name": "phase-cli",
    "version": "2.0.0",
    "supportedSchemaVersions": [1],
    "protocols": ["http"],
    "injectionActions": ["aws_sigv4"],
    "features": ["provider_rules"],
}


def _info(member):
    request = RequestFactory().post("/graphql/")
    request.user = member.user
    return SimpleNamespace(context=request)


def _runtime(suffix, request_actions):
    organisation = Organisation.objects.create(
        name=f"Agent runtime authorization {suffix}",
        identity_key="00" * 32,
    )
    role = Role.objects.create(
        organisation=organisation,
        name=f"Agent runtime role {suffix}",
        permissions={
            "permissions": {
                "Agents": ["create", "read", "update"],
                "AgentRequests": request_actions,
            },
            "agent_permissions": {
                "AgentWorkflows": ["create", "read", "update", "delete"],
                "AgentSessions": ["create", "read", "delete"],
                "AgentTokens": ["create", "read", "delete"],
            }
        },
    )
    user = CustomUser.objects.create_user(
        username=f"agent-runtime-{suffix}",
        email=f"agent-runtime-{suffix}@example.com",
    )
    member = OrganisationMember.objects.create(
        organisation=organisation,
        user=user,
        role=role,
    )
    agent, workflow = create_agent_with_default_workflow(
        organisation=organisation,
        name=f"Runtime Agent {suffix}",
        harness_type=Agent.OTHER,
        created_by=member,
    )
    token, _, bearer_token = mint_agent_token(
        agent=agent,
        workflow=workflow,
        name="Runtime token",
        created_by=member,
    )
    return {
        "organisation": organisation,
        "role": role,
        "member": member,
        "agent": agent,
        "workflow": workflow,
        "token": token,
        "bearer_token": bearer_token,
    }


def _client(runtime, *, auth_type="Agent"):
    client = APIClient()
    if auth_type == "Agent":
        user = AgentUser(runtime["agent"])
        agent_token = runtime["token"]
        org_member = None
    else:
        user = runtime["member"].user
        agent_token = None
        org_member = runtime["member"]
    client.force_authenticate(
        user=user,
        token={
            "auth_type": auth_type,
            "org_member": org_member,
            "service_account": None,
            "agent": runtime["agent"] if auth_type == "Agent" else None,
            "agent_token": agent_token,
            "workflow": runtime["workflow"] if auth_type == "Agent" else None,
            "organisation": runtime["organisation"],
            "org_only": True,
        },
    )
    return client


def _envelope(runtime, **extra):
    """What every runtime call's body carries."""

    return {
        "schemaVersion": 1,
        "workflowId": str(runtime["workflow"].id),
        "run": "runtime-authorization",
        "client": CLIENT,
        **extra,
    }


def _caller(runtime, *, auth_type="Agent"):
    """The caller a runtime view builds for one call."""

    return AgentCaller(
        organisation=runtime["organisation"],
        workflow=runtime["workflow"],
        agent_token=runtime["token"] if auth_type == "Agent" else None,
        member=runtime["member"] if auth_type == "User" else None,
        client=CLIENT,
    )


def _event():
    return {
        "eventId": "event-authorization-0001",
        "createdAt": "2026-11-14T10:00:00Z",
        "eventType": "request",
        "protocol": "http",
        "host": "api.example.com",
        "provider": "http",
        "proxyDecision": "allow",
    }


# Every route a proxy calls, as one call of it. Each is made with the token
# alone: nothing an earlier call returned is sent.
_CALLS = {
    "config": lambda client, runtime, pending: client.post(
        "/v1/agents/runtime/config/", _envelope(runtime), format="json"
    ),
    "context": lambda client, runtime, pending: client.post(
        "/v1/agents/runtime/context/", _envelope(runtime), format="json"
    ),
    "capabilities": lambda client, runtime, pending: client.post(
        "/v1/agents/runtime/capabilities/", _envelope(runtime), format="json"
    ),
    "events": lambda client, runtime, pending: client.post(
        "/v1/agents/runtime/events/",
        _envelope(runtime, batchId="batch-authorization", events=[_event()]),
        format="json",
    ),
    "list requests": lambda client, runtime, pending: client.get(
        "/v1/agents/requests/", {"workflowId": str(runtime["workflow"].id)}
    ),
    "file a request": lambda client, runtime, pending: client.post(
        "/v1/agents/requests/",
        {
            "schemaVersion": 1,
            "workflowId": str(runtime["workflow"].id),
            "kind": "setup",
            "serviceType": "aws",
            "credentialProvider": "aws",
            "credentialName": "AWS deploy",
            "markdown": "Connect this Workflow to AWS for deploys.",
        },
        format="json",
    ),
    "read a request": lambda client, runtime, pending: client.get(
        f"/v1/agents/requests/{pending.id}/"
    ),
    "cancel a request": lambda client, runtime, pending: client.post(
        f"/v1/agents/requests/{pending.id}/cancel/", {}, format="json"
    ),
}
_EVERY_CALL = pytest.mark.parametrize("call", sorted(_CALLS))
# Events sent soon after access ended are still taken: test_events_after_access_ended.py
_EVERY_CALL_BUT_EVENTS = pytest.mark.parametrize(
    "call", sorted(set(_CALLS) - {"events"})
)
_BOTH_LOGINS = pytest.mark.parametrize("auth_type", ["Agent", "User"])


def _disable_agent(runtime):
    Agent.objects.filter(pk=runtime["agent"].pk).update(status=Agent.DISABLED)


def _delete_agent(runtime):
    Agent.objects.filter(pk=runtime["agent"].pk).update(deleted_at=timezone.now())


def _delete_workflow(runtime):
    AgentWorkflow.objects.filter(pk=runtime["workflow"].pk).update(
        deleted_at=timezone.now()
    )


def _delete_token(runtime):
    AgentToken.objects.get(pk=runtime["token"].pk).delete()


def _expire_token(runtime):
    AgentToken.objects.filter(pk=runtime["token"].pk).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )


def _remove_membership(runtime):
    AgentWorkflowMembership.objects.filter(
        workflow=runtime["workflow"],
        agent_membership__member=runtime["member"],
    ).update(deleted_at=timezone.now())


def _take_run_permission(runtime):
    role = Role.objects.get(pk=runtime["role"].pk)
    role.permissions["agent_permissions"]["AgentSessions"] = ["read"]
    role.save(update_fields=["permissions"])


def _made(call, runtime, *, auth_type="Agent", pending=None):
    """One call, authenticated with the rows as they were when the runtime
    was set up: whatever changed since has to be found by the call itself."""

    return _CALLS[call](_client(runtime, auth_type=auth_type), runtime, pending)


def _pending_request(runtime):
    connection = AgentConnection.objects.create(
        organisation=runtime["organisation"],
        name="Pending AWS connection",
        service_type="aws",
        config={},
        state=AgentConnection.PENDING_CREDENTIALS,
    )
    return AgentRequest.objects.create(
        organisation=runtime["organisation"],
        workflow=runtime["workflow"],
        connection=connection,
        kind=AgentRequest.SETUP,
        service_type="aws",
        credential_provider="aws",
        credential_name="AWS runtime credential",
        markdown="Connect this Workflow to AWS.",
        progress={"stage": "awaiting_credentials"},
        expires_at=timezone.now() + timedelta(days=1),
    )


@pytest.mark.django_db
def test_agent_token_lookup_returns_only_active_nonexpired_tokens():
    runtime = _runtime("lookup", ["read"])
    authorization = f"Bearer {runtime['bearer_token']}"

    assert get_agent_token(authorization).id == runtime["token"].id

    runtime["token"].expires_at = timezone.now() - timedelta(seconds=1)
    runtime["token"].save(update_fields=["expires_at", "updated_at"])
    assert get_agent_token(authorization) is None

    runtime["token"].expires_at = None
    runtime["token"].deleted_at = timezone.now()
    runtime["token"].save(
        update_fields=["expires_at", "deleted_at", "updated_at"]
    )
    assert get_agent_token(authorization) is None


@pytest.mark.django_db
@_EVERY_CALL
def test_every_call_works_for_an_agent_token_and_for_a_persons_login(call):
    for auth_type in ("Agent", "User"):
        runtime = _runtime(
            f"allowed-{auth_type.lower()}-{call.replace(' ', '-')}",
            ["create", "read", "delete"],
        )
        pending = _pending_request(runtime)

        response = _made(call, runtime, auth_type=auth_type, pending=pending)

        assert response.status_code in (200, 201, 202), (auth_type, response.content)


@pytest.mark.django_db
@_EVERY_CALL_BUT_EVENTS
@pytest.mark.parametrize("ended", [_delete_token, _expire_token])
def test_every_call_refuses_an_agent_token_that_is_no_longer_active(call, ended):
    runtime = _runtime("token-ended", ["create", "read", "delete"])
    pending = _pending_request(runtime)
    ended(runtime)

    response = _made(call, runtime, pending=pending)

    assert response.status_code == 401, response.content
    assert response.json()["error"]["code"] == "agent_access_revoked"


@pytest.mark.django_db
@_EVERY_CALL_BUT_EVENTS
@_BOTH_LOGINS
@pytest.mark.parametrize("ended", [_disable_agent, _delete_agent, _delete_workflow])
def test_every_call_refuses_a_disabled_or_deleted_agent_and_a_deleted_workflow(
    call, auth_type, ended
):
    runtime = _runtime("scope-ended", ["create", "read", "delete"])
    pending = _pending_request(runtime)
    ended(runtime)

    response = _made(call, runtime, auth_type=auth_type, pending=pending)

    assert response.status_code == 401, response.content
    assert response.json()["error"]["code"] == "agent_access_revoked"


@pytest.mark.django_db
@_EVERY_CALL
@_BOTH_LOGINS
@pytest.mark.parametrize("taken", [_remove_membership, _take_run_permission])
def test_every_call_rechecks_the_access_of_the_person_behind_the_caller(
    call, auth_type, taken
):
    """The member, or the member who made the Agent token."""

    runtime = _runtime("person-access", ["create", "read", "delete"])
    pending = _pending_request(runtime)
    taken(runtime)

    response = _made(call, runtime, auth_type=auth_type, pending=pending)

    if call in ("read a request", "cancel a request"):
        # A request the caller may not act on is not theirs to learn of.
        assert response.status_code == 404, response.content
        assert response.json()["error"]["code"] == "agent_request_not_found"
    else:
        assert response.status_code == 403, response.content
        assert response.json()["error"]["code"] == "agent_workflow_forbidden"


@pytest.mark.django_db
@_EVERY_CALL
def test_access_that_ended_is_reported_before_a_workflow_denial(call):
    """The CLI treats ended access as final, and a denial as something that
    may be put right."""

    runtime = _runtime("revoked-before-rbac", ["create", "read", "delete"])
    pending = _pending_request(runtime)
    _remove_membership(runtime)
    _disable_agent(runtime)

    response = _made(call, runtime, pending=pending)

    assert response.status_code == 401, response.content
    assert response.json()["error"]["code"] == "agent_access_revoked"


@pytest.mark.django_db
@pytest.mark.parametrize("ended", [_delete_token, _expire_token, _disable_agent])
def test_a_token_that_is_no_longer_active_fails_authentication_itself(ended):
    """A real request never reaches the view with such a token: the same 401
    comes from authentication, under its own code. The CLI treats any 401 as
    final."""

    runtime = _runtime("real-bearer", ["read"])
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {runtime['bearer_token']}")
    working = client.post(
        "/v1/agents/runtime/capabilities/", _envelope(runtime), format="json"
    )
    assert working.status_code == 200, working.content
    ended(runtime)

    response = client.post(
        "/v1/agents/runtime/capabilities/", _envelope(runtime), format="json"
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "agent_authentication_failed"


@pytest.mark.django_db
@pytest.mark.parametrize("call", ["config", "context", "capabilities", "events"])
def test_a_persons_login_has_to_name_the_workflow(call):
    runtime = _runtime("workflow-required", ["read"])
    client = _client(runtime, auth_type="User")
    body = _envelope(runtime, batchId="batch-authorization", events=[_event()])
    if call != "events":
        del body["batchId"], body["events"]
    del body["workflowId"]

    response = client.post(f"/v1/agents/runtime/{call}/", body, format="json")

    assert response.status_code == 400, response.content
    assert response.json()["error"]["code"] == "workflow_required"


@pytest.mark.django_db
def test_an_agent_token_need_not_name_its_workflow_and_cannot_name_another():
    runtime = _runtime("token-workflow", ["read"])
    other = _runtime("token-workflow-other", ["read"])
    client = _client(runtime)
    body = _envelope(runtime)
    del body["workflowId"]

    own = client.post("/v1/agents/runtime/config/", body, format="json")
    elsewhere = client.post(
        "/v1/agents/runtime/config/",
        {**body, "workflowId": str(other["workflow"].id)},
        format="json",
    )

    assert own.status_code == 200, own.content
    assert elsewhere.status_code == 403
    assert elsewhere.json()["error"]["code"] == "workflow_scope_mismatch"


@pytest.mark.django_db
def test_a_persons_login_cannot_reach_a_workflow_of_another_organisation():
    runtime = _runtime("cross-org", ["read"])
    other = _runtime("cross-org-other", ["read"])
    client = _client(runtime, auth_type="User")

    for workflow_id in (str(other["workflow"].id), "no-such-workflow"):
        response = client.post(
            "/v1/agents/runtime/config/",
            {**_envelope(runtime), "workflowId": workflow_id},
            format="json",
        )

        assert response.status_code == 404, response.content
        assert response.json()["error"]["code"] == "workflow_not_found"


@pytest.mark.django_db
@pytest.mark.parametrize("call", ["config", "events"])
@pytest.mark.parametrize("run", [None, "short", "has spaces in it", "x" * 129, 7])
def test_config_and_events_need_a_run_label(call, run):
    runtime = _runtime("run-label", ["read"])
    body = _envelope(runtime, run=run)
    if run is None:
        del body["run"]
    if call == "events":
        body.update(batchId="batch-authorization", events=[_event()])

    response = _client(runtime).post(
        f"/v1/agents/runtime/{call}/", body, format="json"
    )

    assert response.status_code == 400, response.content
    assert response.json()["error"]["code"] == "invalid_run"


@pytest.mark.django_db
@pytest.mark.parametrize("call", ["context", "capabilities"])
def test_context_and_capabilities_need_no_run_label(call):
    runtime = _runtime("no-run-label", ["read"])
    body = _envelope(runtime)
    del body["run"]

    response = _client(runtime).post(
        f"/v1/agents/runtime/{call}/", body, format="json"
    )

    assert response.status_code == 200, response.content


@pytest.mark.django_db
def test_config_echoes_the_run_and_keeps_nothing_for_it():
    runtime = _runtime("run-echo", ["read"])
    client = _client(runtime)

    first = client.post(
        "/v1/agents/runtime/config/", _envelope(runtime, run="run-one-0001"), format="json"
    )
    second = client.post(
        "/v1/agents/runtime/config/", _envelope(runtime, run="run-two-0002"), format="json"
    )

    assert first.status_code == second.status_code == 200
    assert first.json()["run"] == "run-one-0001"
    assert second.json()["run"] == "run-two-0002"
    # Reading config moved nothing, and no field of an old session is sent.
    assert first.json()["configGeneration"] == second.json()["configGeneration"] == 1
    assert not {"sessionUid", "sessionCredential", "expiresAt", "maxExpiresAt"} & set(
        first.json()
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "field,value,code",
    [
        ("schemaVersion", 2, "unsupported_schema_version"),
        ("schemaVersion", True, "unsupported_schema_version"),
        ("harnessLabel", "x" * 129, "invalid_harness_label"),
        ("harnessLabel", 7, "invalid_harness_label"),
        ("client", "phase-cli", "invalid_client"),
        ("client", {"name": "x" * 129}, "invalid_client"),
        ("client", {"version": "x" * 65}, "invalid_client"),
    ],
)
@pytest.mark.parametrize("call", ["config", "context", "capabilities"])
def test_every_runtime_call_checks_what_it_carries(call, field, value, code):
    runtime = _runtime("envelope", ["read"])

    response = _client(runtime).post(
        f"/v1/agents/runtime/{call}/", _envelope(runtime, **{field: value}), format="json"
    )

    assert response.status_code == 400, response.content
    assert response.json()["error"]["code"] == code


@pytest.mark.django_db
def test_oversized_client_metadata_is_refused():
    runtime = _runtime("client-size", ["read"])

    response = _client(runtime).post(
        "/v1/agents/runtime/config/",
        _envelope(runtime, client={"name": "phase-cli", "padding": "x" * 9000}),
        format="json",
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_client"


@pytest.mark.django_db
def test_a_malformed_body_returns_the_error_envelope():
    runtime = _runtime("parse-error", ["read"])
    client = _client(runtime)

    for path in ("/v1/agents/runtime/config/", "/v1/agents/runtime/events/"):
        response = client.post(path, data="{", content_type="application/json")

        assert response.status_code == 400
        assert response.json()["error"]["code"] == "parse_error"


@pytest.mark.django_db
@pytest.mark.parametrize("call", ["config", "context", "capabilities", "events"])
def test_a_body_that_is_not_an_object_returns_the_error_envelope(call):
    runtime = _runtime("not-an-object", ["read"])

    response = _client(runtime).post(
        f"/v1/agents/runtime/{call}/", [1, 2], format="json"
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request_body"


@pytest.mark.django_db
def test_a_network_policy_denial_returns_the_error_envelope(monkeypatch):
    runtime = _runtime("network-policy", ["read"])
    monkeypatch.setattr(IsIPAllowed, "has_permission", lambda *args: False)

    response = _made("list requests", runtime)

    assert response.status_code == 403
    assert response.json()["error"] == {
        "code": "permission_denied",
        "message": IsIPAllowed.message,
        "retryable": False,
        "details": {},
    }


@pytest.mark.django_db
def test_throttling_returns_a_retryable_error_envelope(monkeypatch):
    runtime = _runtime("throttled", ["read"])
    monkeypatch.setattr(PlanBasedRateThrottle, "allow_request", lambda *args: False)
    monkeypatch.setattr(PlanBasedRateThrottle, "wait", lambda *args: 30)

    response = _made("list requests", runtime)

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "throttled"
    assert response.json()["error"]["retryable"] is True
    assert response["Retry-After"] == "30"


@pytest.mark.django_db
def test_an_unexpected_failure_returns_a_retryable_error_envelope(monkeypatch):
    runtime = _runtime("server-error", ["read"])
    monkeypatch.setattr(
        "api.views.agents.views.resolve_workflow_config",
        Mock(side_effect=RuntimeError("boom")),
    )

    response = _made("config", runtime)

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "agent_runtime_error"
    assert response.json()["error"]["retryable"] is True


def _ask(client, dedup_key="aws-deploy-access", **extra):
    return client.post(
        "/v1/agents/requests/",
        {
            "schemaVersion": 1,
            "kind": "setup",
            "serviceType": "aws",
            "credentialProvider": "aws",
            "credentialName": "AWS deploy",
            "markdown": "Connect this Workflow to AWS for deploys.",
            "dedupKey": dedup_key,
            **extra,
        },
        format="json",
    )


@pytest.mark.django_db
def test_a_repeated_ask_returns_the_open_request_with_a_cooldown():
    client = _client(_runtime("dedup-open", ["create", "read", "delete"]))

    first = _ask(client)
    again = _ask(client)

    assert first.status_code == 201, first.content
    assert "cooldown" not in first.json()
    assert again.status_code == 200, again.content
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["cooldown"] is True


@pytest.mark.django_db
def test_a_recent_denial_answers_a_repeated_ask_until_its_cooldown_ends():
    client = _client(_runtime("dedup-denied", ["create", "read", "delete"]))
    first = _ask(client).json()
    denied = AgentRequest.objects.get(id=first["id"])
    denied.status = AgentRequest.DENIED
    denied.resolved_at = timezone.now()
    denied.save(update_fields=["status", "resolved_at"])

    during = _ask(client)
    assert during.status_code == 200, during.content
    assert during.json()["status"] == AgentRequest.DENIED
    assert during.json()["cooldown"] is True

    denied.resolved_at = timezone.now() - timedelta(hours=2)
    denied.save(update_fields=["resolved_at"])
    after = _ask(client)
    assert after.status_code == 201, after.content
    assert after.json()["id"] != first["id"]
    assert after.json()["status"] == AgentRequest.PENDING


@pytest.mark.django_db
@pytest.mark.parametrize("closed", [AgentRequest.CANCELLED, AgentRequest.EXPIRED])
def test_a_closed_request_does_not_block_asking_again(closed):
    client = _client(_runtime(f"dedup-{closed}", ["create", "read", "delete"]))
    first = _ask(client).json()
    AgentRequest.objects.filter(id=first["id"]).update(
        status=closed, resolved_at=timezone.now()
    )

    again = _ask(client)

    assert again.status_code == 201, again.content
    assert again.json()["id"] != first["id"]


@pytest.mark.django_db
def test_agent_request_runtime_uses_human_crud_permissions():
    runtime = _runtime("request-crud", ["read"])
    pending = _pending_request(runtime)
    client = _client(runtime)

    assert client.get("/v1/agents/requests/").status_code == 200
    assert client.get(f"/v1/agents/requests/{pending.id}/").status_code == 200
    assert client.post(
        "/v1/agents/requests/",
        {
            "schemaVersion": 1,
            "kind": "setup",
            "serviceType": "aws",
            "credentialProvider": "aws",
            "credentialName": "Second AWS credential",
            "markdown": "Connect this Workflow to another AWS account.",
            "dedupKey": "request-crud-create-denied",
        },
        format="json",
    ).status_code == 403
    assert client.post(
        f"/v1/agents/requests/{pending.id}/cancel/",
        {},
        format="json",
    ).status_code == 403

    runtime["role"].permissions["permissions"]["AgentRequests"] = [
        "create",
        "delete",
    ]
    runtime["role"].save(update_fields=["permissions"])

    assert client.get("/v1/agents/requests/").status_code == 403
    assert client.get(f"/v1/agents/requests/{pending.id}/").status_code == 403
    assert client.post(
        "/v1/agents/requests/",
        {
            "schemaVersion": 1,
            "kind": "setup",
            "serviceType": "aws",
            "credentialProvider": "aws",
            "credentialName": "Second AWS credential",
            "markdown": "Connect this Workflow to another AWS account.",
            "dedupKey": "request-crud-create-allowed",
        },
        format="json",
    ).status_code == 201
    cancelled = client.post(
        f"/v1/agents/requests/{pending.id}/cancel/",
        {},
        format="json",
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == AgentRequest.CANCELLED


@pytest.mark.django_db
def test_agent_request_runtime_uses_a_members_current_role():
    runtime = _runtime("member-login", ["read"])
    client = _client(runtime, auth_type="User")
    query = {"workflowId": str(runtime["workflow"].id)}

    assert client.get("/v1/agents/requests/", query).status_code == 200

    runtime["role"].permissions["permissions"]["AgentRequests"] = []
    runtime["role"].save(update_fields=["permissions"])

    refused = client.get("/v1/agents/requests/", query)
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "agent_request_forbidden"


@pytest.mark.django_db
def test_a_persons_login_has_to_name_the_workflow_whose_requests_it_lists_or_files():
    runtime = _runtime("requests-workflow-required", ["create", "read"])
    client = _client(runtime, auth_type="User")

    listed = client.get("/v1/agents/requests/")
    filed = _ask(client)

    for response in (listed, filed):
        assert response.status_code == 400, response.content
        assert response.json()["error"]["code"] == "workflow_required"
    assert not AgentRequest.objects.exists()


@pytest.mark.django_db
def test_an_agent_token_cannot_list_or_file_requests_for_another_workflow():
    runtime = _runtime("requests-scope", ["create", "read"])
    other = _runtime("requests-scope-other", ["create", "read"])
    client = _client(runtime)
    elsewhere = str(other["workflow"].id)

    listed = client.get("/v1/agents/requests/", {"workflowId": elsewhere})
    filed = _ask(client, workflowId=elsewhere)

    for response in (listed, filed):
        assert response.status_code == 403, response.content
        assert response.json()["error"]["code"] == "workflow_scope_mismatch"
    assert not AgentRequest.objects.exists()


@pytest.mark.django_db
def test_a_request_by_id_is_read_and_cancelled_in_its_own_workflow():
    """A person's login names no Workflow for one request: it is the
    request's own, and the member has to be allowed to act on it."""

    runtime = _runtime("request-own-workflow", ["read", "delete"])
    pending = _pending_request(runtime)
    client = _client(runtime, auth_type="User")

    read = client.get(f"/v1/agents/requests/{pending.id}/")
    cancelled = client.post(
        f"/v1/agents/requests/{pending.id}/cancel/", {}, format="json"
    )

    assert read.status_code == 200, read.content
    assert read.json()["workflowId"] == str(runtime["workflow"].id)
    assert cancelled.status_code == 200, cancelled.content
    assert cancelled.json()["status"] == AgentRequest.CANCELLED


@pytest.mark.django_db
@_BOTH_LOGINS
def test_a_request_of_a_workflow_the_caller_cannot_use_is_not_found(auth_type):
    runtime = _runtime("request-elsewhere", ["read", "delete"])
    other_workflow = AgentWorkflow.objects.create(
        organisation=runtime["organisation"], agent=runtime["agent"], name="Other"
    )
    elsewhere = _pending_request({**runtime, "workflow": other_workflow})
    foreign = _pending_request(_runtime("request-foreign", ["read", "delete"]))
    client = _client(runtime, auth_type=auth_type)

    for agent_request in (elsewhere, foreign):
        for response in (
            client.get(f"/v1/agents/requests/{agent_request.id}/"),
            client.post(
                f"/v1/agents/requests/{agent_request.id}/cancel/", {}, format="json"
            ),
        ):
            assert response.status_code == 404, response.content
            assert response.json()["error"]["code"] == "agent_request_not_found"
        agent_request.refresh_from_db()
        assert agent_request.status == AgentRequest.PENDING


@pytest.mark.django_db
@_BOTH_LOGINS
def test_a_workflow_named_with_a_request_id_has_to_be_the_requests_own(auth_type):
    runtime = _runtime("request-named-workflow", ["read", "delete"])
    pending = _pending_request(runtime)
    client = _client(runtime, auth_type=auth_type)
    own = str(runtime["workflow"].id)

    assert (
        client.get(f"/v1/agents/requests/{pending.id}/", {"workflowId": own}).status_code
        == 200
    )
    for response in (
        client.get(f"/v1/agents/requests/{pending.id}/", {"workflowId": "another"}),
        client.post(
            f"/v1/agents/requests/{pending.id}/cancel/",
            {"workflowId": "another"},
            format="json",
        ),
    ):
        assert response.status_code == 404, response.content
        assert response.json()["error"]["code"] == "agent_request_not_found"
    cancelled = client.post(
        f"/v1/agents/requests/{pending.id}/cancel/", {"workflowId": own}, format="json"
    )
    assert cancelled.status_code == 200, cancelled.content


@pytest.mark.django_db
def test_cancelling_takes_no_field_but_the_workflow():
    runtime = _runtime("cancel-body", ["read", "delete"])
    pending = _pending_request(runtime)

    response = _client(runtime).post(
        f"/v1/agents/requests/{pending.id}/cancel/", {"status": "approved"}, format="json"
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request_body"


def _granted_credential(runtime):
    credential = ProviderCredentials.objects.create(
        organisation=runtime["organisation"],
        provider="aws",
        name="AWS credential",
        credentials={},
    )
    connection = AgentConnection.objects.create(
        organisation=runtime["organisation"],
        name="AWS connection",
        service_type="aws",
        config={},
        authentication=credential,
        state=AgentConnection.ACTIVE,
    )
    grant = AgentWorkflowGrant.objects.create(
        organisation=runtime["organisation"],
        workflow=runtime["workflow"],
        connection=connection,
        created_by=runtime["member"],
    )
    return credential, grant


def _fail_on_decrypt(monkeypatch):
    monkeypatch.setattr(
        "api.utils.agent_credentials.get_credentials",
        lambda *_args, **_kwargs: pytest.fail(
            "credential decryption ran after access ended"
        ),
    )


@pytest.mark.django_db
@pytest.mark.parametrize("ended", [_delete_token, _expire_token])
def test_credential_resolution_rechecks_agent_token_before_decrypt(monkeypatch, ended):
    runtime = _runtime("decrypt-recheck", ["read"])
    credential, grant = _granted_credential(runtime)
    caller = _caller(runtime)
    _fail_on_decrypt(monkeypatch)
    ended(runtime)

    with pytest.raises(CredentialResolutionError, match="no longer active"):
        resolve_agent_credential(credential, caller, grant=grant)


@pytest.mark.django_db
@_BOTH_LOGINS
@pytest.mark.parametrize("ended", [_disable_agent, _delete_agent, _delete_workflow])
def test_credential_resolution_rechecks_the_workflow_before_decrypt(
    monkeypatch, auth_type, ended
):
    """The Workflow row is locked and read again for each release."""

    runtime = _runtime("decrypt-recheck-workflow", ["read"])
    credential, grant = _granted_credential(runtime)
    caller = _caller(runtime, auth_type=auth_type)
    _fail_on_decrypt(monkeypatch)
    ended(runtime)

    with pytest.raises(CredentialResolutionError, match="unavailable"):
        resolve_agent_credential(credential, caller, grant=grant)


@pytest.mark.django_db
@_BOTH_LOGINS
@pytest.mark.parametrize("taken", [_remove_membership, _take_run_permission])
def test_credential_resolution_rechecks_the_person_before_decrypt(
    monkeypatch, auth_type, taken
):
    runtime = _runtime("decrypt-recheck-person", ["read"])
    credential, grant = _granted_credential(runtime)
    caller = _caller(runtime, auth_type=auth_type)
    _fail_on_decrypt(monkeypatch)
    taken(runtime)

    with pytest.raises(CredentialResolutionError, match="access has been revoked"):
        resolve_agent_credential(credential, caller, grant=grant)


@pytest.mark.django_db
@_BOTH_LOGINS
def test_credential_resolution_rechecks_the_grant_before_decrypt(monkeypatch, auth_type):
    runtime = _runtime("decrypt-recheck-grant", ["read"])
    credential, grant = _granted_credential(runtime)
    caller = _caller(runtime, auth_type=auth_type)
    _fail_on_decrypt(monkeypatch)
    AgentWorkflowGrant.objects.filter(pk=grant.pk).update(deleted_at=timezone.now())

    with pytest.raises(CredentialResolutionError, match="unavailable"):
        resolve_agent_credential(credential, caller, grant=grant)


@pytest.mark.django_db
def test_credential_resolution_locks_the_workflow_the_token_and_the_grant():
    """Each of the three is read again with a row lock before anything is
    decrypted."""

    runtime = _runtime("decrypt-locks", ["read"])
    credential, grant = _granted_credential(runtime)
    caller = _caller(runtime)

    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as queries:
        with pytest.raises(CredentialResolutionError):
            # The stored credential is empty, so the release stops after
            # its checks.
            resolve_agent_credential(credential, caller, grant=grant)

    locked = [
        query["sql"] for query in queries.captured_queries if "FOR UPDATE" in query["sql"]
    ]
    assert len(locked) == 3
    for table, statement in zip(
        ("api_agentworkflow", "api_agenttoken", "api_agentworkflowgrant"), locked
    ):
        assert f'FROM "{table}"' in statement, statement
        assert f'FOR UPDATE OF "{table}"' in statement, statement


def _generation(runtime):
    return AgentWorkflow.objects.get(pk=runtime["workflow"].pk).config_generation


@pytest.mark.django_db
def test_config_says_whether_known_credential_formats_are_looked_for():
    runtime = _runtime("credential-formats", ["read"])
    client = _client(runtime)

    def sent():
        response = client.post(
            "/v1/agents/runtime/config/", _envelope(runtime), format="json"
        )
        assert response.status_code == 200, response.content
        return response.json()["leakProtection"]

    # Off until a member turns it on: only secrets stored in Phase are looked for.
    assert sent() == {"credentialFormats": False}

    UpdateAgentMutation.mutate(
        None,
        _info(runtime["member"]),
        agent_id=runtime["agent"].id,
        detect_credential_formats=True,
    )

    assert sent() == {"credentialFormats": True}


@pytest.mark.django_db
def test_graphql_token_revocation_moves_the_workflows_config_generation():
    runtime = _runtime("graphql-revoke", ["read"])

    result = RevokeAgentTokenMutation.mutate(
        None,
        _info(runtime["member"]),
        token_id=runtime["token"].id,
    )

    runtime["token"].refresh_from_db()
    assert result.token.id == runtime["token"].id
    assert runtime["token"].deleted_at is not None
    assert _generation(runtime) == 2


@pytest.mark.django_db
def test_graphql_token_revocation_rolls_back_if_the_generation_cannot_be_moved(
    monkeypatch,
):
    runtime = _runtime("graphql-revoke-rollback", ["read"])

    def fail(_workflow_ids):
        raise RuntimeError("generation not moved")

    monkeypatch.setattr(
        "backend.graphene.agents.mutations.move_config_generation", fail
    )
    with pytest.raises(RuntimeError, match="generation not moved"):
        RevokeAgentTokenMutation.mutate(
            None,
            _info(runtime["member"]),
            token_id=runtime["token"].id,
        )

    runtime["token"].refresh_from_db()
    assert runtime["token"].deleted_at is None
    assert _generation(runtime) == 1


def _token_holder(runtime, suffix, *, workflows, tokens, assigned=True):
    """Another member of the runtime's organisation, with the given Workflow
    and token permissions, assigned to its Workflow or not."""

    role = Role.objects.create(
        organisation=runtime["organisation"],
        name=f"Agent token role {suffix}",
        permissions={
            "permissions": {"Agents": ["read"]},
            "agent_permissions": {"AgentWorkflows": workflows, "AgentTokens": tokens},
        },
    )
    user = CustomUser.objects.create_user(
        username=f"agent-token-{suffix}", email=f"agent-token-{suffix}@example.com"
    )
    member = OrganisationMember.objects.create(
        organisation=runtime["organisation"], user=user, role=role
    )
    if assigned:
        membership = AgentMembership.objects.create(
            agent=runtime["agent"], member=member, assigned_by=runtime["member"]
        )
        AgentWorkflowMembership.objects.create(
            workflow=runtime["workflow"],
            agent_membership=membership,
            assigned_by=runtime["member"],
        )
    return member


def _revoke(member, runtime):
    return RevokeAgentTokenMutation.mutate(
        None, _info(member), token_id=runtime["token"].id
    )


def _token_is_live(runtime):
    runtime["token"].refresh_from_db()
    return runtime["token"].deleted_at is None


@pytest.mark.django_db
def test_revoking_a_token_needs_permission_to_delete_tokens():
    runtime = _runtime("revoke-no-delete", ["read"])
    member = _token_holder(
        runtime, "no-delete", workflows=["read"], tokens=["create", "read"]
    )

    with pytest.raises(GraphQLError, match="permission to delete AgentTokens"):
        _revoke(member, runtime)

    assert _token_is_live(runtime)


@pytest.mark.django_db
def test_revoking_a_token_needs_access_to_its_workflow():
    runtime = _runtime("revoke-no-workflow", ["read"])
    member = _token_holder(
        runtime,
        "no-workflow",
        workflows=["read"],
        tokens=["create", "read", "delete"],
        assigned=False,
    )

    with pytest.raises(GraphQLError, match="permission to read this Workflow"):
        _revoke(member, runtime)

    assert _token_is_live(runtime)


@pytest.mark.django_db
def test_a_member_of_another_organisation_cannot_revoke_a_token():
    runtime = _runtime("revoke-cross-org", ["read"])
    other = _runtime("revoke-cross-org-other", ["read"])

    with pytest.raises(GraphQLError, match="access to this organisation"):
        _revoke(other["member"], runtime)

    assert _token_is_live(runtime)


@pytest.mark.django_db
def test_reading_a_workflow_is_enough_to_revoke_its_tokens():
    runtime = _runtime("revoke-read-only", ["read"])
    member = _token_holder(
        runtime, "read-only", workflows=["read"], tokens=["read", "delete"]
    )

    _revoke(member, runtime)

    assert not _token_is_live(runtime)
