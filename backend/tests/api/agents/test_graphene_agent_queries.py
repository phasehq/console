"""The Agents overview loads once an Agent has tokens and has been run. Its
tokens hang off the Workflow, not the Agent, and nothing lists its runs."""

from datetime import timedelta

import pytest
from django.db import connection as db_connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import (
    Agent,
    AgentConnection,
    AgentEvent,
    AgentRequest,
    AgentWorkflowGrant,
    CustomUser,
    Organisation,
    OrganisationMember,
    ProviderCredentials,
    Role,
)
from api.utils.agent_config import get_config_registry
from api.utils.agents import create_agent_with_default_workflow, mint_agent_token
from backend.graphene.agents import queries as agent_queries
from backend.schema import schema


_ACTIONS = ["create", "read", "update", "delete"]


@pytest.fixture
def agent_org(db):
    organisation = Organisation.objects.create(
        name="Agent queries", identity_key="00" * 32
    )
    role = Role.objects.create(
        name="Agent queries operator",
        organisation=organisation,
        permissions={
            "permissions": {
                "Agents": _ACTIONS,
                "AgentConnections": _ACTIONS,
                "AgentRequests": _ACTIONS,
                "Logs": ["read"],
            },
            "agent_permissions": {
                "AgentWorkflows": _ACTIONS,
                "AgentSessions": _ACTIONS,
                "AgentTokens": _ACTIONS,
                "AgentMemberships": _ACTIONS,
            },
        },
    )
    user = CustomUser.objects.create_user(
        username="agent-queries-user", email="agent-queries@example.com"
    )
    member = OrganisationMember.objects.create(
        user=user, organisation=organisation, role=role
    )
    agent, workflow = create_agent_with_default_workflow(
        organisation=organisation,
        name="Queries Agent",
        harness_type=Agent.CLAUDE_CODE,
        created_by=member,
    )
    mint_agent_token(agent=agent, workflow=workflow, name="laptop", created_by=member)

    client = APIClient()
    client.force_authenticate(
        user=user,
        token={
            "auth_type": "User",
            "org_member": member,
            "service_account": None,
            "agent": None,
            "agent_token": None,
            "workflow": None,
            "organisation": organisation,
            "org_only": True,
        },
    )
    response = client.post(
        "/v1/agents/runtime/config/",
        {
            "schemaVersion": 1,
            "workflowId": str(workflow.id),
            "run": "agent-queries",
            "client": {
                "name": "phase-cli",
                "version": "1.0.0",
                "supportedSchemaVersions": [1],
                "protocols": ["http"],
                "injectionActions": ["aws_sigv4"],
                "features": ["provider_rules"],
            },
        },
        format="json",
    )
    assert response.status_code == 200, response.content
    return {
        "organisation": organisation,
        "member": member,
        "agent": agent,
    }


def _execute(query, member, variables):
    request = RequestFactory().post("/graphql/")
    request.user = member.user
    return schema.execute(query, variables=variables, context_value=request)


@pytest.mark.django_db
def test_agents_query_lists_tokens_and_when_the_agent_was_last_seen(agent_org):
    result = _execute(
        """
        query Agents($organisationId: ID!) {
          agents(organisationId: $organisationId) {
            name
            workflows { id }
            tokens { name }
            lastSeenAt
          }
        }
        """,
        agent_org["member"],
        {"organisationId": str(agent_org["organisation"].id)},
    )

    assert result.errors is None, result.errors
    [agent] = result.data["agents"]
    assert agent["name"] == "Queries Agent"
    assert len(agent["workflows"]) == 1
    assert [token["name"] for token in agent["tokens"]] == ["laptop"]
    # The config call the fixture made is what touched it.
    assert agent["lastSeenAt"] is not None


def _schema_names():
    """Every type, field and argument of the schema, by name."""

    names = set()
    for type_name, graphql_type in schema.graphql_schema.type_map.items():
        if type_name.startswith("__"):
            continue
        names.add(type_name)
        for field_name, field in (getattr(graphql_type, "fields", None) or {}).items():
            names.add(f"{type_name}.{field_name}")
            for argument in getattr(field, "args", None) or {}:
                names.add(f"{type_name}.{field_name}({argument})")
    return names


def test_an_event_carries_the_run_that_reported_it_and_no_decision_nothing_records():
    types = schema.graphql_schema.type_map

    assert "AgentEventType.run" in _schema_names()
    [decisions] = [
        graphql_type
        for name, graphql_type in types.items()
        if name.endswith("AgentEventProxyDecisionChoices")
    ]
    assert sorted(decisions.values) == ["ALLOW", "ASK", "BLOCK", "ERROR"]


