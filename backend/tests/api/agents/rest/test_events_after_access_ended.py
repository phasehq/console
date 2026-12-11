"""What a proxy recorded before its access ended still reaches the log when
it arrives soon after, marked so. Nothing else is given to such a caller."""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import (
    Agent,
    AgentEvent,
    AgentToken,
    AgentWorkflow,
    AgentWorkflowMembership,
    Organisation,
)
from api.throttling import PlanBasedRateThrottle
from api.utils.access.middleware import IsIPAllowed
from api.utils.agents import mint_agent_token
from backend.graphene.agents.mutations import (
    RevokeAgentTokenMutation,
    UpdateAgentMutation,
)

from ..custom_connections import (
    SECRETS,
    agent_client,
    custom_connection,
    envelope,
    generation,
    grant,
    member_client,
    use_test_server_keypair,
    workspace,
)


MARK = "received_after_access_ended"
# What each login is refused with once its access ended.
AGENT_REFUSAL = {
    "error": {
        "code": "agent_authentication_failed",
        "message": (
            "The Phase authentication token is invalid, expired, deleted, "
            "or no longer active. Authenticate again with a current token."
        ),
        "retryable": False,
        "details": {},
    }
}
MEMBER_REFUSAL = {
    "error": {
        "code": "agent_access_revoked",
        "message": "The Agent or its Workflow is no longer active.",
        "retryable": False,
        "details": {},
    }
}
LOGINS = pytest.mark.parametrize("login", ["agent", "member"])


@pytest.fixture
def space(db, monkeypatch):
    use_test_server_keypair(monkeypatch)
    space = workspace("late-events")
    # The events these tests send are older than a Workflow made just now.
    AgentWorkflow.objects.filter(pk=space.workflow.pk).update(
        created_at=timezone.now() - timedelta(hours=1)
    )
    space.workflow.refresh_from_db()
    # A proxy of this Agent was running a moment ago.
    Agent.objects.filter(pk=space.agent.pk).update(last_seen_at=timezone.now())
    space.connection = custom_connection(space)
    space.grant = grant(space, space.connection)
    space.token, _, space.bearer = mint_agent_token(
        agent=space.agent,
        workflow=space.workflow,
        name="Late events",
        created_by=space.member,
    )
    return space


def _client(space, login, bearer=None):
    """An Agent token sent in the header as the CLI sends it, or a member's login."""

    if login == "member":
        return member_client(space)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {bearer or space.bearer}")
    return client


def _event(space, event_id, at, **overrides):
    return {
        "eventId": event_id,
        "createdAt": at.isoformat(),
        "grantId": str(space.grant.id),
        "eventType": "request",
        "protocol": "http",
        "method": "GET",
        "host": "api.example.com",
        "port": 443,
        "path": "/v1/items",
        "provider": "http",
        "statusCode": 200,
        "proxyDecision": "allow",
        "outcome": "ok",
        **overrides,
    }


def _upload(client, workflow, events, batch_id="batch-late-0001"):
    return client.post(
        "/v1/agents/runtime/events/",
        {**envelope(workflow), "batchId": batch_id, "events": events},
        format="json",
    )


def _disable(space, ago):
    end = timezone.now() - ago
    Agent.objects.filter(pk=space.agent.pk).update(
        status=Agent.DISABLED,
        updated_at=end,
        last_seen_at=end - timedelta(seconds=30),
    )
    return end


def _expire(space, ago):
    end = timezone.now() - ago
    AgentToken.objects.filter(pk=space.token.pk).update(expires_at=end)
    return end


def _revoke(space, ago):
    end = timezone.now() - ago
    AgentToken.objects.filter(pk=space.token.pk).update(
        deleted_at=end, wrapped_key_share=""
    )
    return end


ENDINGS = pytest.mark.parametrize(
    "login, end",
    [
        ("agent", _disable),
        ("member", _disable),
        ("agent", _expire),
        ("agent", _revoke),
    ],
    ids=["agent-disabled", "member-disabled", "token-expired", "token-revoked"],
)


def _refusal(login):
    return AGENT_REFUSAL if login == "agent" else MEMBER_REFUSAL


def _refused(response, login):
    assert response.status_code == 401, response.content
    assert response.json() == _refusal(login)


def _stored(space):
    return {
        row.event_id: row.detail
        for row in AgentEvent.objects.filter(
            workflow=space.workflow, event_id__startswith="event-"
        )
    }


def _activity(space):
    return (
        AgentToken.objects.get(pk=space.token.pk).last_used_at,
        Agent.objects.get(pk=space.agent.pk).last_seen_at,
    )


def _seen_long_ago(space):
    long_ago = timezone.now() - timedelta(hours=1)
    AgentToken.objects.filter(pk=space.token.pk).update(last_used_at=long_ago)
    Agent.objects.filter(pk=space.agent.pk).update(last_seen_at=long_ago)
    return long_ago


