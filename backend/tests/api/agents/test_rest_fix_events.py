"""An event names a grant only if that grant is of the caller's own Workflow."""

from datetime import timedelta

import pytest
from django.db import transaction
from django.utils import timezone

from api.models import AgentEvent, AgentWorkflow, AgentWorkflowGrant
from api.utils.agent_access import end_connection_access

from .custom_connections import (
    agent_client,
    custom_connection,
    for_workflow,
    grant,
    post_events,
    refused,
    use_test_server_keypair,
    workspace,
)


@pytest.fixture
def space(db, monkeypatch):
    use_test_server_keypair(monkeypatch)
    space = workspace("event-grants")
    space.connection = custom_connection(space)
    space.grant = grant(space, space.connection)
    space.client, _ = agent_client(space)
    for_workflow(space.client, space.workflow)
    return space


def _event(grant_id, event_id="event-0001"):
    return {
        "eventId": event_id,
        "createdAt": "2026-11-14T10:00:00Z",
        "grantId": str(grant_id),
        "eventType": "request",
        "protocol": "http",
        "host": "api.example.com",
        "provider": "http",
        "proxyDecision": "allow",
    }


def _ship(space, event_id="event-0001", grant_id=None):
    return post_events(
        space.client,
        [_event(grant_id or space.grant.id, event_id)],
        batch_id=f"batch-{event_id}",
    )


def _end(space, *, at, revoke):
    """End the grant at a moment, by expiry or by a member taking it away."""

    if revoke:
        with transaction.atomic():
            end_connection_access(
                AgentWorkflowGrant.objects.filter(id=space.grant.id), ended_at=at
            )
    else:
        AgentWorkflowGrant.objects.filter(id=space.grant.id).update(expires_at=at)


@pytest.mark.parametrize("revoke", [False, True], ids=["expired", "revoked"])
@pytest.mark.parametrize(
    "ago", [timedelta(minutes=5), timedelta(days=30)], ids=["just-now", "long-ago"]
)
def test_a_grant_that_ended_keeps_the_events_of_the_calls_made_under_it(
    space, revoke, ago
):
    """No row says when a proxy started, so a grant of the Workflow is the
    right one for its events however long ago it ended."""

    _end(space, at=timezone.now() - ago, revoke=revoke)

    response = _ship(space)

    assert response.status_code == 202, response.content
    recorded = AgentEvent.objects.get(event_id="event-0001")
    assert str(recorded.connection_id) == str(space.connection.id)


def test_a_grant_of_another_workflow_is_not_named(space):
    other = AgentWorkflow.objects.create(
        organisation=space.organisation, agent=space.agent, name="Other"
    )
    elsewhere = grant(space, custom_connection(space, name="Other API"), other)

    response = _ship(space, grant_id=elsewhere.id)

    error = refused(response, "agent_event_grant_not_found", 404)
    assert error["details"] == {"eventIndexes": [0]}
    assert not AgentEvent.objects.filter(event_id="event-0001").exists()


def test_a_grant_of_another_organisation_is_not_named(space):
    stranger = workspace("event-grants-stranger")
    foreign = grant(stranger, custom_connection(stranger))

    response = _ship(space, grant_id=foreign.id)

    refused(response, "agent_event_grant_not_found", 404)
    assert not AgentEvent.objects.filter(event_id="event-0001").exists()


def test_a_grant_still_in_force_is_named(space):
    assert _ship(space).status_code == 202
    assert AgentEvent.objects.get(event_id="event-0001").connection_id is not None


def test_an_event_is_stored_with_the_run_that_reported_it(space):
    assert _ship(space).status_code == 202

    recorded = AgentEvent.objects.get(event_id="event-0001")
    assert recorded.run == space.client.envelope["run"]
    assert str(recorded.workflow_id) == str(space.workflow.id)


def test_an_event_id_is_stored_once_for_a_workflow_whichever_run_reports_it(space):
    assert _ship(space).json()["accepted"] == 1
    first_run = space.client.envelope["run"]

    # Another start of the proxy, on the same Workflow.
    for_workflow(space.client, space.workflow)
    assert space.client.envelope["run"] != first_run
    again = _ship(space)

    assert again.status_code == 202, again.content
    assert (again.json()["accepted"], again.json()["duplicates"]) == (0, 1)
    assert AgentEvent.objects.get(event_id="event-0001").run == first_run


def test_the_same_event_id_in_another_workflow_is_its_own_event(space):
    other = workspace("event-grants-other")
    elsewhere = grant(other, custom_connection(other))
    other_client, _ = agent_client(other)
    for_workflow(other_client, other.workflow)

    assert _ship(space).json()["accepted"] == 1
    response = post_events(other_client, [_event(elsewhere.id)])

    assert response.json()["accepted"] == 1, response.content
    assert AgentEvent.objects.filter(event_id="event-0001").count() == 2


@pytest.mark.parametrize("run", [None, "short", "has spaces in it", "x" * 129, 7])
def test_events_need_a_run_label(space, run):
    if run is None:
        del space.client.envelope["run"]
    else:
        space.client.envelope["run"] = run

    refused(_ship(space), "invalid_run")
    assert not AgentEvent.objects.filter(event_id="event-0001").exists()


def test_a_batch_with_a_field_the_console_does_not_know_is_refused(space):
    space.client.envelope["sessionUid"] = "left-over"

    error = refused(_ship(space), "unknown_agent_event_field")
    assert error["details"] == {"field": "session_uid"}