@pytest.mark.django_db
def test_no_event_can_be_filtered_by_a_decision_nothing_records(agent_org):
    result = _execute(
        """
        query($organisationId: ID!) {
          agentEvents(organisationId: $organisationId, proxyDecision: "auth_deny") {
            hasMore
          }
        }
        """,
        agent_org["member"],
        {"organisationId": str(agent_org["organisation"].id)},
    )

    assert [error.message for error in result.errors] == [
        "Unsupported Agent event proxy decision"
    ]


def _setup_request(agent_org, *, expires_at, name="AWS deploy"):
    workflow = agent_org["agent"].workflows.get()
    connection = AgentConnection.objects.create(
        organisation=agent_org["organisation"],
        name=name,
        service_type="aws",
        config={},
        state=AgentConnection.PENDING_CREDENTIALS,
    )
    return AgentRequest.objects.create(
        organisation=agent_org["organisation"],
        workflow=workflow,
        connection=connection,
        kind=AgentRequest.SETUP,
        service_type="aws",
        credential_provider="aws",
        credential_name=name,
        markdown="Connect this Workflow to AWS.",
        expires_at=expires_at,
    )


_PENDING_REQUESTS = """
query Pending($organisationId: ID!) {
  agentRequests(organisationId: $organisationId, status: "pending") { id }
}
"""


@pytest.mark.django_db
def test_overdue_requests_are_closed_before_listing(agent_org):
    current = _setup_request(
        agent_org, expires_at=timezone.now() + timedelta(days=1), name="Current"
    )
    overdue = _setup_request(
        agent_org, expires_at=timezone.now() - timedelta(minutes=1), name="Overdue"
    )

    result = _execute(
        _PENDING_REQUESTS,
        agent_org["member"],
        {"organisationId": str(agent_org["organisation"].id)},
    )

    assert result.errors is None, result.errors
    assert result.data["agentRequests"] == [{"id": str(current.id)}]
    overdue.refresh_from_db()
    overdue.connection.refresh_from_db()
    assert overdue.status == AgentRequest.EXPIRED
    assert overdue.connection.deleted_at is not None


_REQUESTS_AND_COUNT = """
query Requests($organisationId: ID!) {
  pending: agentRequests(organisationId: $organisationId, status: "pending") { id }
  listed: agentRequests(organisationId: $organisationId) { id status }
  agentRequestQueue(organisationId: $organisationId) { pendingCount }
}
"""


def _overdue_requests(agent_org, count):
    workflow = agent_org["agent"].workflows.get()
    overdue_at = timezone.now() - timedelta(minutes=1)
    return AgentRequest.objects.bulk_create(
        AgentRequest(
            organisation=agent_org["organisation"],
            workflow=workflow,
            kind=AgentRequest.CONTEXT_UPDATE,
            markdown="Overdue.",
            expires_at=overdue_at,
        )
        for _ in range(count)
    )


@pytest.mark.django_db
def test_no_overdue_request_is_listed_as_pending_however_many_there_are(agent_org):
    overdue = _overdue_requests(agent_org, 205)

    result = _execute(
        _REQUESTS_AND_COUNT,
        agent_org["member"],
        {"organisationId": str(agent_org["organisation"].id)},
    )

    assert result.errors is None, result.errors
    assert result.data["pending"] == []
    assert {item["status"] for item in result.data["listed"]} == {"expired"}
    assert result.data["agentRequestQueue"]["pendingCount"] == 0
    assert not AgentRequest.objects.filter(
        id__in=[item.id for item in overdue], status=AgentRequest.PENDING
    ).exists()


@pytest.mark.django_db
def test_overdue_requests_left_open_are_not_listed_as_pending(agent_org, monkeypatch):
    monkeypatch.setattr(agent_queries, "AGENT_REQUEST_EXPIRY_BATCHES", 1)
    _overdue_requests(agent_org, 105)
    current = _setup_request(agent_org, expires_at=timezone.now() + timedelta(days=1))

    result = _execute(
        _REQUESTS_AND_COUNT,
        agent_org["member"],
        {"organisationId": str(agent_org["organisation"].id)},
    )

    assert result.errors is None, result.errors
    assert result.data["pending"] == [{"id": str(current.id)}]
    assert [
        item["id"] for item in result.data["listed"] if item["status"] == "pending"
    ] == [str(current.id)]
    assert result.data["agentRequestQueue"]["pendingCount"] == 1


