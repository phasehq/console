"""Access policies on a Connection, the secret guard, and a Workflow's allows
for stopped calls."""

from datetime import timedelta

import pytest
from django.test import TestCase
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from graphql import GraphQLError

from api.models import (
    AgentConnection,
    AgentEvent,
    AgentOrganisationSettings,
    AgentRequest,
    AgentWorkflowGrant,
    AuditEvent,
)
from api.utils.agent_access import iso_timestamp
from api.utils.agent_config import ConfigRegistryError, validate_definition
from api.utils.agents import create_agent_workflow
from api.utils.crypto import encrypt_asymmetric
from backend.graphene.agents.mutations import (
    AllowAgentConnectionHostMutation,
    ApproveAgentRequestActionMutation,
    FulfillAgentRequestMutation,
    GrantAgentWorkflowMutation,
    RemoveAgentWorkflowGrantAllowMutation,
    UpdateAgentConnectionMutation,
    UpdateCustomAgentConnectionMutation,
)
from backend.graphene.mutations.syncing import UpdateProviderCredentials
from api.utils.request_actions import action_handler
from backend.schema import schema

from .custom_connections import (
    ACTIONS,
    AWS_MATERIAL,
    POLICY_FEATURES,
    SECRET_GUARD,
    SERVER_KEYPAIR,
    add_member,
    agent_client,
    approve,
    ask,
    bearer_definition,
    custom_connection,
    fetch_config,
    filed,
    generation,
    grant,
    graphql,
    info,
    live_packaged_connection,
    member_client,
    packaged_connection,
    post_events,
    provider_credential,
    refused,
    runtime_post,
    seal,
    set_policy,
    unrestricted_policy,
    use_test_server_keypair,
    workspace,
)


ASK_DELETES = {"version": 1, "default": "allow", "rules": [{"class": "delete", "effect": "ask"}]}
BLOCK_DELETES = {
    "version": 1,
    "default": "allow",
    "rules": [{"class": "delete", "effect": "block"}],
}
DELETE_X = {"match": {"methods": ["DELETE"], "path": "/repos/acme/x"}}


@pytest.fixture(autouse=True)
def server_keypair(monkeypatch):
    use_test_server_keypair(monkeypatch)


@pytest.fixture
def space(db):
    space = workspace("policies")
    space.connection = custom_connection(space, bearer_definition(), name="GitHub")
    space.grant = grant(space, space.connection)
    space.client, space.full_token = agent_client(space)
    space.started = fetch_config(space.client, space.workflow, features=POLICY_FEATURES)
    return space


def _only(payload):
    [connection] = payload["connections"]
    return connection


_set_policy = set_policy


def _grant_packaged(space, connection):
    """Grant a packaged Connection as a member who may read its Integration
    Credential, which granting it needs."""

    role = space.member.role
    role.permissions["permissions"]["IntegrationCredentials"] = ["read"]
    role.save(update_fields=["permissions"])
    return GrantAgentWorkflowMutation.mutate(
        None, space.info, workflow_id=space.workflow.id, connection_id=connection.id
    )


def _allow_action(space, allow=None, **members):
    return {
        "type": "agent_grant.allow",
        "version": 1,
        "connectionId": str(space.connection.id),
        "allow": DELETE_X if allow is None else allow,
        **members,
    }


BLOCKED_CALL = {
    "method": "DELETE",
    "host": "api.example.com",
    "path": "/repos/acme/x",
    "class": "delete",
}


# The policy in a config payload


def test_a_connection_with_no_policy_gains_only_the_documented_keys(space):
    for payload in (space.started, runtime_post(space.client)):
        connection = _only(payload)
        assert connection["policy"] == unrestricted_policy()
        # A call's class comes from its method, so no list travels with it.
        assert "operationClasses" not in connection
        assert "grantExpiresAt" not in connection
        assert payload["expiredConnections"] == []


def test_a_policy_set_by_a_member_reaches_the_proxy(space):
    before = generation(space.workflow)

    stored = _set_policy(space, ASK_DELETES)

    assert stored.policy == ASK_DELETES
    assert AgentConnection.objects.get(id=space.connection.id).policy == ASK_DELETES
    # Changing a policy moves the generation of the Workflows it holds.
    assert generation(space.workflow) == before + 1
    refreshed = runtime_post(space.client)
    assert refreshed["configGeneration"] == before + 1
    assert _only(refreshed)["policy"] == unrestricted_policy(rules=ASK_DELETES["rules"])
    audit = AuditEvent.objects.filter(
        resource_type=AuditEvent.AGENT_CONNECTION,
        resource_id=str(space.connection.id),
        event_type=AuditEvent.UPDATE,
    ).latest("timestamp")
    assert audit.resource_metadata["policy"] == ASK_DELETES
    assert audit.resource_metadata["previous_policy"] == {}
    assert audit.resource_metadata["workflow_ids"] == [str(space.workflow.id)]
    assert "access rules" in audit.description


def test_setting_the_same_policy_again_changes_nothing(space):
    _set_policy(space, ASK_DELETES)
    before = generation(space.workflow)
    audits = AuditEvent.objects.count()

    _set_policy(space, ASK_DELETES)

    assert generation(space.workflow) == before
    assert AuditEvent.objects.count() == audits


@pytest.mark.parametrize("cleared", [None, {}, {"version": 1, "default": "allow", "rules": []}])
def test_a_policy_is_cleared_with_an_empty_one(space, cleared):
    _set_policy(space, BLOCK_DELETES)

    assert _set_policy(space, cleared).policy == {}
    assert _only(runtime_post(space.client))["policy"] == unrestricted_policy()


def test_a_non_allow_default_is_carried(space):
    _set_policy(space, {"version": 1, "default": "ask"})

    policy = _only(runtime_post(space.client))["policy"]
    assert (policy["default"], policy["rules"]) == ("ask", [])


def test_the_context_says_what_the_rules_do_with_each_method(space):
    def markdown():
        return runtime_post(space.client, "context")["markdown"]

    assert "Allowed: GET, HEAD, OPTIONS, POST, PUT, PATCH, DELETE." in markdown()

    writes = ("create", "update", "delete")
    _set_policy(
        space,
        {"version": 1, "rules": [{"class": name, "effect": "ask"} for name in writes]},
    )
    assert "Allowed: GET, HEAD, OPTIONS. Ask first: POST, PUT, PATCH, DELETE." in (
        markdown()
    )

    _set_policy(
        space,
        {
            "version": 1,
            "default": "block",
            "rules": [
                {"class": "read", "effect": "allow"},
                {"match": {"methods": ["DELETE"]}, "effect": "ask"},
                {"match": {"methods": ["POST"], "path": "/repos/*"}, "effect": "allow"},
            ],
        },
    )
    # With a path rule, the per-method part is said to hold only elsewhere.
    assert (
        "On paths with no rule of their own: Allowed: GET, HEAD, OPTIONS. "
        "Ask first: DELETE. Blocked: POST, PUT, PATCH. "
        "Some paths have rules of their own." in markdown()
    )


@pytest.mark.parametrize("path", ["/*", "*"])
def test_a_rule_for_every_path_counts_for_every_call_in_the_context(space, path):
    # Stored as written, as a rule for "*" can only have been.
    AgentConnection.objects.filter(id=space.connection.id).update(
        policy={
            "version": 1,
            "default": "allow",
            "rules": [{"match": {"path": path}, "effect": "block"}],
        }
    )

    markdown = runtime_post(space.client, "context")["markdown"]

    assert "Blocked: GET, HEAD, OPTIONS, POST, PUT, PATCH, DELETE." in markdown
    assert "Allowed:" not in markdown
    assert "rules of their own" not in markdown