@pytest.mark.django_db
@ENDINGS
def test_what_was_recorded_before_access_ended_is_kept_and_marked(space, login, end):
    client = _client(space, login)
    ended_at = end(space, timedelta(minutes=2))
    AgentToken.objects.filter(pk=space.token.pk).update(
        last_used_at=timezone.now() - timedelta(hours=1)
    )
    activity = _activity(space)
    config_generation = generation(space.workflow)

    response = _upload(
        client,
        space.workflow,
        [
            _event(space, "event-before", ended_at - timedelta(seconds=30)),
            _event(space, "event-after", ended_at + timedelta(seconds=5)),
        ],
    )

    assert response.status_code == 202, response.content
    assert response.json() == {
        "schemaVersion": 1,
        "batchId": "batch-late-0001",
        "accepted": 2,
        "duplicates": 0,
    }
    assert _stored(space) == {
        "event-before": {MARK: True},
        "event-after": {MARK: True},
    }
    connections = AgentEvent.objects.filter(
        workflow=space.workflow, event_id__startswith="event-"
    ).values_list("connection_id", flat=True)
    assert {str(connection) for connection in connections} == {
        str(space.connection.id)
    }
    assert _activity(space) == activity
    assert generation(space.workflow) == config_generation

    resent = _upload(
        client,
        space.workflow,
        [_event(space, "event-before", ended_at - timedelta(seconds=30))],
    )

    assert resent.status_code == 202, resent.content
    assert (resent.json()["accepted"], resent.json()["duplicates"]) == (0, 1)


@pytest.mark.django_db
@pytest.mark.parametrize("end", [_disable, _expire, _revoke])
def test_access_that_ends_after_authentication_is_treated_the_same(space, end):
    client, _ = agent_client(space)
    space.token = client.agent_token
    ended_at = end(space, timedelta(minutes=2))

    response = _upload(
        client,
        space.workflow,
        [_event(space, "event-before", ended_at - timedelta(seconds=30))],
    )

    assert response.status_code == 202, response.content
    assert _stored(space) == {"event-before": {MARK: True}}


@pytest.mark.django_db
@LOGINS
def test_what_was_recorded_before_the_agent_was_disabled_in_the_console_is_kept(
    space, login
):
    client = _client(space, login)
    UpdateAgentMutation.mutate(
        None, space.info, agent_id=space.agent.id, status="disabled"
    )

    response = _upload(
        client,
        space.workflow,
        [_event(space, "event-before", timezone.now() - timedelta(seconds=3))],
    )

    assert response.status_code == 202, response.content
    assert _stored(space) == {"event-before": {MARK: True}}


@pytest.mark.django_db
def test_what_was_recorded_before_the_token_was_revoked_in_the_console_is_kept(space):
    client = _client(space, "agent")
    RevokeAgentTokenMutation.mutate(None, space.info, token_id=space.token.id)

    response = _upload(
        client,
        space.workflow,
        [_event(space, "event-before", timezone.now() - timedelta(seconds=3))],
    )

    assert response.status_code == 202, response.content
    assert _stored(space) == {"event-before": {MARK: True}}


@pytest.mark.django_db
@LOGINS
@pytest.mark.parametrize("deleted", ["workflow", "agent"])
def test_what_was_recorded_before_the_workflow_or_agent_was_deleted_is_kept(
    space, login, deleted
):
    """Deleting either ends the memberships of the Workflow with it."""

    client = _client(space, login)
    if deleted == "workflow":
        AgentWorkflow.objects.create(
            organisation=space.organisation, agent=space.agent, name="Another"
        )
        AgentWorkflow.objects.get(pk=space.workflow.pk).delete()
    else:
        Agent.objects.get(pk=space.agent.pk).delete()

    response = _upload(
        client,
        space.workflow,
        [_event(space, "event-before", timezone.now() - timedelta(seconds=3))],
    )

    assert response.status_code == 202, response.content
    assert _stored(space) == {"event-before": {MARK: True}}


@pytest.mark.django_db
@ENDINGS
def test_an_upload_more_than_ten_minutes_after_the_end_is_refused(space, login, end):
    client = _client(space, login)
    ended_at = end(space, timedelta(minutes=11))

    response = _upload(
        client,
        space.workflow,
        [_event(space, "event-before", ended_at - timedelta(seconds=30))],
    )

    _refused(response, login)
    assert _stored(space) == {}


@pytest.mark.django_db
@ENDINGS
def test_a_batch_with_an_event_dated_well_after_the_end_is_refused_whole(
    space, login, end
):
    client = _client(space, login)
    ended_at = end(space, timedelta(minutes=3))

    response = _upload(
        client,
        space.workflow,
        [
            _event(space, "event-before", ended_at - timedelta(seconds=30)),
            _event(space, "event-later", ended_at + timedelta(minutes=2)),
        ],
    )

    _refused(response, login)
    assert _stored(space) == {}


