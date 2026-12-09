"""Block and Ask rules on another of a Workflow's Connections that approving a
request would get around, as the request names them to the member approving it."""

from copy import deepcopy
from datetime import timedelta

import pytest
from django.utils import timezone

from api.models import (
    AgentConnection,
    AgentMembership,
    AgentRequest,
    AgentWorkflowGrant,
    AgentWorkflowMembership,
    ProviderCredentials,
)
from api.utils.agent_config import ConfigRegistryError, validate_definition
from api.utils.agents import create_agent_with_default_workflow
from api.utils.request_actions import action_handler

from .app_secrets import app_connection, grant_app, lab, member  # noqa: F401
from .custom_connections import (
    add_member,
    agent_client,
    approve,
    ask,
    bearer_definition,
    custom_connection,
    filed,
    for_workflow,
    grant,
    graphql,
    use_test_server_keypair,
    workspace,
)


BLOCK_WRITES = {
    "version": 1,
    "default": "allow",
    "rules": [
        {"class": name, "effect": "block"} for name in ("create", "update", "delete")
    ],
}
GUARDED = {
    "version": 1,
    "default": "allow",
    "rules": [
        {"class": "delete", "effect": "block"},
        {"match": {"methods": ["POST"], "path": "/admin/*"}, "effect": "ask"},
        {"class": "read", "effect": "allow"},
    ],
}
WITHHELD = {"connectionId": None, "name": None}
REVIEWS = """query($org: ID!, $id: ID!) {
  agentRequests(organisationId: $org, requestId: $id) { actionReview }
}"""


@pytest.fixture(autouse=True)
def server_keypair(monkeypatch):
    use_test_server_keypair(monkeypatch)


@pytest.fixture
def space(db):
    space = workspace("overrides")
    space.client, _ = agent_client(space)
    for_workflow(space.client, space.workflow)
    return space


def _session(space):
    client, _ = agent_client(space)
    return for_workflow(client, space.workflow)


def _review(space, agent_request, viewer):
    """The review as ``viewer`` is served it."""

    result = graphql(
        space,
        REVIEWS,
        member=viewer,
        org=str(space.organisation.id),
        id=str(agent_request.id),
    )
    assert result.errors is None, result.errors
    [item] = result.data["agentRequests"]
    return item["actionReview"]


def _connections_hidden_from(space, label):
    """A member of the Workflow who may read its requests but not Connections."""

    viewer = add_member(
        space.organisation,
        label,
        permissions={"Agents": ["read"], "AgentRequests": ["read"]},
        agent_permissions={"AgentWorkflows": ["read"]},
    )
    AgentWorkflowMembership.objects.create(
        workflow=space.workflow,
        agent_membership=AgentMembership.objects.create(
            agent=space.agent, member=viewer, assigned_by=space.member
        ),
        assigned_by=space.member,
    )
    return viewer


def _other_workflow(space):
    _, workflow = create_agent_with_default_workflow(
        organisation=space.organisation,
        name="Other Agent",
        harness_type="other",
        created_by=space.member,
    )
    return workflow


def _with_policy(connection, policy):
    AgentConnection.objects.filter(pk=connection.pk).update(policy=policy)
    connection.refresh_from_db()
    return connection


# App secrets


def _app_access(space, environments, access="read_write"):
    return filed(
        ask(
            _session(space),
            kind="setup",
            durationSeconds=3600,
            action={
                "type": "agent_connection.app_access",
                "version": 1,
                "appId": str(space.app.id),
                "environments": environments,
                "access": access,
            },
        )
    )


def _environment(environment):
    return {
        "id": str(environment.id),
        "name": environment.name,
        "envType": environment.env_type,
    }