def test_one_policy_holds_every_workflow_granted_the_connection(space):
    """The rules are the Connection's; a temporary allow is one Workflow's."""

    other = create_agent_workflow(
        agent=space.agent, name="Second workflow", created_by=space.member
    )
    other_grant = grant(space, space.connection, other)
    other_client, _ = agent_client(space, other)
    fetch_config(other_client, other, features=POLICY_FEATURES)
    ungranted = create_agent_workflow(
        agent=space.agent, name="Third workflow", created_by=space.member
    )
    idle_client, _ = agent_client(space, ungranted)
    fetch_config(idle_client, ungranted, features=POLICY_FEATURES)
    workflows = (space.workflow, other, ungranted)
    before = [generation(workflow) for workflow in workflows]

    _set_policy(space, ASK_DELETES)

    # The generation of every Workflow granted the Connection moves on, and
    # of no other.
    assert [generation(workflow) for workflow in workflows] == [
        before[0] + 1,
        before[1] + 1,
        before[2],
    ]
    expiry = iso_timestamp(timezone.now() + timedelta(hours=1))
    first_allow = {"id": "first", "class": "delete", "expiresAt": expiry, "requestId": "r-1"}
    second_allow = {"id": "second", **DELETE_X, "expiresAt": expiry, "requestId": "r-2"}
    AgentWorkflowGrant.objects.filter(id=space.grant.id).update(
        temporary_allows=[first_allow]
    )
    AgentWorkflowGrant.objects.filter(id=other_grant.id).update(
        temporary_allows=[second_allow]
    )

    first = _only(runtime_post(space.client))["policy"]
    second = _only(runtime_post(other_client))["policy"]
    assert first == unrestricted_policy(
        rules=ASK_DELETES["rules"],
        temporaryAllows=[{"id": "first", "class": "delete", "expiresAt": expiry}],
    )
    # The same rules, and only this Workflow's own allow.
    assert second == unrestricted_policy(
        rules=ASK_DELETES["rules"],
        temporaryAllows=[{"id": "second", **DELETE_X, "expiresAt": expiry}],
    )


def test_a_connection_no_workflow_has_takes_a_policy(db):
    space = workspace("ungranted")
    connection = custom_connection(space)

    stored = _set_policy(space, BLOCK_DELETES, connection)

    assert stored.policy == BLOCK_DELETES
    # A Workflow granted it afterwards is held to the policy already there.
    grant(space, connection)
    client = member_client(space)
    opened = fetch_config(client, space.workflow, features=POLICY_FEATURES)
    assert _only(opened)["policy"] == unrestricted_policy(rules=BLOCK_DELETES["rules"])


@pytest.mark.parametrize(
    "policy,message",
    [
        ({"version": 2, "default": "block"}, "unsupported version"),
        ({"version": 1, "rules": [{"class": "credential_minting", "effect": "allow"}]}, "secret guard"),
        ({"version": 1, "rules": [{"class": "delete"}]}, "effect"),
        ({"version": 1, "extra": True}, "unknown field"),
        ({"version": 1, "rules": [{"class": "admin", "effect": "block"}]}, "expected one of"),
        (
            {"version": 1, "rules": [{"operation": "ec2:TerminateInstances", "effect": "ask"}]},
            "unknown field",
        ),
    ],
)
def test_an_invalid_policy_is_refused(space, policy, message):
    before = generation(space.workflow)

    with pytest.raises(GraphQLError, match=message):
        _set_policy(space, policy)

    space.connection.refresh_from_db()
    assert space.connection.policy == {}
    assert generation(space.workflow) == before


def test_a_postgresql_connection_takes_no_policy(space):
    postgres = packaged_connection(space, "postgres")
    aws = packaged_connection(space, "aws")

    with pytest.raises(GraphQLError, match="only to HTTP Connections"):
        _set_policy(space, BLOCK_DELETES, postgres)
    postgres.refresh_from_db()
    assert postgres.policy == {}
    # An empty policy is no policy.
    assert _set_policy(space, {}, postgres).policy == {}
    assert _set_policy(space, None, postgres).policy == {}
    assert _set_policy(space, BLOCK_DELETES, aws).policy == BLOCK_DELETES


def test_setting_a_policy_needs_permission_to_update_connections(space):
    reader = add_member(
        space.organisation,
        "read-connections",
        permissions={"Agents": ACTIONS, "AgentConnections": ["read"]},
    )
    blind = add_member(
        space.organisation,
        "no-connections",
        permissions={"Agents": ACTIONS, "AgentRequests": ACTIONS},
    )
    stranger = workspace("elsewhere")

    with pytest.raises(GraphQLError, match="permission to update AgentConnections"):
        _set_policy(space, BLOCK_DELETES, member_info=info(reader))
    with pytest.raises(GraphQLError, match="permission to update AgentConnections"):
        _set_policy(space, BLOCK_DELETES, member_info=info(blind))
    with pytest.raises(GraphQLError, match="access to this organisation"):
        _set_policy(space, BLOCK_DELETES, member_info=stranger.info)
    space.connection.refresh_from_db()
    assert space.connection.policy == {}

    # The policy is the Connection's, so it does not take being assigned to
    # any Workflow that uses it.
    editor = add_member(space.organisation, "editor")
    assert _set_policy(space, BLOCK_DELETES, member_info=info(editor)).policy == (
        BLOCK_DELETES
    )


def test_a_deleted_connection_takes_no_policy(space):
    AgentConnection.objects.filter(id=space.connection.id).update(
        deleted_at=timezone.now()
    )

    with pytest.raises(GraphQLError, match="Agent Connection not found"):
        _set_policy(space, BLOCK_DELETES)
    with pytest.raises(GraphQLError, match="Agent Connection not found"):
        _set_policy(space, BLOCK_DELETES, AgentConnection(id="no-such-connection"))


_READ_POLICIES = """
query Policies($organisationId: ID!) {
  agentConnections(organisationId: $organisationId) { id policy }
}
"""
_SAVE_POLICY = """
mutation Save($connectionId: ID!, $policy: GenericScalar, $expectedPolicy: GenericScalar) {
  setAgentConnectionPolicy(
    connectionId: $connectionId, policy: $policy, expectedPolicy: $expectedPolicy
  ) { connection { policy } }
}
"""


def _policy_as_read(space):
    result = graphql(space, _READ_POLICIES, organisationId=str(space.organisation.id))
    assert result.errors is None, result.errors
    listed = {item["id"]: item for item in result.data["agentConnections"]}
    return listed[str(space.connection.id)]["policy"]


def _save_policy(space, policy, **expected):
    return graphql(
        space,
        _SAVE_POLICY,
        connectionId=str(space.connection.id),
        policy=policy,
        **expected,
    )


def test_a_save_from_rules_changed_since_they_were_read_is_refused(space):
    opened = _policy_as_read(space)
    other = add_member(space.organisation, "other-editor")
    _set_policy(space, BLOCK_DELETES, member_info=info(other))
    before = generation(space.workflow)
    audits = AuditEvent.objects.count()

    stale = _save_policy(space, ASK_DELETES, expectedPolicy=opened)
    # Saving the rules the other member set is refused all the same.
    same = _save_policy(space, BLOCK_DELETES, expectedPolicy=opened)

    for result in (stale, same):
        assert result.errors is not None
        assert "The access rules changed after you opened them" in str(result.errors)
    space.connection.refresh_from_db()
    assert space.connection.policy == BLOCK_DELETES
    assert generation(space.workflow) == before
    assert AuditEvent.objects.count() == audits

    # Without the rules it was read from, a save replaces the stored rules.
    unchecked = _save_policy(space, ASK_DELETES)
    assert unchecked.errors is None, unchecked.errors
    space.connection.refresh_from_db()
    assert space.connection.policy == ASK_DELETES


def test_a_save_from_the_rules_in_force_is_kept(space):
    _set_policy(space, BLOCK_DELETES)

    saved = _save_policy(space, ASK_DELETES, expectedPolicy=_policy_as_read(space))

    assert saved.errors is None, saved.errors
    assert saved.data["setAgentConnectionPolicy"]["connection"]["policy"] == ASK_DELETES
    # The rules as stored name the same rules as the rules as read.
    stored = _save_policy(space, None, expectedPolicy=ASK_DELETES)
    assert stored.errors is None, stored.errors
    space.connection.refresh_from_db()
    assert space.connection.policy == {}


@pytest.mark.parametrize("stored,refused", [({}, False), (BLOCK_DELETES, True)])
def test_a_save_from_null_was_read_from_no_rules(space, stored, refused):
    _set_policy(space, stored)

    result = _save_policy(space, ASK_DELETES, expectedPolicy=None)

    assert (
        "The access rules changed after you opened them" in str(result.errors)
    ) is refused
    space.connection.refresh_from_db()
    assert space.connection.policy == (stored if refused else ASK_DELETES)


