"""Who filed or cancelled a request through the REST API, as the request and the
organisation's audit log keep it."""

from datetime import timedelta

import pytest
from django.utils import timezone

from api.models import AgentRequest, AuditEvent

from .custom_connections import (
    agent_client,
    ask,
    filed,
    for_workflow,
    member_client,
    use_test_server_keypair,
    workspace,
)


@pytest.fixture(autouse=True)
def server_keypair(monkeypatch):
    use_test_server_keypair(monkeypatch)


@pytest.fixture
def space(db):
    space = workspace("request-actors")
    space.client, _ = agent_client(space)
    for_workflow(space.client, space.workflow)
    space.member_client = for_workflow(member_client(space), space.workflow)
    return space


def _setup(client, **changes):
    return ask(
        client,
        kind="setup",
        serviceType="aws",
        credentialProvider="aws",
        credentialName="AWS deploy",
        markdown="Connect this Workflow to AWS.",
        **changes,
    )


def _cancel(client, agent_request):
    return client.post(
        f"/v1/agents/requests/{agent_request.id}/cancel/", {}, format="json"
    )


def _request_events(agent_request):
    return AuditEvent.objects.filter(
        resource_type=AuditEvent.AGENT_REQUEST, resource_id=str(agent_request.id)
    )


def test_a_member_who_cancels_a_request_is_recorded_as_its_resolver(space):
    agent_request = filed(_setup(space.client))

    response = _cancel(space.member_client, agent_request)

    assert response.status_code == 200, response.content
    agent_request.refresh_from_db()
    assert agent_request.status == AgentRequest.CANCELLED
    assert str(agent_request.resolved_by_id) == str(space.member.id)
    event = _request_events(agent_request).get()
    assert str(event.organisation_id) == str(space.organisation.id)
    assert event.event_type == AuditEvent.UPDATE
    assert (event.actor_type, event.actor_id) == ("user", str(space.member.id))
    assert event.actor_metadata["email"] == space.member.user.email
    assert event.description == "Cancelled Agent request 'Add Connection: AWS deploy'"
    assert event.resource_metadata == {
        "workflow_id": str(space.workflow.id),
        "kind": AgentRequest.SETUP,
        "status": AgentRequest.CANCELLED,
    }


def test_an_agent_that_cancels_a_request_is_recorded_with_its_token(space):
    agent_request = filed(_setup(space.client, title="Need AWS"))

    response = _cancel(space.client, agent_request)

    assert response.status_code == 200, response.content
    agent_request.refresh_from_db()
    assert agent_request.status == AgentRequest.CANCELLED
    assert agent_request.resolved_by is None
    event = _request_events(agent_request).get()
    token = space.client.agent_token
    # The audit log names people: the member who made the token, beside the token.
    assert (event.actor_type, event.actor_id) == ("user", str(space.member.id))
    assert event.actor_metadata["token"] == {
        "id": str(token.id),
        "name": token.name,
        "type": "agent_token",
    }
    assert event.actor_metadata["agent"] == {
        "id": str(space.agent.id),
        "name": space.agent.name,
    }
    assert event.actor_metadata["workflow"] == {
        "id": str(space.workflow.id),
        "name": space.workflow.name,
    }
    assert event.resource_metadata["requested_title"] == "Need AWS"


def test_a_request_that_is_no_longer_pending_records_no_cancel(space):
    agent_request = filed(_setup(space.client))
    assert _cancel(space.member_client, agent_request).status_code == 200

    again = _cancel(space.member_client, agent_request)

    assert again.status_code == 200, again.content
    assert _request_events(agent_request).count() == 1


def test_a_cancel_that_finds_the_request_expired_records_no_cancel(space):
    agent_request = filed(_setup(space.client))
    AgentRequest.objects.filter(id=agent_request.id).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )

    response = _cancel(space.member_client, agent_request)

    assert response.status_code == 200, response.content
    agent_request.refresh_from_db()
    assert agent_request.status == AgentRequest.EXPIRED
    assert agent_request.resolved_by is None
    assert not _request_events(agent_request).exists()


def test_a_member_who_files_a_request_is_recorded(space):
    agent_request = filed(_setup(space.member_client, title="Need AWS"))

    event = _request_events(agent_request).get()
    assert event.event_type == AuditEvent.CREATE
    assert (event.actor_type, event.actor_id) == ("user", str(space.member.id))
    assert event.description == "Created Agent request 'Add Connection: AWS deploy'"
    assert event.resource_metadata == {
        "workflow_id": str(space.workflow.id),
        "kind": AgentRequest.SETUP,
        "status": AgentRequest.PENDING,
        "requested_title": "Need AWS",
    }


def test_a_request_an_agent_files_or_a_member_repeats_records_nothing(space):
    agent_request = filed(_setup(space.client, dedupKey="shared-key-0001"))

    repeated = _setup(space.member_client, dedupKey="shared-key-0001")

    assert repeated.status_code == 200, repeated.content
    assert repeated.json()["id"] == str(agent_request.id)
    assert not _request_events(agent_request).exists()
