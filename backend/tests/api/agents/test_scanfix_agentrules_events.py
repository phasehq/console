"""A proxy event dated after its arrival is stored at its arrival, so it can
never sort above events that happen later, and so is one dated before its
Workflow was made, which could sort below everything or not be read back at
all. The batch is accepted either way, since the proxy keeps resending a
refused one."""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone

from api.models import AgentEvent, AgentWorkflow

from .app_secrets import (
    app_connection,
    grant_app,
    lab,  # noqa: F401
    refusal,
    secrets_url,
    token_client,
)
from .custom_connections import fetch_config, graphql, member_client, post_events


NEWEST_PAGE = """query($o: ID!, $a: ID!) {
  agentEvents(organisationId: $o, agentId: $a, order: "newest", limit: 25) {
    events { eventType eventId }
  }
}"""

ONE_AT_A_TIME = """query($o: ID!, $a: ID!, $order: String!, $before: String) {
  agentEvents(
    organisationId: $o, agentId: $a, order: $order, limit: 1, before: $before
  ) {
    events { eventId }
    nextCursor
  }
}"""


def _proxy_event(**overrides):
    return {
        "eventId": f"agentrules-{uuid4().hex[:12]}",
        "createdAt": timezone.now().isoformat(),
        "eventType": "request",
        "protocol": "http",
        "method": "GET",
        "host": "api.example.com",
        "port": 443,
        "path": "/",
        "provider": "proxy",
        "statusCode": 200,
        "proxyDecision": "allow",
        "outcome": "ok",
        "reason": "connection_allowed",
        "detail": {},
        **overrides,
    }


def _post(client, events):
    return post_events(client, events, batch_id=f"agentrules-{uuid4().hex}")


@pytest.fixture
def reporting(lab):
    """A proxy of the lab's Workflow, and its member able to read Logs."""

    role = lab.member.role
    role.permissions["permissions"]["Logs"] = ["read"]
    role.save()
    lab.client = member_client(lab)
    fetch_config(lab.client, lab.workflow)
    return lab


@pytest.mark.django_db
def test_an_event_dated_after_it_arrives_is_stored_at_its_arrival(reporting):
    future = timezone.now() + timedelta(days=365)

    response = _post(
        reporting.client,
        [_proxy_event(eventId="late-1", createdAt=future.isoformat())],
    )

    assert response.status_code == 202, response.content
    assert response.json()["accepted"] == 1
    stored = AgentEvent.objects.get(event_id="late-1")
    assert stored.proxy_created_at <= stored.ingested_at


@pytest.mark.django_db
def test_an_event_dated_before_it_arrives_keeps_its_own_time(reporting):
    AgentWorkflow.objects.filter(id=reporting.workflow.id).update(
        created_at=timezone.now() - timedelta(days=40)
    )
    earlier = (timezone.now() - timedelta(days=30)).replace(microsecond=0)

    response = _post(
        reporting.client,
        [_proxy_event(eventId="on-time-1", createdAt=earlier.isoformat())],
    )

    assert response.status_code == 202, response.content
    assert AgentEvent.objects.get(event_id="on-time-1").proxy_created_at == earlier


@pytest.mark.django_db
@pytest.mark.parametrize(
    "created_at",
    [
        "0001-01-01T00:00:00Z",
        # Before year 1 once it is put in UTC: the database stores that, and
        # nothing reads it back.
        "0001-01-01T00:00:00+14:00",
        "1969-12-31T23:59:59Z",
        "2020-06-01T12:00:00Z",
    ],
)
def test_an_event_dated_before_its_workflow_is_stored_at_its_arrival(
    reporting, created_at
):
    before = timezone.now()

    response = _post(
        reporting.client, [_proxy_event(eventId="early-1", createdAt=created_at)]
    )

    assert response.status_code == 202, response.content
    assert response.json()["accepted"] == 1
    stored = AgentEvent.objects.get(event_id="early-1")
    assert before <= stored.proxy_created_at <= timezone.now()
    # The log pages past it in both orders.
    for order in ("newest", "oldest"):
        variables = {
            "o": str(reporting.organisation.id),
            "a": str(reporting.agent.id),
            "order": order,
        }
        page = graphql(reporting, ONE_AT_A_TIME, **variables)
        assert page.errors is None, page.errors
        assert page.data["agentEvents"]["events"] == [{"eventId": "early-1"}]
        following = graphql(
            reporting,
            ONE_AT_A_TIME,
            before=page.data["agentEvents"]["nextCursor"],
            **variables,
        )
        assert following.errors is None, following.errors
        assert following.data["agentEvents"]["events"] == []


@pytest.mark.django_db
def test_future_dated_events_never_hide_a_newer_console_event_from_the_newest_page(
    reporting,
):
    future = (timezone.now() + timedelta(days=365)).isoformat()
    response = _post(
        reporting.client,
        [_proxy_event(createdAt=future) for _ in range(26)],
    )
    assert response.status_code == 202, response.content

    # The Console records a write an Agent must ask for itself, at its own
    # time, after the reports above arrived.
    grant_app(reporting, app_connection(reporting, [reporting.dev]))
    asked = token_client(reporting).post(
        secrets_url(reporting.app, "development"),
        {"secrets": [{"key": "DB_PASSWORD", "value": "dev-password-value"}]},
        format="json",
    )
    refusal(asked, 403, "agent_access_ask")

    page = graphql(
        reporting,
        NEWEST_PAGE,
        o=str(reporting.organisation.id),
        a=str(reporting.agent.id),
    )

    assert page.errors is None, page.errors
    events = page.data["agentEvents"]["events"]
    assert events[0]["eventType"] == "app_secrets", [
        event["eventType"] for event in events[:3]
    ]