@pytest.mark.django_db
def test_app_access_names_the_rules_of_another_connection_covering_its_environments(
    lab,
):
    guarded = app_connection(
        lab, [lab.dev, lab.prod], policy=BLOCK_WRITES, name="Satcom production"
    )
    grant_app(lab, guarded)

    agent_request = _app_access(lab, ["Development", "Staging"])

    assert _review(lab, agent_request, lab.approver)["overrides"] == [
        {
            "connectionId": str(guarded.id),
            "name": "Satcom production",
            "effect": "block",
            "classes": ["create", "update", "delete"],
            "environments": [_environment(lab.dev)],
            "hiddenEnvironmentCount": 0,
        }
    ]


@pytest.mark.django_db
def test_app_access_names_ask_rules_whatever_level_was_asked_for(lab):
    # The approver may raise Read to Read and write, which lets the writes through.
    asking = app_connection(lab, [lab.dev], name="orders-service writes")
    grant_app(lab, asking)

    agent_request = _app_access(lab, ["Development", "Staging"], access="read")

    assert _review(lab, agent_request, lab.approver)["overrides"] == [
        {
            "connectionId": str(asking.id),
            "name": "orders-service writes",
            "effect": "ask",
            "classes": ["create", "update", "delete"],
            "environments": [_environment(lab.dev)],
            "hiddenEnvironmentCount": 0,
        }
    ]


@pytest.mark.django_db
def test_app_access_names_no_rule_where_nothing_would_be_overridden(lab):
    # Allows every call.
    grant_app(lab, app_connection(lab, [lab.dev, lab.staging], policy={}))
    # Covers none of the environments asked for.
    grant_app(lab, app_connection(lab, [lab.prod], policy=BLOCK_WRITES))
    # Granted to another Workflow.
    elsewhere = app_connection(lab, [lab.dev], policy=BLOCK_WRITES)
    grant_app(lab, elsewhere, workflow=_other_workflow(lab))
    # Granted to this one, then revoked.
    revoked = grant_app(lab, app_connection(lab, [lab.dev], policy=BLOCK_WRITES))
    AgentWorkflowGrant.objects.filter(pk=revoked.pk).update(deleted_at=timezone.now())
    # Granted to this one, and expired.
    grant_app(
        lab,
        app_connection(lab, [lab.staging], policy=BLOCK_WRITES),
        expires_at=timezone.now() - timedelta(minutes=1),
    )
    # The Connection approval would reuse: its own rules are the ones it applies.
    grant_app(lab, app_connection(lab, [lab.dev, lab.staging]))

    agent_request = _app_access(lab, ["Development", "Staging"])

    review = _review(lab, agent_request, lab.approver)
    assert review["current"] is not None
    assert review["overrides"] == []


@pytest.mark.django_db
def test_app_access_names_another_connection_as_the_viewer_may_see_it(lab):
    guarded = app_connection(
        lab,
        [lab.dev, lab.staging],
        policy=BLOCK_WRITES,
        name="orders-service secrets (Development, Staging)",
    )
    grant_app(lab, guarded)
    agent_request = _app_access(lab, ["Development", "Staging"])
    partial = member(lab, "partial", app=lab.app, environments=[lab.dev])

    [entry] = _review(lab, agent_request, partial)["overrides"]

    assert entry["name"] == "orders-service secrets"
    assert entry["environments"] == [_environment(lab.dev)]
    assert entry["hiddenEnvironmentCount"] == 1


@pytest.mark.django_db
def test_app_access_keeps_the_name_of_another_connection_from_a_viewer_without_the_app(
    lab,
):
    guarded = app_connection(
        lab, [lab.dev, lab.prod], policy=BLOCK_WRITES, name="Production writes"
    )
    grant_app(lab, guarded)
    agent_request = _app_access(lab, ["Development"])
    outsider = member(lab, "outsider")

    review = _review(lab, agent_request, outsider)

    [entry] = review["overrides"]
    assert entry["name"] == "App secrets"
    assert "Production writes" not in str(review)