@pytest.mark.django_db
def test_request_lists_are_capped_with_pending_requests_first(agent_org, monkeypatch):
    monkeypatch.setattr(agent_queries, "AGENT_REQUEST_LIST_LIMIT", 2)
    later = timezone.now() + timedelta(days=1)
    closed = _setup_request(agent_org, expires_at=later, name="Closed")
    AgentRequest.objects.filter(id=closed.id).update(status=AgentRequest.DENIED)
    pending = [
        _setup_request(agent_org, expires_at=later, name=f"Pending {index}")
        for index in range(2)
    ]

    result = _execute(
        """
        query Requests($organisationId: ID!) {
          agentRequests(organisationId: $organisationId) { id status }
        }
        """,
        agent_org["member"],
        {"organisationId": str(agent_org["organisation"].id)},
    )

    assert result.errors is None, result.errors
    assert {item["id"] for item in result.data["agentRequests"]} == {
        str(item.id) for item in pending
    }


@pytest.mark.django_db
def test_request_lists_take_a_limit_within_the_cap(agent_org, monkeypatch):
    monkeypatch.setattr(agent_queries, "AGENT_REQUEST_LIST_LIMIT", 3)
    later = timezone.now() + timedelta(days=1)
    closed = _setup_request(agent_org, expires_at=later, name="Closed")
    AgentRequest.objects.filter(id=closed.id).update(status=AgentRequest.DENIED)
    pending = [
        _setup_request(agent_org, expires_at=later, name=f"Pending {index}")
        for index in range(3)
    ]
    newest_first = [str(item.id) for item in reversed(pending)]

    def listed(limit):
        result = _execute(
            """
            query Requests($organisationId: ID!, $limit: Int) {
              agentRequests(organisationId: $organisationId, limit: $limit) { id }
            }
            """,
            agent_org["member"],
            {"organisationId": str(agent_org["organisation"].id), "limit": limit},
        )
        assert result.errors is None, result.errors
        return [item["id"] for item in result.data["agentRequests"]]

    # The first page is the newest pending requests; the cap still bounds a larger ask.
    assert listed(2) == newest_first[:2]
    assert listed(10) == newest_first
    assert listed(0) == newest_first[:1]


_EVENTS = """
query Events(
  $organisationId: ID!
  $agentId: ID!
  $cursor: String
  $before: String
  $order: String
  $limit: Int
  $start: DateTime
  $end: DateTime
) {
  agentEvents(
    organisationId: $organisationId
    agentId: $agentId
    cursor: $cursor
    before: $before
    order: $order
    limit: $limit
    start: $start
    end: $end
  ) {
    nextCursor
    hasMore
    events { eventId }
  }
}
"""


@pytest.mark.django_db
def test_agent_events_page_back_from_the_newest(agent_org):
    agent = agent_org["agent"]
    for index in range(5):
        AgentEvent.objects.create(
            event_id=f"event-{index}",
            organisation=agent_org["organisation"],
            agent=agent,
            workflow=agent.workflows.get(),
            proxy_created_at=timezone.now(),
            event_type="request",
            protocol="http",
            host="sts.amazonaws.com",
            provider="aws",
            proxy_decision=AgentEvent.ALLOW,
        )
    variables = {
        "organisationId": str(agent_org["organisation"].id),
        "agentId": str(agent.id),
        "order": "newest",
        "limit": 2,
    }

    def page(**overrides):
        result = _execute(_EVENTS, agent_org["member"], {**variables, **overrides})
        assert result.errors is None, result.errors
        return result.data["agentEvents"]

    newest = page()
    assert [event["eventId"] for event in newest["events"]] == ["event-4", "event-3"]
    assert newest["hasMore"] is True
    older = page(before=newest["nextCursor"])
    assert [event["eventId"] for event in older["events"]] == ["event-2", "event-1"]
    oldest = page(before=older["nextCursor"])
    assert [event["eventId"] for event in oldest["events"]] == ["event-0"]
    assert oldest["hasMore"] is False

    newest_seq = str(AgentEvent.objects.get(event_id="event-4").ingest_seq)
    tail = page(order=None, cursor=newest_seq)
    assert tail["events"] == []
    assert tail["nextCursor"] == newest_seq


def _event_at(agent_org, event_id, minutes_ago):
    agent = agent_org["agent"]
    return AgentEvent.objects.create(
        event_id=event_id,
        organisation=agent_org["organisation"],
        agent=agent,
        workflow=agent.workflows.get(),
        proxy_created_at=timezone.now() - timedelta(minutes=minutes_ago),
        event_type="request",
        protocol="http",
        host="sts.amazonaws.com",
        provider="aws",
        proxy_decision=AgentEvent.ALLOW,
    )


