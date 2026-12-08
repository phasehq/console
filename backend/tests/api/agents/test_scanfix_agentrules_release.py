"""What a proxy is sent reflects its access as it is when the reply goes out.

A grant end, policy change or loss of access that commits while a config is
being built is never answered as current: a proxy starting and a proxy
refreshing make the same call, and it checks before it replies. Each change is
made by hand at the point it would land.
"""

from uuid import uuid4

import pytest
from django.db import transaction
from django.utils import timezone

from api.models import (
    Agent,
    AgentConnection,
    AgentToken,
    AgentWorkflow,
    AgentWorkflowGrant,
    AgentWorkflowMembership,
)
from api.utils.agent_access import end_connection_access
from api.utils.agent_runtime import move_config_generation
from api.views.agents import views as agent_views

from .custom_connections import (
    AWS_MATERIAL,
    POLICY_FEATURES,
    agent_client,
    generation,
    grant,
    live_packaged_connection,
    member_client,
    refused,
    use_test_server_keypair,
    workspace,
)


BLOCK_ALL = {"version": 1, "default": "block", "rules": []}


@pytest.fixture(autouse=True)
def server_keypair(monkeypatch):
    use_test_server_keypair(monkeypatch)


@pytest.fixture
def space(db):
    space = workspace("agentrules-release")
    role = space.member.role
    role.permissions["permissions"]["IntegrationCredentials"] = ["read"]
    role.save()
    space.connection = live_packaged_connection(space, "aws", AWS_MATERIAL)
    space.grant = grant(space, space.connection)
    space.client = member_client(space)
    return space


def _fetch(space, client=None):
    """What a proxy sends when it starts and each time it refreshes."""

    return (client or space.client).post(
        "/v1/agents/runtime/config/",
        {
            "schemaVersion": 1,
            "workflowId": str(space.workflow.id),
            "run": f"agentrules-{uuid4().hex}",
            "client": {
                "name": "phase-cli",
                "version": "2.0.0",
                "supportedSchemaVersions": [1],
                "protocols": ["http", "postgres"],
                "injectionActions": ["aws_sigv4", "set_header"],
                "features": POLICY_FEATURES,
            },
        },
        format="json",
    )


def _after_the_first_build(monkeypatch, change):
    """Make ``change`` once, after the first build of a config."""

    build = agent_views.resolve_workflow_config
    builds = []

    def build_then_change(caller, prepared):
        config = build(caller, prepared)
        builds.append(caller.workflow.pk)
        if len(builds) == 1:
            change()
        return config

    monkeypatch.setattr(agent_views, "resolve_workflow_config", build_then_change)
    return builds


def _blocking(space):
    """A policy change that blocks every call on the space's Connection, made
    the way a member's change lands: the policy, then the generation of each
    Workflow granted the Connection."""

    def block():
        AgentConnection.objects.filter(id=space.connection.id).update(policy=BLOCK_ALL)
        move_config_generation([space.workflow.id])

    return block


def _ending_the_grant(space):
    def end():
        with transaction.atomic():
            end_connection_access(AgentWorkflowGrant.objects.filter(id=space.grant.id))

    return end


def _no_secret_in(response):
    assert AWS_MATERIAL["secret_access_key"] not in response.content.decode()


# A change that lands while a config is being built


def test_a_grant_ended_while_a_config_is_built_is_left_out_of_the_reply(
    space, monkeypatch
):
    builds = _after_the_first_build(monkeypatch, _ending_the_grant(space))

    response = _fetch(space)

    assert response.status_code == 200, response.content
    payload = response.json()
    assert payload["connections"] == []
    _no_secret_in(response)
    assert len(builds) == 2
    assert payload["configGeneration"] == generation(space.workflow)


def test_a_grant_that_ended_without_moving_the_generation_is_still_left_out(
    space, monkeypatch
):
    """Each grant a config releases is checked for itself, whatever the
    generation says."""

    builds = _after_the_first_build(
        monkeypatch,
        lambda: AgentWorkflowGrant.objects.filter(id=space.grant.id).update(
            deleted_at=timezone.now()
        ),
    )

    response = _fetch(space)

    assert response.status_code == 200, response.content
    assert response.json()["connections"] == []
    _no_secret_in(response)
    assert len(builds) == 2
    assert generation(space.workflow) == 1