@pytest.mark.django_db
def test_app_access_says_only_that_a_rule_would_be_overridden_to_a_viewer_who_may_not_read_connections(
    lab,
):
    guarded = app_connection(
        lab, [lab.dev], policy=BLOCK_WRITES, name="Satcom production"
    )
    grant_app(lab, guarded)
    blocked = _app_access(lab, ["Development"], access="read")
    viewer = _connections_hidden_from(lab, "hidden-app")

    review = _review(lab, blocked, viewer)

    assert review["overrides"] == [WITHHELD]
    assert "Satcom production" not in str(review)

    # Read access, as asked, overrides no Ask on writes, which is all this one has.
    AgentConnection.objects.filter(pk=guarded.pk).update(policy={})
    grant_app(lab, app_connection(lab, [lab.staging, lab.prod], name="Staging writes"))
    asking = _app_access(lab, ["Staging"], access="read")
    assert len(_review(lab, asking, lab.approver)["overrides"]) == 1
    assert _review(lab, asking, viewer)["overrides"] == []


@pytest.mark.django_db
def test_app_access_names_no_rule_once_approved(lab):
    grant_app(lab, app_connection(lab, [lab.dev], policy=BLOCK_WRITES))
    agent_request = _app_access(lab, ["Development"])
    assert len(_review(lab, agent_request, lab.approver)["overrides"]) == 1

    approve(lab, agent_request, lab.approver_info)
    agent_request.refresh_from_db()
    _with_policy(agent_request.connection, BLOCK_WRITES)

    assert _review(lab, agent_request, lab.approver)["overrides"] == []


# Custom HTTP Connections


def _create(space, host="api.example.com", definition=None, name="Example API (read)"):
    return filed(
        ask(
            space.client,
            action={
                "type": "agent_connection.create",
                "version": 1,
                "serviceType": "http",
                "name": name,
                "definition": definition or bearer_definition(host=host),
            },
        )
    )


def _update(space, connection, **members):
    return filed(
        ask(
            space.client,
            action={
                "type": "agent_connection.update",
                "version": 1,
                "connectionId": str(connection.id),
                **members,
            },
        )
    )


def _guarded(space, connection_definition=None, name="Guarded API", workflow=None):
    connection = _with_policy(
        custom_connection(
            space, connection_definition or bearer_definition(), name=name
        ),
        GUARDED,
    )
    connection.granted = grant(space, connection, workflow)
    return connection


def _overrides(agent_request, viewer):
    return action_handler(agent_request.action).describe(
        agent_request, agent_request.action, viewer
    )["overrides"]


def _named(connection, hosts):
    return [
        {
            "connectionId": str(connection.id),
            "name": connection.name,
            "effect": "block",
            "rule": {"class": "delete"},
            "hosts": hosts,
        },
        {
            "connectionId": str(connection.id),
            "name": connection.name,
            "effect": "ask",
            "rule": {"match": {"methods": ["POST"], "path": "/admin/*"}},
            "hosts": hosts,
        },
    ]


EXAMPLE = [{"match": "exact", "value": "api.example.com"}]


def test_a_new_connection_names_the_rules_of_another_on_the_same_host(space):
    guarded = _guarded(space)

    assert _overrides(_create(space), space.member) == _named(guarded, EXAMPLE)
    assert _overrides(_create(space, host="api.other.example"), space.member) == []


def test_a_new_connection_names_a_default_that_blocks_or_asks(space):
    guarded = _with_policy(
        _guarded(space), {"version": 1, "default": "block", "rules": []}
    )

    assert _overrides(_create(space), space.member) == [
        {
            "connectionId": str(guarded.id),
            "name": "Guarded API",
            "effect": "block",
            "rule": None,
            "hosts": EXAMPLE,
        }
    ]


def test_a_suffix_rule_on_either_side_is_named_by_the_hosts_both_reach(space):
    suffix = {
        **bearer_definition(),
        "hosts": [{"match": "suffix", "value": ".example.com", "port": 443}],
    }
    guarded = _guarded(space, suffix)

    assert _overrides(_create(space), space.member) == _named(guarded, EXAMPLE)
    _with_policy(guarded, {})
    exact = _guarded(space, name="Exact API")
    assert _overrides(_create(space, definition=suffix), space.member) == _named(
        exact, EXAMPLE
    )