@pytest.mark.parametrize("expected", ["{}", ["version", 1], 1])
def test_a_save_from_something_other_than_rules_is_refused(space, expected):
    result = _save_policy(space, ASK_DELETES, expectedPolicy=expected)

    assert "The access rules changed after you opened them" in str(result.errors)
    space.connection.refresh_from_db()
    assert space.connection.policy == {}


def test_the_policy_left_the_grant_api():
    graphql_schema = schema.graphql_schema
    mutations = graphql_schema.mutation_type.fields

    assert "setAgentWorkflowGrantPolicy" not in mutations
    assert set(mutations["setAgentConnectionPolicy"].args) == {
        "connectionId",
        "policy",
        "expectedPolicy",
    }
    assert set(mutations["grantAgentWorkflow"].args) == {
        "workflowId",
        "connectionId",
        "expiresAt",
        "grantId",
        "createOnly",
    }
    grant_fields = set(graphql_schema.get_type("AgentWorkflowGrantType").fields)
    assert not {"policy", "managedPolicies", "takesPolicy"} & grant_fields
    assert {"expiresAt", "temporaryAllows", "createdBy"} <= grant_fields
    assert {"policy", "managedPolicies", "takesPolicy"} <= set(
        graphql_schema.get_type("AgentConnectionType").fields
    )


_GRANT_QUERY = """
query Grants($organisationId: ID!) {
  agentWorkflows(organisationId: $organisationId) {
    id
    grants {
      id expiresAt temporaryAllows
      connection { id serviceType policy managedPolicies takesPolicy }
    }
  }
  agentConnections(organisationId: $organisationId) {
    id serviceType policy managedPolicies takesPolicy
  }
}
"""


def test_the_console_reads_a_connections_policy_and_its_locked_secret_guard(space):
    _set_policy(space, ASK_DELETES)
    postgres = packaged_connection(space, "postgres")
    packaged_connection(space, "aws")
    _grant_packaged(space, postgres)
    allow = {
        "id": "allow-1",
        **DELETE_X,
        "expiresAt": iso_timestamp(timezone.now() + timedelta(hours=1)),
        "requestId": "request-1",
    }
    expired = {**allow, "id": "allow-0", "expiresAt": iso_timestamp(timezone.now())}
    AgentWorkflowGrant.objects.filter(id=space.grant.id).update(
        temporary_allows=[expired, allow]
    )

    result = graphql(space, _GRANT_QUERY, organisationId=str(space.organisation.id))

    assert result.errors is None, result.errors
    [workflow] = result.data["agentWorkflows"]
    grants = {item["connection"]["serviceType"]: item for item in workflow["grants"]}
    connections = {
        item["serviceType"]: item for item in result.data["agentConnections"]
    }
    assert grants["http"]["temporaryAllows"] == [allow]
    assert grants["http"]["expiresAt"] is None
    assert grants["postgres"]["temporaryAllows"] == []
    # The same Connection, read from the list or through a grant.
    assert grants["http"]["connection"] == connections["http"]
    assert connections["http"]["policy"] == ASK_DELETES
    # The guard is listed only for a service whose manifest gives it rules.
    assert connections["http"]["managedPolicies"] == []
    assert connections["aws"]["managedPolicies"] == [SECRET_GUARD]
    assert connections["http"]["takesPolicy"] is True
    assert connections["postgres"]["policy"] == {
        "version": 1,
        "default": "allow",
        "rules": [],
    }
    assert connections["postgres"]["managedPolicies"] == []
    assert connections["postgres"]["takesPolicy"] is False


def test_a_custom_connection_on_a_guarded_services_host_shows_the_secret_guard(space):
    # The proxy holds it to GitHub's guard, so the Console lists the guard.
    guarded = custom_connection(
        space, bearer_definition(host="api.github.com"), name="GitHub by hand"
    )

    result = graphql(space, _GRANT_QUERY, organisationId=str(space.organisation.id))

    assert result.errors is None, result.errors
    listed = {item["id"]: item for item in result.data["agentConnections"]}
    assert listed[str(guarded.id)]["managedPolicies"] == [SECRET_GUARD]
    assert listed[str(space.connection.id)]["managedPolicies"] == []


# Clients that do not enforce policies


def test_a_restricted_connection_is_not_sent_to_a_client_without_the_feature(space):
    """A refresh is checked as a start is, so the secret of a Connection that
    gained rules stops reaching a client that cannot enforce them."""

    old = member_client(space)
    assert _only(fetch_config(old, space.workflow))["policy"] == unrestricted_policy()

    _set_policy(space, {"version": 1, "rules": [{"class": "read", "effect": "allow"}]})
    # A policy that cannot stop a call needs no enforcement.
    assert _only(runtime_post(old))["serviceType"] == "http"

    for policy in (ASK_DELETES, BLOCK_DELETES, {"version": 1, "default": "ask"}):
        _set_policy(space, policy)
        refusal = runtime_post(old, expect=400)["error"]
        assert refusal["code"] == "client_capability_mismatch"
        assert refusal["details"]["missingFeatures"] == ["access_policy"]
        assert "secretMaterial" not in str(refusal)
        assert "GitHub" not in runtime_post(old, "context")["markdown"]
        assert _only(runtime_post(space.client))["policy"]["rules"] == (
            policy.get("rules", [])
        )
    assert "GitHub" in runtime_post(space.client, "context")["markdown"]


def test_a_client_without_the_feature_cannot_start_on_a_restricted_connection(space):
    _set_policy(space, BLOCK_DELETES)

    refusal = fetch_config(member_client(space), space.workflow, expect=400)

    assert refusal["error"]["code"] == "client_capability_mismatch"
    assert refusal["error"]["details"]["missingFeatures"] == ["access_policy"]
    # The secret guard alone needs no feature.
    _set_policy(space, None)
    assert _only(fetch_config(member_client(space), space.workflow))["policy"][
        "managed"
    ] == [SECRET_GUARD]


# The secret guard


def test_credential_minting_is_refused_everywhere_it_could_be_written(space):
    minting = {"class": "credential_minting"}
    with pytest.raises(GraphQLError, match="secret guard"):
        _set_policy(space, {"version": 1, "rules": [{**minting, "effect": "allow"}]})
    _set_policy(space, ASK_DELETES)
    refused(ask(space.client, action=_allow_action(space, minting)), "invalid_access_allow")
    refused(
        ask(
            space.client,
            action=_allow_action(
                space, blockedCall={**BLOCKED_CALL, "class": "credential_minting"}
            ),
        ),
        "secret_guard_blocks_call",
    )
    assert not AgentRequest.objects.filter(workflow=space.workflow).exists()


def test_the_secret_guard_is_in_every_http_payload_and_never_stored(space):
    _set_policy(space, BLOCK_DELETES)

    policy = _only(runtime_post(space.client))["policy"]

    assert policy["managed"] == [SECRET_GUARD]
    space.connection.refresh_from_db()
    assert "managed" not in space.connection.policy
    assert "credential_minting" not in str(space.connection.policy)


# Asking to be allowed a stopped call


def test_an_agent_asks_to_be_allowed_a_call_the_policy_asks_about(space):
    _set_policy(space, ASK_DELETES)
    body = {
        "kind": "access_change",
        "title": "Allow DELETE /repos/acme/x on GitHub",
        "durationSeconds": 1800,
        "action": _allow_action(space, blockedCall=BLOCKED_CALL),
    }

    response = ask(space.client, **body)

    assert response.status_code == 201, response.content
    answer = response.json()
    assert answer["kind"] == "access_change"
    assert answer["title"] == body["title"]
    assert answer["durationSeconds"] == 1800
    assert answer["action"] == body["action"]
    assert answer["connectionId"] == str(space.connection.id)
    assert answer["grantId"] == str(space.grant.id)
    stored = AgentRequest.objects.get(id=answer["id"])
    assert (stored.kind, stored.duration_seconds) == ("access_change", 1800)
    # Nothing changes until a member approves.
    space.grant.refresh_from_db()
    assert space.grant.temporary_allows == []


def test_the_title_and_duration_are_filled_in_when_left_out(space):
    _set_policy(space, ASK_DELETES)

    by_match = filed(ask(space.client, action=_allow_action(space)))
    by_class = filed(ask(space.client, action=_allow_action(space, {"class": "delete"})))

    assert by_match.title == "Allow DELETE /repos/acme/x on GitHub"
    assert by_class.title == "Allow delete calls on GitHub"
    assert by_match.duration_seconds == by_class.duration_seconds == 3600