def test_a_policy_change_while_a_config_is_built_is_in_the_reply(space, monkeypatch):
    builds = _after_the_first_build(monkeypatch, _blocking(space))

    response = _fetch(space)

    assert response.status_code == 200, response.content
    payload = response.json()
    [connection] = payload["connections"]
    assert connection["policy"]["default"] == "block"
    assert len(builds) == 2
    assert payload["configGeneration"] == generation(space.workflow) == 2


def test_an_undisturbed_config_is_built_once_at_the_workflows_generation(
    space, monkeypatch
):
    builds = _after_the_first_build(monkeypatch, lambda: None)

    response = _fetch(space)

    assert response.status_code == 200, response.content
    payload = response.json()
    assert len(builds) == 1
    assert payload["configGeneration"] == generation(space.workflow) == 1
    [connection] = payload["connections"]
    assert connection["secretMaterial"]["secretAccessKey"] == (
        AWS_MATERIAL["secret_access_key"]
    )


def test_reading_config_never_moves_the_generation(space):
    replies = [_fetch(space).json() for _ in range(3)]

    assert [reply["configGeneration"] for reply in replies] == [1, 1, 1]
    assert generation(space.workflow) == 1


def test_a_config_that_keeps_changing_while_it_is_built_is_not_sent(
    space, monkeypatch
):
    build = agent_views.resolve_workflow_config
    builds = []

    def build_then_change(caller, prepared):
        config = build(caller, prepared)
        builds.append(caller.workflow.pk)
        move_config_generation([caller.workflow.pk])
        return config

    monkeypatch.setattr(agent_views, "resolve_workflow_config", build_then_change)

    response = _fetch(space)

    error = refused(response, "agent_config_changed", status=409)
    assert error["retryable"] is True
    _no_secret_in(response)
    assert len(builds) == 3
    # Only the changes moved the generation; the refused read did not.
    assert generation(space.workflow) == 4


# Access that ends while a config is being built


def _disabling_the_agent(space):
    return lambda: Agent.objects.filter(pk=space.agent.pk).update(
        status=Agent.DISABLED
    )


def _deleting_the_agent(space):
    return lambda: Agent.objects.get(pk=space.agent.pk).delete()


def _deleting_the_workflow(space):
    return lambda: AgentWorkflow.objects.get(pk=space.workflow.pk).delete()


@pytest.mark.parametrize(
    "ending", [_disabling_the_agent, _deleting_the_agent, _deleting_the_workflow]
)
@pytest.mark.parametrize("as_agent", [False, True], ids=["member", "agent-token"])
def test_an_agent_or_workflow_that_ends_while_a_config_is_built_is_sent_nothing(
    space, monkeypatch, ending, as_agent
):
    client = agent_client(space)[0] if as_agent else space.client
    builds = _after_the_first_build(monkeypatch, ending(space))

    response = _fetch(space, client)

    refused(response, "agent_access_revoked", status=401)
    _no_secret_in(response)
    assert len(builds) == 1


def test_a_token_revoked_while_a_config_is_built_is_sent_nothing(space, monkeypatch):
    client, _ = agent_client(space)

    def revoke():
        # As revoking a token does: the Workflow's generation, then the token.
        move_config_generation([space.workflow.id])
        AgentToken.objects.get(pk=client.agent_token.pk).delete()

    builds = _after_the_first_build(monkeypatch, revoke)

    response = _fetch(space, client)

    refused(response, "agent_access_revoked", status=401)
    _no_secret_in(response)
    assert len(builds) == 1


@pytest.mark.parametrize("as_agent", [False, True], ids=["member", "agent-token"])
def test_a_member_removed_from_the_workflow_while_a_config_is_built_is_sent_nothing(
    space, monkeypatch, as_agent
):
    """The member, or the member who made the Agent token. Removing them
    retires their tokens too, so a token's call ends for good."""

    client = agent_client(space)[0] if as_agent else space.client

    def remove():
        AgentWorkflowMembership.objects.get(
            workflow=space.workflow, agent_membership__member=space.member
        ).delete()

    builds = _after_the_first_build(monkeypatch, remove)

    response = _fetch(space, client)

    if as_agent:
        refused(response, "agent_access_revoked", status=401)
    else:
        refused(response, "agent_workflow_forbidden", status=403)
    _no_secret_in(response)
    assert len(builds) == 1
    assert generation(space.workflow) == 2