@pytest.mark.django_db
def test_agent_event_history_follows_event_time_not_ingest_order(agent_org):
    # Proxies send events in batches, so a late batch carries older events.
    for event_id, minutes_ago in [("b", 20), ("d", 5), ("a", 30), ("c", 10)]:
        _event_at(agent_org, event_id, minutes_ago)
    variables = {
        "organisationId": str(agent_org["organisation"].id),
        "agentId": str(agent_org["agent"].id),
        "limit": 3,
    }

    def page(**overrides):
        result = _execute(_EVENTS, agent_org["member"], {**variables, **overrides})
        assert result.errors is None, result.errors
        return result.data["agentEvents"]

    newest = page(order="newest")
    assert [event["eventId"] for event in newest["events"]] == ["d", "c", "b"]
    assert newest["hasMore"] is True
    rest = page(order="newest", before=newest["nextCursor"])
    assert [event["eventId"] for event in rest["events"]] == ["a"]
    assert rest["hasMore"] is False

    oldest = page(order="oldest")
    assert [event["eventId"] for event in oldest["events"]] == ["a", "b", "c"]
    rest = page(order="oldest", before=oldest["nextCursor"])
    assert [event["eventId"] for event in rest["events"]] == ["d"]


@pytest.mark.django_db
def test_agent_event_history_breaks_time_ties_by_ingest_order(agent_org):
    first = _event_at(agent_org, "first", 5)
    second = _event_at(agent_org, "second", 5)
    AgentEvent.objects.filter(pk=second.pk).update(
        proxy_created_at=first.proxy_created_at
    )
    variables = {
        "organisationId": str(agent_org["organisation"].id),
        "agentId": str(agent_org["agent"].id),
        "order": "newest",
        "limit": 1,
    }

    newest = _execute(_EVENTS, agent_org["member"], variables).data["agentEvents"]
    assert [event["eventId"] for event in newest["events"]] == ["second"]
    rest = _execute(
        _EVENTS, agent_org["member"], {**variables, "before": newest["nextCursor"]}
    ).data["agentEvents"]
    assert [event["eventId"] for event in rest["events"]] == ["first"]


@pytest.mark.django_db
def test_agent_events_filter_by_event_time_range(agent_org):
    for event_id, minutes_ago in [("old", 120), ("mid", 45), ("new", 5)]:
        _event_at(agent_org, event_id, minutes_ago)
    now = timezone.now()
    variables = {
        "organisationId": str(agent_org["organisation"].id),
        "agentId": str(agent_org["agent"].id),
        "order": "newest",
        "start": (now - timedelta(hours=1)).isoformat(),
        "end": (now - timedelta(minutes=30)).isoformat(),
    }

    result = _execute(_EVENTS, agent_org["member"], variables)
    assert result.errors is None, result.errors
    assert [event["eventId"] for event in result.data["agentEvents"]["events"]] == [
        "mid"
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"order": "sideways"}, "Agent event order must be newest or oldest"),
        ({"order": "newest", "before": "42"}, "Agent event cursor is invalid"),
        ({"order": "oldest", "before": "-1:5"}, "Agent event cursor is invalid"),
    ],
)
def test_agent_event_history_rejects_bad_order_and_cursor(
    agent_org, overrides, message
):
    variables = {
        "organisationId": str(agent_org["organisation"].id),
        "agentId": str(agent_org["agent"].id),
        **overrides,
    }

    result = _execute(_EVENTS, agent_org["member"], variables)
    assert result.errors is not None
    assert result.errors[0].message == message


def _grant_connections(agent_org, workflow, names):
    organisation = agent_org["organisation"]
    for name in names:
        credential = ProviderCredentials.objects.create(
            organisation=organisation, provider="aws", name=name, credentials={}
        )
        connection = AgentConnection.objects.create(
            organisation=organisation,
            name=name,
            service_type="aws",
            config=get_config_registry().validate_service_config("aws", {}),
            authentication=credential,
            state=AgentConnection.ACTIVE,
        )
        AgentWorkflowGrant.objects.create(
            organisation=organisation, workflow=workflow, connection=connection
        )


@pytest.mark.django_db
def test_workflow_grants_load_in_a_fixed_number_of_queries(agent_org):
    workflow = agent_org["agent"].workflows.get()

    def load():
        with CaptureQueriesContext(db_connection) as queries:
            result = _execute(
                """
                query Mesh($organisationId: ID!) {
                  agentWorkflows(organisationId: $organisationId) {
                    grants { connection { name authentication { name } } }
                  }
                }
                """,
                agent_org["member"],
                {"organisationId": str(agent_org["organisation"].id)},
            )
        assert result.errors is None, result.errors
        return result.data["agentWorkflows"], len(queries)

    _grant_connections(agent_org, workflow, ["AWS 1"])
    _, baseline = load()
    _grant_connections(agent_org, workflow, ["AWS 2", "AWS 3", "AWS 4"])
    workflows, grown = load()

    assert len(workflows[0]["grants"]) == 4
    assert grown == baseline