def test_an_allow_that_leaves_the_methods_or_the_path_out_says_it_covers_them_all(space):
    # The proxy lets every method through on a path-only allow, so the title a
    # reviewer approves says so, whatever one call the Agent says was refused.
    _set_policy(space, {"version": 1, "default": "ask", "rules": []})
    refused_get = {"method": "GET", "host": "api.example.com", "path": "/v1/items/1"}

    by_path = filed(
        ask(
            space.client,
            action=_allow_action(
                space, {"match": {"path": "/v1/items/1"}}, blockedCall=refused_get
            ),
        )
    )
    by_methods = filed(
        ask(space.client, action=_allow_action(space, {"match": {"methods": ["GET", "HEAD"]}}))
    )

    assert by_path.title == "Allow any method /v1/items/1 on GitHub"
    assert by_methods.title == "Allow GET/HEAD any path on GitHub"
    review = action_handler(by_path.action).describe(by_path, by_path.action, space.member)
    assert review["title"] == by_path.title


API_HOST = {"match": "exact", "value": "api.example.com", "port": 443}
EXAMPLE_SUFFIX = {"match": "suffix", "value": ".example.com", "port": 443}
PUBLIC_SUFFIX = {"match": "suffix", "value": ".vercel.app", "port": 443}


def _allow_on_hosts(space, hosts, blocked_call=None):
    """File an allow on a custom Connection with these host rules."""

    connection = custom_connection(space, {**bearer_definition(), "hosts": hosts})
    grant(space, connection)
    _set_policy(space, ASK_DELETES, connection)
    members = {} if blocked_call is None else {"blockedCall": blocked_call}
    action = {**_allow_action(space, **members), "connectionId": str(connection.id)}
    return filed(ask(space.client, action=action))


def _review(space, agent_request):
    return action_handler(agent_request.action).describe(
        agent_request, agent_request.action, space.member
    )


def test_the_review_of_an_allow_lists_the_hosts_of_a_custom_connection(space):
    admin = {"match": "exact", "value": "admin.example.com", "port": 443}
    agent_request = _allow_on_hosts(space, [API_HOST, {**admin, "path": "/v1/*"}])

    current = _review(space, agent_request)["current"]

    assert current["hosts"] == [admin, API_HOST]
    assert current["blockedCallCovered"] is None


@pytest.mark.parametrize(
    "rule, host, covered",
    [
        (API_HOST, "sandbox.unrelated-host.test", False),
        (API_HOST, "API.EXAMPLE.COM.", True),
        (EXAMPLE_SUFFIX, "sandbox.example.com", True),
        (EXAMPLE_SUFFIX, "example.com", True),
        (EXAMPLE_SUFFIX, "badexample.com", False),
    ],
)
def test_the_review_of_an_allow_says_whether_the_connection_covers_the_named_host(
    space, rule, host, covered
):
    # The host comes from the Agent: it is checked for the reviewer, never refused.
    agent_request = _allow_on_hosts(space, [rule], {**BLOCKED_CALL, "host": host})

    assert _review(space, agent_request)["current"]["blockedCallCovered"] is covered


@pytest.mark.parametrize(
    "stored, hosts",
    [
        ({"specVersion": 99}, None),
        ({**bearer_definition(), "hosts": "api.example.com"}, None),
        ({**bearer_definition(), "hosts": [{"match": "exact"}]}, None),
        ({**bearer_definition(), "hosts": [PUBLIC_SUFFIX]}, [PUBLIC_SUFFIX]),
    ],
)
def test_an_allow_on_a_stored_definition_the_console_now_refuses_is_still_reviewed(
    space, stored, hosts
):
    with pytest.raises(ConfigRegistryError):
        validate_definition(stored)
    agent_request = _allow_on_hosts(space, [API_HOST], BLOCKED_CALL)
    AgentConnection.objects.filter(id=agent_request.connection_id).update(config=stored)
    agent_request = AgentRequest.objects.get(id=agent_request.id)

    review = _review(space, agent_request)

    assert review["title"] == agent_request.title
    assert review["current"]["hosts"] == hosts
    assert review["current"]["blockedCallCovered"] is (None if hosts is None else False)


def test_approving_adds_a_temporary_allow_to_that_grant(space):
    _set_policy(space, ASK_DELETES)
    agent_request = filed(
        ask(space.client, durationSeconds=1800, action=_allow_action(space, blockedCall=BLOCKED_CALL))
    )
    before = generation(space.workflow)
    started = timezone.now()

    result = approve(space, agent_request)

    assert result.runtime_action == "retry"
    space.grant.refresh_from_db()
    [allow] = space.grant.temporary_allows
    assert allow["match"] == DELETE_X["match"]
    assert allow["requestId"] == str(agent_request.id)
    assert set(allow) == {"id", "match", "expiresAt", "requestId"}
    assert generation(space.workflow) == before + 1
    # The policy itself is untouched.
    space.connection.refresh_from_db()
    assert space.connection.policy == ASK_DELETES
    [sent] = _only(runtime_post(space.client))["policy"]["temporaryAllows"]
    assert sent == {"id": allow["id"], "match": DELETE_X["match"], "expiresAt": allow["expiresAt"]}
    applied = result.request.applied_action
    assert applied["allow"] == DELETE_X
    assert applied["blockedCall"] == BLOCKED_CALL
    assert applied["access"] == {
        "requestedDurationSeconds": 1800,
        "grantedDurationSeconds": 1800,
        "expiresAt": allow["expiresAt"],
    }
    expires_at = parse_datetime(allow["expiresAt"])
    assert timedelta(seconds=1795) < expires_at - started < timedelta(seconds=1805)
    polled = space.client.get(f"/v1/agents/requests/{agent_request.id}/").json()
    assert polled["status"] == "approved"
    assert polled["runtimeAction"] == "retry"
    assert polled["access"] == applied["access"]
    audit = AuditEvent.objects.get(
        resource_type=AuditEvent.AGENT_REQUEST, resource_id=str(agent_request.id)
    )
    assert audit.resource_metadata["applied_action"] == applied


def test_the_reviewer_may_narrow_the_allow_and_change_its_duration(space):
    _set_policy(space, ASK_DELETES)
    agent_request = filed(ask(space.client, action=_allow_action(space, {"class": "delete"})))

    result = approve(
        space, agent_request, action=_allow_action(space), duration_seconds=600
    )

    space.grant.refresh_from_db()
    [allow] = space.grant.temporary_allows
    assert allow["match"] == DELETE_X["match"]
    assert "class" not in allow
    assert result.request.action["allow"] == {"class": "delete"}
    assert result.request.applied_action["access"]["grantedDurationSeconds"] == 600
    assert result.request.applied_action["access"]["requestedDurationSeconds"] == 3600


def test_a_temporary_allow_always_expires_within_the_organisation_maximum(space):
    _set_policy(space, ASK_DELETES)
    agent_request = filed(ask(space.client, action=_allow_action(space)))

    with pytest.raises(GraphQLError, match="always has an expiry"):
        approve(space, agent_request, until_revoked=True)
    with pytest.raises(GraphQLError, match="between 1 and 86400"):
        approve(space, agent_request, duration_seconds=86401)
    with pytest.raises(GraphQLError, match="between 1 and 86400"):
        approve(space, agent_request, duration_seconds=0)

    agent_request.refresh_from_db()
    assert agent_request.status == AgentRequest.PENDING
    assert approve(space, agent_request, duration_seconds=86400).runtime_action == "retry"


def test_an_allow_a_block_rule_covers_is_refused(space):
    _set_policy(
        space,
        {
            "version": 1,
            "rules": [
                {"class": "delete", "effect": "block"},
                {"match": {"methods": ["POST"], "path": "/v1/charges/*"}, "effect": "block"},
                {"class": "create", "effect": "ask"},
            ],
        },
    )

    for allow in (
        {"class": "delete"},
        # Classified as a delete by its method.
        DELETE_X,
        {"match": {"methods": ["POST"], "path": "/v1/charges/ch_1"}},
    ):
        error = refused(
            ask(space.client, action=_allow_action(space, allow)),
            "access_policy_blocks_allow",
        )
        assert "never changes a block" in error["message"]
    # Approval could help here: only an ask rule stands in the way.
    assert ask(
        space.client,
        action=_allow_action(space, {"match": {"methods": ["POST"], "path": "/v1/refunds"}}),
    ).status_code == 201
    assert AgentRequest.objects.filter(workflow=space.workflow).count() == 1