@pytest.mark.django_db
@LOGINS
def test_a_batch_with_an_event_dated_before_its_workflow_is_refused_whole(
    space, login
):
    client = _client(space, login)
    ended_at = _disable(space, timedelta(minutes=3))

    response = _upload(
        client,
        space.workflow,
        [
            _event(space, "event-before", ended_at - timedelta(seconds=30)),
            _event(
                space,
                "event-undated",
                space.workflow.created_at - timedelta(days=2),
            ),
        ],
    )

    _refused(response, login)
    assert _stored(space) == {}


@pytest.mark.django_db
@LOGINS
def test_a_disabled_agent_that_was_not_in_use_when_it_was_disabled_is_refused(
    space, login
):
    client = _client(space, login)
    ended_at = _disable(space, timedelta(minutes=2))
    _seen_long_ago(space)

    response = _upload(
        client,
        space.workflow,
        [_event(space, "event-before", ended_at - timedelta(seconds=30))],
    )

    _refused(response, login)
    assert _stored(space) == {}


@pytest.mark.django_db
def test_only_an_upload_is_taken_from_a_token_whose_access_ended(space):
    client = _client(space, "agent")
    _disable(space, timedelta(minutes=2))

    _refused(client.options("/v1/agents/runtime/events/"), "agent")


@pytest.mark.django_db
def test_an_unknown_token_is_refused(space):
    _disable(space, timedelta(minutes=2))
    client = _client(space, "agent", bearer="Agent not-a-real-token")

    response = _upload(
        client,
        space.workflow,
        [_event(space, "event-before", timezone.now() - timedelta(minutes=3))],
    )

    _refused(response, "agent")
    assert _stored(space) == {}


@pytest.mark.django_db
def test_a_token_of_another_workflow_is_refused(space):
    other = AgentWorkflow.objects.create(
        organisation=space.organisation, agent=space.agent, name="Other"
    )
    ended_at = _disable(space, timedelta(minutes=2))

    response = _upload(
        _client(space, "agent"),
        other,
        [_event(space, "event-before", ended_at - timedelta(seconds=30))],
    )

    _refused(response, "agent")
    assert not AgentEvent.objects.filter(event_id="event-before").exists()


@pytest.mark.django_db
@LOGINS
@pytest.mark.parametrize(
    "overrides",
    [
        {"eventType": "credential_release"},
        {"eventId": "console-event-before"},
        {"host": ""},
    ],
    ids=["console-event-type", "console-event-id", "invalid-field"],
)
def test_an_event_the_ingest_refuses_refuses_the_batch(space, login, overrides):
    client = _client(space, login)
    ended_at = _disable(space, timedelta(minutes=2))

    response = _upload(
        client,
        space.workflow,
        [
            _event(space, "event-before", ended_at - timedelta(seconds=30)),
            _event(space, "event-other", ended_at - timedelta(seconds=20), **overrides),
        ],
    )

    _refused(response, login)
    assert not AgentEvent.objects.filter(workflow=space.workflow).exists()


@pytest.mark.django_db
@LOGINS
def test_a_person_who_lost_access_to_the_workflow_is_refused(space, login):
    """Only the end of the Agent, the Workflow or the token is excused."""

    client = _client(space, login)
    ended_at = _disable(space, timedelta(minutes=2))
    AgentWorkflowMembership.objects.filter(workflow=space.workflow).update(
        deleted_at=timezone.now()
    )

    response = _upload(
        client,
        space.workflow,
        [_event(space, "event-before", ended_at - timedelta(seconds=30))],
    )

    _refused(response, login)
    assert _stored(space) == {}


@pytest.mark.django_db
@LOGINS
def test_a_person_removed_from_the_workflow_before_it_was_deleted_is_refused(
    space, login
):
    client = _client(space, login)
    AgentWorkflowMembership.objects.filter(workflow=space.workflow).update(
        deleted_at=timezone.now() - timedelta(minutes=1)
    )
    AgentWorkflow.objects.create(
        organisation=space.organisation, agent=space.agent, name="Another"
    )
    AgentWorkflow.objects.get(pk=space.workflow.pk).delete()

    response = _upload(
        client,
        space.workflow,
        [_event(space, "event-before", timezone.now() - timedelta(minutes=2))],
    )

    _refused(response, login)
    assert _stored(space) == {}