def test_a_new_connection_names_no_rule_of_a_connection_the_workflow_does_not_hold(
    space,
):
    _guarded(space, name="Elsewhere", workflow=_other_workflow(space))
    revoked = _guarded(space, name="Revoked")
    AgentWorkflowGrant.objects.filter(pk=revoked.granted.pk).update(
        deleted_at=timezone.now()
    )
    expired = _guarded(space, name="Expired")
    AgentWorkflowGrant.objects.filter(pk=expired.granted.pk).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )
    _with_policy(_guarded(space, name="Unrestricted"), {})

    assert _overrides(_create(space), space.member) == []


def test_an_update_names_the_rules_on_the_hosts_it_adds_and_never_its_own(space):
    guarded = _guarded(space)
    other = custom_connection(
        space, bearer_definition(host="api.other.example"), name="Other API"
    )
    grant(space, other)
    moved = bearer_definition(host="api.other.example")
    moved["hosts"].append({"match": "exact", "value": "api.example.com", "port": 443})

    assert _overrides(_update(space, other, definition=moved), space.member) == (
        _named(guarded, EXAMPLE)
    )
    assert _overrides(_update(space, other, name="Renamed"), space.member) == []
    suffix = bearer_definition()
    suffix["hosts"].append({"match": "suffix", "value": ".example.com", "port": 443})
    assert _overrides(_update(space, guarded, definition=suffix), space.member) == []


def test_an_update_names_no_rule_on_a_host_its_connection_already_reached(space):
    _guarded(space)
    both = bearer_definition(host="api.other.example")
    both["hosts"].append({"match": "exact", "value": "api.example.com", "port": 443})
    other = custom_connection(space, both, name="Other API")
    grant(space, other)
    widened = deepcopy(both)
    widened["hosts"].append(
        {"match": "exact", "value": "files.example.com", "port": 443}
    )

    assert _overrides(_update(space, other, definition=widened), space.member) == []


def test_a_request_no_longer_pending_names_no_rule(space):
    _guarded(space)
    agent_request = _create(space)
    AgentRequest.objects.filter(pk=agent_request.pk).update(status=AgentRequest.DENIED)
    agent_request.refresh_from_db()

    assert _overrides(agent_request, space.member) == []


def test_a_stored_definition_that_a_newer_rule_refuses_is_still_named(space):
    refused = bearer_definition()
    refused["fields"][0]["env"] = "PHASE_API_KEY"
    with pytest.raises(ConfigRegistryError):
        validate_definition(refused)
    guarded = _guarded(space)
    AgentConnection.objects.filter(pk=guarded.pk).update(config=refused)

    assert _overrides(_create(space), space.member) == _named(guarded, EXAMPLE)


def test_a_new_connection_names_the_rules_of_a_packaged_connection_on_its_host(space):
    credential = ProviderCredentials.objects.create(
        organisation=space.organisation,
        provider="cloudflare",
        name="Cloudflare",
        credentials={},
    )
    packaged = AgentConnection.objects.create(
        organisation=space.organisation,
        name="Cloudflare (read-only)",
        service_type="cloudflare",
        config={},
        authentication=credential,
        state=AgentConnection.ACTIVE,
        policy=GUARDED,
    )
    grant(space, packaged)

    assert _overrides(_create(space, host="api.cloudflare.com"), space.member) == (
        _named(packaged, [{"match": "exact", "value": "api.cloudflare.com"}])
    )


def test_a_viewer_who_may_not_read_connections_is_told_only_that_a_rule_is_overridden(
    space,
):
    _guarded(space)
    viewer = _connections_hidden_from(space, "hidden-http")

    review = _review(space, _create(space), viewer)
    assert review["overrides"] == [WITHHELD]
    assert "Guarded API" not in str(review)
    assert _review(space, _create(space, host="api.other.example"), viewer)[
        "overrides"
    ] == []