def test_an_approval_is_judged_on_the_rules_the_console_can_read(space):
    _set_policy(space, ASK_DELETES)
    agent_request = filed(ask(space.client, action=_allow_action(space)))
    # A rule by AWS action stored before such rules were dropped.
    by_action = {"operation": "ec2:TerminateInstances", "effect": "ask"}
    AgentConnection.objects.filter(id=space.connection.id).update(
        policy={"version": 1, "default": "block", "rules": [by_action]}
    )

    # Only the default of block is left to judge by, so the allow cannot help.
    with pytest.raises(GraphQLError, match="never changes a block"):
        approve(space, agent_request)

    rules = [by_action, *ASK_DELETES["rules"]]
    AgentConnection.objects.filter(id=space.connection.id).update(
        policy={"version": 1, "default": "block", "rules": rules}
    )
    agent_request.refresh_from_db()
    assert approve(space, agent_request).runtime_action == "retry"


def test_an_allow_is_refused_at_approval_when_the_policy_now_blocks_it(space):
    _set_policy(space, ASK_DELETES)
    agent_request = filed(ask(space.client, action=_allow_action(space)))
    _set_policy(space, BLOCK_DELETES)

    with pytest.raises(GraphQLError, match="never changes a block"):
        approve(space, agent_request)

    space.grant.refresh_from_db()
    assert space.grant.temporary_allows == []


@pytest.mark.parametrize(
    "members,code",
    [
        ({"allow": {}}, "invalid_access_allow"),
        ({"allow": {"class": "delete", "match": {"path": "/x"}}}, "invalid_access_allow"),
        ({"allow": {"match": {"methods": ["delete"]}}}, "invalid_access_allow"),
        ({"allow": {"class": "delete"}, "effect": "allow"}, "invalid_request_action"),
        ({"blockedCall": {"method": "DELETE", "body": "x"}}, "invalid_request_action"),
        ({"blockedCall": {"path": "x" * 4097}}, "invalid_request_action"),
        ({"blockedCall": {"class": "everything"}}, "invalid_request_action"),
        ({"blockedCall": {"class": "admin"}}, "invalid_request_action"),
        ({"blockedCall": {"operation": "ec2:TerminateInstances"}}, "invalid_request_action"),
        ({"allow": {"class": "admin"}}, "invalid_access_allow"),
        ({"allow": {"operation": "ec2:TerminateInstances"}}, "invalid_access_allow"),
        ({"blockedCall": "DELETE /x"}, "invalid_request_action"),
        ({"blockedCall": {"path": "/t/ghp_" + "a" * 24}}, "credential_in_request_action"),
    ],
)
def test_a_malformed_allow_request_is_refused(space, members, code):
    _set_policy(space, ASK_DELETES)

    refused(ask(space.client, action=_allow_action(space, **members)), code)


def test_an_allow_names_a_connection_the_workflow_has_over_http(space):
    postgres = packaged_connection(space, "postgres")
    _grant_packaged(space, postgres)
    ungranted = custom_connection(space, bearer_definition(host="api.other.example"), name="Other")

    refused(
        ask(space.client, action={**_allow_action(space), "connectionId": str(postgres.id)}),
        "access_policy_not_supported",
    )
    refused(
        ask(space.client, action={**_allow_action(space), "connectionId": str(ungranted.id)}),
        "connection_not_in_workflow",
        404,
    )
    refused(
        ask(space.client, kind="connection_update", action=_allow_action(space)),
        "request_kind_mismatch",
    )
    refused(ask(space.client, kind="access_change", markdown="Let me."), "action_required")


def test_expired_allows_are_ignored_on_read_and_pruned(space):
    now = timezone.now()
    live = {"id": "live", "class": "delete", "expiresAt": iso_timestamp(now + timedelta(hours=1))}
    stale = {"id": "stale", **DELETE_X, "expiresAt": iso_timestamp(now - timedelta(seconds=1))}
    AgentWorkflowGrant.objects.filter(id=space.grant.id).update(
        temporary_allows=[stale, live]
    )
    AgentConnection.objects.filter(id=space.connection.id).update(policy=ASK_DELETES)

    sent = _only(runtime_post(space.client))["policy"]

    assert [allow["id"] for allow in sent["temporaryAllows"]] == ["live"]
    space.grant.refresh_from_db()
    assert space.grant.temporary_allows == [live]


def test_a_pending_allow_answers_a_repeated_ask_but_an_approved_one_does_not(space):
    _set_policy(space, ASK_DELETES)
    first = filed(ask(space.client, action=_allow_action(space)))

    # While the request waits, it answers the repeat.
    repeated = ask(space.client, action=_allow_action(space))
    assert repeated.status_code == 200
    assert repeated.json()["id"] == str(first.id)

    approve(space, first)

    # Once approved it answers nothing: a member may have removed the allow.
    again = ask(space.client, action=_allow_action(space))
    assert again.status_code == 201, again.content
    assert again.json()["id"] != str(first.id)


def test_an_explicit_dedup_key_reused_after_an_approval_is_not_a_conflict(space):
    _set_policy(space, ASK_DELETES)
    first = filed(
        ask(space.client, action=_allow_action(space), dedupKey="delete-x")
    )
    approve(space, first)

    again = ask(space.client, action=_allow_action(space), dedupKey="delete-x")

    assert again.status_code == 201, again.content
    assert again.json()["id"] != str(first.id)


def test_the_generation_moves_only_after_the_approval_commits(space):
    # The runtime locks a Workflow and then a grant, so the approval, which
    # holds the grant lock, must not touch the Workflow row before it commits.
    _set_policy(space, ASK_DELETES)
    agent_request = filed(ask(space.client, action=_allow_action(space)))
    before = generation(space.workflow)

    with TestCase.captureOnCommitCallbacks(execute=False) as callbacks:
        ApproveAgentRequestActionMutation.mutate(
            None,
            space.info,
            request_id=agent_request.id,
            expected_revision=str(agent_request.revision),
        )

    assert generation(space.workflow) == before
    assert len(callbacks) == 1
    callbacks[0]()
    assert generation(space.workflow) == before + 1


def test_a_grant_holds_a_bounded_number_of_live_allows(space):
    _set_policy(space, ASK_DELETES)
    expiry = iso_timestamp(timezone.now() + timedelta(hours=1))
    AgentWorkflowGrant.objects.filter(id=space.grant.id).update(
        temporary_allows=[
            {"id": str(index), "class": "delete", "expiresAt": expiry} for index in range(50)
        ]
    )
    agent_request = filed(ask(space.client, action=_allow_action(space)))

    with pytest.raises(GraphQLError, match="already has 50 temporary allows"):
        approve(space, agent_request)


def test_the_organisation_maximum_limits_what_an_allow_may_ask_for(space):
    _set_policy(space, ASK_DELETES)
    AgentOrganisationSettings.objects.create(
        organisation=space.organisation,
        max_request_duration_seconds=900,
        default_request_duration_seconds=600,
    )

    error = refused(
        ask(space.client, durationSeconds=901, action=_allow_action(space)),
        "invalid_duration",
    )
    assert "900" in error["message"]
    assert filed(ask(space.client, action=_allow_action(space))).duration_seconds == 600


# What the proxy reports


def _event(event_id, **members):
    return {
        "eventId": event_id,
        "createdAt": "2026-11-14T10:00:00.000000Z",
        "eventType": "request",
        "protocol": "http",
        "method": "DELETE",
        "host": "api.example.com",
        "port": 443,
        "path": "/repos/acme/x",
        "provider": "http",
        "statusCode": 403,
        "proxyDecision": "block",
        "outcome": "denied",
        **members,
    }


def _ship(space, *events):
    return post_events(space.client, list(events), batch_id="policy-events")