@pytest.mark.django_db
@LOGINS
def test_an_organisation_scheduled_for_deletion_is_refused(space, login):
    client = _client(space, login)
    ended_at = _disable(space, timedelta(minutes=2))
    Organisation.objects.filter(pk=space.organisation.pk).update(
        deleted_at=timezone.now()
    )

    response = _upload(
        client,
        space.workflow,
        [_event(space, "event-before", ended_at - timedelta(seconds=30))],
    )

    _refused(response, login)
    assert _stored(space) == {}


@pytest.mark.django_db
@pytest.mark.parametrize("check", ["throttle", "network policy"])
def test_a_throttled_or_network_denied_late_upload_is_refused(
    space, monkeypatch, check
):
    if check == "throttle":
        monkeypatch.setattr(PlanBasedRateThrottle, "allow_request", lambda *args: False)
        monkeypatch.setattr(PlanBasedRateThrottle, "wait", lambda *args: 30)
    else:
        monkeypatch.setattr(IsIPAllowed, "has_permission", lambda *args: False)
    ended_at = _disable(space, timedelta(minutes=2))

    response = _upload(
        _client(space, "agent"),
        space.workflow,
        [_event(space, "event-before", ended_at - timedelta(seconds=30))],
    )

    _refused(response, "agent")
    assert _stored(space) == {}


@pytest.mark.django_db
@LOGINS
def test_a_client_cannot_set_the_mark_itself(space, login):
    client = _client(space, login)

    active = _upload(
        client,
        space.workflow,
        [_event(space, "event-active", timezone.now(), detail={MARK: True})],
        batch_id="batch-late-0001",
    )
    ended_at = _disable(space, timedelta(minutes=2))
    late = _upload(
        client,
        space.workflow,
        [
            _event(
                space,
                "event-before",
                ended_at - timedelta(seconds=30),
                detail={MARK: False, "mode": "censor"},
            )
        ],
        batch_id="batch-late-0002",
    )

    assert (active.status_code, late.status_code) == (202, 202), (
        active.content,
        late.content,
    )
    assert _stored(space) == {
        "event-active": {},
        "event-before": {"mode": "censor", MARK: True},
    }


@pytest.mark.django_db
@LOGINS
def test_once_the_agent_is_enabled_again_uploads_are_not_marked(space, login):
    client = _client(space, login)
    ended_at = _disable(space, timedelta(minutes=2))
    Agent.objects.filter(pk=space.agent.pk).update(
        status=Agent.ACTIVE, updated_at=timezone.now()
    )
    long_ago = _seen_long_ago(space)

    response = _upload(
        client,
        space.workflow,
        [_event(space, "event-before", ended_at - timedelta(seconds=30))],
    )

    assert response.status_code == 202, response.content
    assert _stored(space) == {"event-before": {}}
    last_used_at, last_seen_at = _activity(space)
    assert last_seen_at > long_ago
    if login == "agent":
        assert last_used_at > long_ago


@pytest.mark.django_db
def test_a_disabled_agents_token_is_refused_everywhere_else_at_once(space):
    """Only the event upload takes the token after its Agent is disabled, and
    it answers with counts alone."""

    client = _client(space, "agent")
    stranger = _client(space, "agent", bearer="Agent not-a-real-token")
    UpdateAgentMutation.mutate(
        None, space.info, agent_id=space.agent.id, status="disabled"
    )
    body = envelope(space.workflow)
    secrets_url = f"/v1/secrets/?app_id={uuid4()}&env=Development"
    calls = {
        "config": lambda c: c.post("/v1/agents/runtime/config/", body, format="json"),
        "context": lambda c: c.post("/v1/agents/runtime/context/", body, format="json"),
        "list requests": lambda c: c.get(
            "/v1/agents/requests/", {"workflowId": str(space.workflow.id)}
        ),
        "file a request": lambda c: c.post(
            "/v1/agents/requests/",
            {
                "schemaVersion": 1,
                "workflowId": str(space.workflow.id),
                "kind": "setup",
                "serviceType": "aws",
                "credentialProvider": "aws",
                "credentialName": "AWS deploy",
                "markdown": "Connect this Workflow to AWS for deploys.",
            },
            format="json",
        ),
        "secrets": lambda c: c.get(secrets_url),
    }

    for name, call in calls.items():
        refused, unknown = call(client), call(stranger)
        assert refused.status_code == 401, (name, refused.content)
        assert refused.json() == unknown.json(), name
        assert refused["WWW-Authenticate"] == "Bearer", name
    assert calls["config"](client).json() == AGENT_REFUSAL

    late = _upload(
        client,
        space.workflow,
        [_event(space, "event-before", timezone.now() - timedelta(seconds=3))],
    )

    assert late.status_code == 202, late.content
    assert late.json() == {
        "schemaVersion": 1,
        "batchId": "batch-late-0001",
        "accepted": 1,
        "duplicates": 0,
    }
    for value in SECRETS.values():
        assert value.encode() not in late.content