def test_events_for_stopped_calls_and_scrubbed_responses_are_accepted(space):
    detail = {
        "connectionId": str(space.connection.id),
        "connectionName": "GitHub",
        "class": "delete",
        "method": "DELETE",
        "path": "/repos/acme/" + "x" * 2000,
    }
    rule = {"match": {"methods": ["DELETE"], "path": "/repos/*"}, "effect": "block"}

    response = _ship(
        space,
        _event(
            "blocked",
            grantId=str(space.grant.id),
            reason="agent_access_policy_blocked",
            detail={**detail, "rule": rule},
        ),
        _event(
            "asked",
            grantId=str(space.grant.id),
            proxyDecision="ask",
            reason="agent_access_policy_ask",
            detail={**detail, "rule": {"class": "delete", "effect": "ask"}},
        ),
        _event(
            "default",
            grantId=str(space.grant.id),
            reason="agent_access_policy_blocked",
            detail={**detail, "rule": "default"},
        ),
        _event(
            "guard",
            grantId=str(space.grant.id),
            reason="agent_access_policy_blocked",
            detail={**detail, "class": "credential_minting", "rule": "secret_guard"},
        ),
        _event(
            "guard-rule",
            reason="agent_access_policy_blocked",
            detail={"rule": {"class": "credential_minting", "effect": "block"}},
        ),
        _event(
            "scrubbed",
            eventType="response_scrubbed",
            statusCode=200,
            proxyDecision="allow",
            outcome="success",
            provider="aws",
            reason="credential_response_scrubbed",
            detail={"scrubbed_fields": 3, "format": "xml"},
        ),
    )

    assert response.status_code == 202, response.content
    assert response.json()["accepted"] == 6
    events = {
        event.event_id: event
        for event in AgentEvent.objects.filter(run=space.client.envelope["run"])
    }
    assert events["blocked"].detail["rule"] == rule
    assert events["blocked"].detail["connection_id"] == str(space.connection.id)
    assert events["blocked"].detail["class"] == "delete"
    assert events["blocked"].reason == "agent_access_policy_blocked"
    assert str(events["blocked"].connection_id) == str(space.connection.id)
    assert events["asked"].proxy_decision == AgentEvent.ASK
    assert events["default"].detail["rule"] == "default"
    assert events["guard"].detail["rule"] == "secret_guard"
    assert events["scrubbed"].event_type == "response_scrubbed"


@pytest.mark.parametrize(
    "detail",
    [
        {"matched": {"class": "delete", "effect": "block"}},
        {"path": "/" + "x" * 4096},
        {"connectionName": "x" * 513},
    ],
)
def test_event_detail_stays_bounded(space, detail):
    response = _ship(space, _event("bounded", detail=detail))

    assert response.status_code == 400, response.content
    assert not AgentEvent.objects.filter(event_id="bounded").exists()


@pytest.mark.parametrize(
    "rule,kept",
    [
        # A rule kind or a class this Console no longer knows, as a CLI one
        # version behind or ahead may report it.
        ({"operation": "ec2:TerminateInstances", "effect": "ask"}, {"effect": "ask"}),
        ({"class": "admin", "effect": "block"}, {"effect": "block"}),
        (
            {"class": "delete", "effect": "block", "note": "x"},
            {"class": "delete", "effect": "block"},
        ),
        ({"match": {"methods": ["GET"], "query": "x"}, "effect": "allow"}, {"effect": "allow"}),
        ({"match": {"path": "relative"}, "effect": "block"}, {"effect": "block"}),
        ({"class": "delete"}, {"class": "delete"}),
        ({"kind": "later", "effect": "later"}, None),
        (["delete"], None),
    ],
)
def test_a_rule_the_console_cannot_read_is_cut_and_the_batch_kept(space, rule, kept):
    """The proxy resends a refused batch for good, so an event is stored with
    what the Console knows of its rule, and the rest of the batch with it."""

    detail = {
        "connectionId": str(space.connection.id),
        "class": "delete",
        "method": "DELETE",
    }

    response = _ship(
        space,
        _event("odd-rule", grantId=str(space.grant.id), detail={**detail, "rule": rule}),
        _event("plain", grantId=str(space.grant.id), detail={**detail, "rule": "default"}),
    )

    assert response.status_code == 202, response.content
    assert response.json()["accepted"] == 2
    stored = AgentEvent.objects.get(event_id="odd-rule").detail
    assert stored.get("rule") == kept
    assert ("rule" in stored) is (kept is not None)
    # The rest of the event's detail is kept as it was sent.
    assert {key: stored[key] for key in ("connection_id", "class", "method")} == {
        "connection_id": str(space.connection.id),
        "class": "delete",
        "method": "DELETE",
    }
    assert AgentEvent.objects.get(event_id="plain").detail["rule"] == "default"


# Ending a temporary allow early


def _remove_allow(space, allow_id, target=None, member_info=None):
    return RemoveAgentWorkflowGrantAllowMutation.mutate(
        None,
        member_info or space.info,
        grant_id=(target or space.grant).id,
        allow_id=allow_id,
    ).grant


def _store_allows(space, *allows):
    AgentConnection.objects.filter(id=space.connection.id).update(policy=ASK_DELETES)
    AgentWorkflowGrant.objects.filter(id=space.grant.id).update(
        temporary_allows=list(allows)
    )


def _live_allow(allow_id, **members):
    expires = iso_timestamp(timezone.now() + timedelta(hours=1))
    return {"id": allow_id, **(members or {"class": "delete"}), "expiresAt": expires}


def test_removing_an_allow_ends_it_and_moves_the_generation(space):
    first, second = _live_allow("first"), _live_allow("second", **DELETE_X)
    _store_allows(space, first, second)
    before = generation(space.workflow)

    result = _remove_allow(space, "first")

    assert [allow["id"] for allow in result.temporary_allows] == ["second"]
    space.grant.refresh_from_db()
    assert space.grant.temporary_allows == [second]
    space.connection.refresh_from_db()
    assert space.connection.policy == ASK_DELETES
    assert generation(space.workflow) == before + 1
    [sent] = _only(runtime_post(space.client))["policy"]["temporaryAllows"]
    assert sent["id"] == "second"
    audit = AuditEvent.objects.filter(
        resource_type=AuditEvent.AGENT_CONNECTION,
        resource_id=str(space.connection.id),
        event_type=AuditEvent.UPDATE,
    ).latest("timestamp")
    assert audit.resource_metadata["allow"] == first
    assert audit.resource_metadata["grant_id"] == str(space.grant.id)


@pytest.mark.parametrize("allow_id", ["missing", ""])
def test_an_unknown_allow_is_not_found(space, allow_id):
    _store_allows(space, _live_allow("live"))
    before = generation(space.workflow)

    with pytest.raises(GraphQLError, match="Temporary allow not found"):
        _remove_allow(space, allow_id)

    space.grant.refresh_from_db()
    assert [allow["id"] for allow in space.grant.temporary_allows] == ["live"]
    assert generation(space.workflow) == before


def test_an_expired_allow_is_not_found(space):
    stale = {
        "id": "stale",
        **DELETE_X,
        "expiresAt": iso_timestamp(timezone.now() - timedelta(seconds=1)),
    }
    _store_allows(space, stale)

    with pytest.raises(GraphQLError, match="Temporary allow not found"):
        _remove_allow(space, "stale")


def test_an_allow_cannot_be_removed_twice(space):
    _store_allows(space, _live_allow("once"))
    _remove_allow(space, "once")

    with pytest.raises(GraphQLError, match="Temporary allow not found"):
        _remove_allow(space, "once")


def test_removing_an_allow_needs_what_granting_needs(space):
    _store_allows(space, _live_allow("kept"))
    outsider = add_member(space.organisation, "outsider")
    reader = add_member(
        space.organisation,
        "no-connections",
        permissions={"Agents": ACTIONS, "AgentRequests": ACTIONS},
    )
    stranger = workspace("elsewhere")

    with pytest.raises(GraphQLError, match="update this Workflow"):
        _remove_allow(space, "kept", member_info=info(outsider))
    with pytest.raises(GraphQLError):
        _remove_allow(space, "kept", member_info=info(reader))
    with pytest.raises(GraphQLError, match="access to this organisation"):
        _remove_allow(space, "kept", member_info=stranger.info)
    space.grant.refresh_from_db()
    assert [allow["id"] for allow in space.grant.temporary_allows] == ["kept"]


def test_an_ended_grant_has_no_allow_to_remove(space):
    _store_allows(space, _live_allow("gone"))
    space.grant.delete()

    with pytest.raises(GraphQLError, match="Grant not found"):
        _remove_allow(space, "gone")


def test_the_connection_type_says_whether_it_takes_a_policy(space):
    packaged_connection(space, "postgres")

    result = graphql(
        space,
        "query($organisationId: ID!) { agentConnections(organisationId: $organisationId)"
        " { serviceType takesPolicy } }",
        organisationId=str(space.organisation.id),
    )

    assert result.errors is None, result.errors
    takes = {item["serviceType"]: item["takesPolicy"] for item in result.data["agentConnections"]}
    assert takes == {"http": True, "postgres": False}


# AWS calls, classed by their method like any other


BLOCKED_AWS_CALL = {
    "method": "POST",
    "host": "ec2.us-east-2.amazonaws.com",
    "path": "/",
    "class": "create",
}
AWS_POST = {"match": {"methods": ["POST"], "path": "/"}}


@pytest.fixture
def aws(db):
    """A Workflow with a live AWS Connection and a custom HTTP one."""

    space = workspace("aws-actions")
    space.connection = live_packaged_connection(space, "aws", AWS_MATERIAL, name="AWS")
    space.grant = grant(space, space.connection)
    space.http = custom_connection(space, bearer_definition(), name="Example API")
    space.http_grant = grant(space, space.http)
    space.client, space.full_token = agent_client(space)
    space.started = fetch_config(space.client, space.workflow, features=POLICY_FEATURES)
    return space


def _connection(payload, connection):
    [found] = [
        item for item in payload["connections"] if item["connectionId"] == str(connection.id)
    ]
    return found


def test_an_aws_connection_takes_the_same_rules_as_any_http_connection(aws):
    policy = {
        "version": 1,
        "default": "allow",
        "rules": [
            {"class": "create", "effect": "ask"},
            {"class": "delete", "effect": "block"},
            {"match": {"methods": ["GET"], "path": "/admin/*"}, "effect": "block"},
        ],
    }

    stored = _set_policy(aws, policy)

    assert stored.policy == policy
    sent = _connection(runtime_post(aws.client), aws.connection)
    assert sent["policy"] == unrestricted_policy(rules=policy["rules"])
    # No list of AWS actions travels with it.
    assert not {"actionClasses", "operationClasses"} & set(sent)
    for rule in (
        {"operation": "ec2:TerminateInstances", "effect": "ask"},
        {"class": "admin", "effect": "block"},
    ):
        with pytest.raises(GraphQLError):
            _set_policy(aws, {"version": 1, "rules": [rule]})


def test_an_agent_asks_to_be_allowed_an_aws_call_by_its_method_and_path(aws):
    _set_policy(aws, {"version": 1, "rules": [{"class": "create", "effect": "ask"}]})
    action = _allow_action(aws, AWS_POST, blockedCall=BLOCKED_AWS_CALL)

    response = ask(aws.client, kind="access_change", durationSeconds=900, action=action)

    assert response.status_code == 201, response.content
    answer = response.json()
    assert answer["action"] == action
    assert answer["title"] == "Allow POST / on AWS"

    result = approve(aws, AgentRequest.objects.get(id=answer["id"]))

    assert result.runtime_action == "retry"
    aws.grant.refresh_from_db()
    [allow] = aws.grant.temporary_allows
    assert allow["match"] == AWS_POST["match"]
    refreshed = runtime_post(aws.client)
    sent = _connection(refreshed, aws.connection)
    assert sent["policy"]["temporaryAllows"] == [
        {"id": allow["id"], **AWS_POST, "expiresAt": allow["expiresAt"]}
    ]
    # The other Connection of the same Workflow is not opened by it.
    other = _connection(refreshed, aws.http)
    assert other["policy"]["temporaryAllows"] == []


def test_the_review_of_an_aws_allow_lists_no_hosts(aws):
    _set_policy(aws, {"version": 1, "rules": [{"class": "create", "effect": "ask"}]})
    agent_request = filed(
        ask(aws.client, action=_allow_action(aws, AWS_POST, blockedCall=BLOCKED_AWS_CALL))
    )

    current = _review(aws, agent_request)["current"]

    assert not {"hosts", "blockedCallCovered"} & set(current)


def test_an_allow_for_an_aws_post_is_refused_when_creates_are_blocked(aws):
    """Most AWS calls are POSTs, so a block on creates stops them whatever
    action each names."""

    _set_policy(aws, {"version": 1, "rules": [{"class": "create", "effect": "block"}]})

    for path in ("/", "/2015-03-31/functions"):
        post = {"match": {"methods": ["POST"], "path": path}}
        error = refused(
            ask(aws.client, action=_allow_action(aws, post)),
            "access_policy_blocks_allow",
        )
        assert "never changes a block" in error["message"]
    delete = {"match": {"methods": ["DELETE"], "path": "/x"}}
    assert filed(ask(aws.client, action=_allow_action(aws, delete)))


def test_the_proxy_names_a_guarded_aws_action_but_no_rule_by_action(aws):
    detail = {
        "connectionId": str(aws.connection.id),
        "connectionName": "AWS",
        "class": "credential_minting",
        "operation": "sts:AssumeRole",
        "method": "POST",
        "path": "/",
    }

    response = _ship(
        aws,
        _event(
            "guarded-action",
            grantId=str(aws.grant.id),
            provider="aws",
            reason="agent_access_policy_blocked",
            detail={**detail, "rule": "secret_guard"},
        ),
    )

    assert response.status_code == 202, response.content
    stored = AgentEvent.objects.get(event_id="guarded-action")
    assert stored.detail["operation"] == "sts:AssumeRole"
    assert stored.detail["rule"] == "secret_guard"
    # A rule by action, from a CLI that still reports one, is stored without it.
    by_action = _ship(
        aws,
        _event(
            "rule-by-action",
            detail={"rule": {"operation": "ec2:TerminateInstances", "effect": "ask"}},
        ),
    )
    assert by_action.status_code == 202, by_action.content
    assert AgentEvent.objects.get(event_id="rule-by-action").detail == {
        "rule": {"effect": "ask"}
    }


# A change of hosts ends the temporary allows


ADMIN_HOST = {"match": "exact", "value": "admin.example.com", "port": 443}
GITLAB_MATERIAL = {"gitlab_host": "https://gitlab.com", "gitlab_token": "live-gitlab-token"}


def _approve_allow(space, client=None):
    """Have a member approve an Agent's allow for one delete on the Connection."""

    _set_policy(space, ASK_DELETES)
    approve(space, filed(ask(client or space.client, action=_allow_action(space))))


def _ended_allows(space, resource_type=AuditEvent.AGENT_CONNECTION, resource_id=None):
    audit = AuditEvent.objects.filter(
        resource_type=resource_type,
        resource_id=resource_id or str(space.connection.id),
        event_type=AuditEvent.UPDATE,
    ).latest("timestamp")
    return audit.resource_metadata.get("temporary_allows_ended")


def test_a_member_changing_the_hosts_ends_the_temporary_allows_of_every_workflow(space):
    other = create_agent_workflow(
        agent=space.agent, name="Second workflow", created_by=space.member
    )
    other_grant = grant(space, space.connection, other)
    other_client, _ = agent_client(space, other)
    fetch_config(other_client, other, features=POLICY_FEATURES)
    _approve_allow(space)
    _approve_allow(space, other_client)
    workflows = (space.workflow, other)
    before = [generation(workflow) for workflow in workflows]
    moved = {**bearer_definition(), "hosts": [API_HOST, ADMIN_HOST]}

    with TestCase.captureOnCommitCallbacks(execute=True):
        UpdateCustomAgentConnectionMutation.mutate(
            None,
            space.info,
            connection_id=space.connection.id,
            definition=moved,
            sealed_value=seal(moved, space.connection.encryption_public_key),
        )

    for granted in (space.grant, other_grant):
        granted.refresh_from_db()
        assert granted.temporary_allows == []
    assert [generation(workflow) for workflow in workflows] == [
        before[0] + 1,
        before[1] + 1,
    ]
    assert _only(runtime_post(space.client))["policy"]["temporaryAllows"] == []
    assert _ended_allows(space) == 2


def test_an_approved_update_that_changes_the_hosts_ends_the_temporary_allows(space):
    _approve_allow(space)
    moved = {**bearer_definition(), "hosts": [API_HOST, ADMIN_HOST]}
    agent_request = filed(
        ask(
            space.client,
            action={
                "type": "agent_connection.update",
                "version": 1,
                "connectionId": str(space.connection.id),
                "definition": moved,
            },
        )
    )
    before = generation(space.workflow)

    approve(
        space,
        agent_request,
        inputs={"sealedValue": seal(moved, space.connection.encryption_public_key)},
    )

    space.grant.refresh_from_db()
    assert space.grant.temporary_allows == []
    assert generation(space.workflow) == before + 1
    assert _ended_allows(space, AuditEvent.AGENT_REQUEST, str(agent_request.id)) == 1


@pytest.mark.parametrize("change", ["name", "path", "secret"])
def test_a_change_that_keeps_the_hosts_keeps_the_temporary_allows(space, change):
    _approve_allow(space)
    space.grant.refresh_from_db()
    allows = space.grant.temporary_allows
    narrowed = bearer_definition(path="/v1/*")
    key = space.connection.encryption_public_key
    arguments = {
        "name": {"name": "Renamed API"},
        "path": {"definition": narrowed, "sealed_value": seal(narrowed, key)},
        "secret": {
            "sealed_value": seal(bearer_definition(), key, fields={"token": "second-token"})
        },
    }[change]

    with TestCase.captureOnCommitCallbacks(execute=True):
        UpdateCustomAgentConnectionMutation.mutate(
            None, space.info, connection_id=space.connection.id, **arguments
        )

    space.grant.refresh_from_db()
    assert space.grant.temporary_allows == allows
    assert _ended_allows(space) is None


def test_a_new_host_override_on_a_packaged_connection_ends_the_temporary_allows(aws):
    _approve_allow(aws)
    before = generation(aws.workflow)

    UpdateAgentConnectionMutation.mutate(
        None,
        aws.info,
        connection_id=aws.connection.id,
        config={"hosts": [{"match": "exact", "value": "aws.internal.example", "port": 443}]},
    )

    aws.grant.refresh_from_db()
    assert aws.grant.temporary_allows == []
    assert generation(aws.workflow) == before + 1
    assert _ended_allows(aws) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"name": "Renamed AWS"},
        # The service's own hosts, limited to a path.
        {"config": {"hosts": [{"match": "suffix", "value": ".amazonaws.com", "path": "/*"}]}},
    ],
    ids=["name", "path"],
)
def test_a_packaged_change_that_keeps_the_hosts_keeps_the_temporary_allows(aws, change):
    _approve_allow(aws)
    aws.grant.refresh_from_db()
    allows = aws.grant.temporary_allows

    UpdateAgentConnectionMutation.mutate(
        None, aws.info, connection_id=aws.connection.id, **change
    )

    aws.grant.refresh_from_db()
    assert aws.grant.temporary_allows == allows
    assert _ended_allows(aws) is None


def test_replacing_stored_hosts_that_cannot_be_read_ends_the_temporary_allows(aws):
    _approve_allow(aws)
    AgentConnection.objects.filter(id=aws.connection.id).update(
        config={"hosts": [{"match": "exact"}]}
    )

    UpdateAgentConnectionMutation.mutate(
        None,
        aws.info,
        connection_id=aws.connection.id,
        config={"hosts": [{"match": "exact", "value": "aws.internal.example", "port": 443}]},
    )

    aws.grant.refresh_from_db()
    assert aws.grant.temporary_allows == []
    assert _ended_allows(aws) == 1


def test_allowing_a_blocked_host_ends_the_temporary_allows(aws):
    _approve_allow(aws)
    event = AgentEvent.objects.create(
        event_id="blocked-host",
        organisation=aws.organisation,
        agent=aws.agent,
        workflow=aws.workflow,
        proxy_created_at=aws.connection.created_at,
        event_type="request",
        protocol="http",
        host="blocked.internal.example",
        port=443,
        provider="proxy",
        status_code=403,
        proxy_decision=AgentEvent.BLOCK,
        outcome="denied",
        reason="lockdown_unbound_host",
    )
    aws.connection.refresh_from_db()
    before = generation(aws.workflow)

    AllowAgentConnectionHostMutation.mutate(
        None,
        aws.info,
        event_ingest_seq=event.ingest_seq,
        connection_id=aws.connection.id,
        expected_version=aws.connection.host_rules_version,
    )

    aws.grant.refresh_from_db()
    assert aws.grant.temporary_allows == []
    assert generation(aws.workflow) == before + 1
    assert _ended_allows(aws) == 1


@pytest.fixture
def gitlab(db):
    """A Workflow with a GitLab Connection, whose hosts come from its
    credential, and a member who may edit that credential."""

    space = workspace("gitlab-allows")
    role = space.member.role
    role.permissions["permissions"]["IntegrationCredentials"] = ACTIONS
    role.save(update_fields=["permissions"])
    space.connection = live_packaged_connection(
        space, "gitlab", GITLAB_MATERIAL, name="GitLab"
    )
    space.grant = grant(space, space.connection)
    space.client, _ = agent_client(space)
    fetch_config(space.client, space.workflow, features=POLICY_FEATURES)
    return space


def _edit_gitlab_credential(space, gitlab_host):
    credential = space.connection.authentication
    credential.refresh_from_db()
    material = {"gitlab_host": gitlab_host, "gitlab_token": "live-rotated-token"}
    # The generation moves on commit, which the test transaction never reaches.
    with TestCase.captureOnCommitCallbacks(execute=True):
        UpdateProviderCredentials.mutate(
            None,
            space.info,
            credential_id=credential.id,
            expected_revision=credential.revision,
            name=credential.name,
            credentials={
                field: encrypt_asymmetric(value, SERVER_KEYPAIR[0].hex())
                for field, value in material.items()
            },
        )


def test_a_credential_edit_that_moves_the_hosts_ends_the_temporary_allows(gitlab):
    _approve_allow(gitlab)
    gitlab.grant.refresh_from_db()
    allows = gitlab.grant.temporary_allows

    # A new token on the same endpoint keeps them.
    _edit_gitlab_credential(gitlab, "https://gitlab.com")
    gitlab.grant.refresh_from_db()
    assert gitlab.grant.temporary_allows == allows
    before = generation(gitlab.workflow)

    _edit_gitlab_credential(gitlab, "https://gitlab.example.com")

    gitlab.grant.refresh_from_db()
    assert gitlab.grant.temporary_allows == []
    assert generation(gitlab.workflow) == before + 1
    assert _ended_allows(gitlab) == 1


def test_a_fulfilled_credential_update_that_moves_the_hosts_ends_the_temporary_allows(
    gitlab,
):
    _approve_allow(gitlab)
    agent_request = AgentRequest.objects.create(
        organisation=gitlab.organisation,
        workflow=gitlab.workflow,
        connection=gitlab.connection,
        grant=gitlab.grant,
        kind=AgentRequest.CREDENTIAL_UPDATE,
        service_type="gitlab",
        credential_provider="gitlab",
        credential_name="Self-hosted GitLab",
        markdown="Use the self-hosted GitLab.",
        progress={
            "stage": "awaiting_credentials",
            "baseline_authentication_id": str(gitlab.connection.authentication_id),
            "baseline_grant_id": str(gitlab.grant.id),
        },
    )
    replacement = provider_credential(
        gitlab,
        "gitlab",
        {"gitlab_host": "https://gitlab.example.com", "gitlab_token": "live-own-token"},
        "Self-hosted GitLab",
    )
    replacement.refresh_from_db()
    before = generation(gitlab.workflow)

    FulfillAgentRequestMutation.mutate(
        None,
        gitlab.info,
        request_id=agent_request.id,
        expected_revision=str(agent_request.revision),
        credential_id=replacement.id,
        expected_credential_revision=str(replacement.revision),
    )

    gitlab.grant.refresh_from_db()
    assert gitlab.grant.temporary_allows == []
    assert generation(gitlab.workflow) == before + 1
    assert _ended_allows(gitlab, AuditEvent.AGENT_REQUEST, str(agent_request.id)) == 1
