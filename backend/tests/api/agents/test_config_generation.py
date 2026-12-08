"""Every change to what a Workflow's config holds, or to who may fetch it,
moves that Workflow's config generation on, and no other Workflow's. Reading
never does. A config being built while the generation moves is not sent; see
test_scanfix_agentrules_release."""

import pytest

from api.models import AgentMembership, AgentWorkflow, AgentWorkflowMembership
from api.utils.agents import create_agent_workflow, mint_agent_token
from backend.graphene.agents.mutations import (
    DeleteAgentConnectionMutation,
    DeleteAgentMutation,
    DeleteAgentWorkflowMutation,
    GrantAgentWorkflowMutation,
    RemoveAgentMemberMutation,
    RevokeAgentTokenMutation,
    RevokeAgentWorkflowGrantMutation,
    SetAgentConnectionPolicyMutation,
    SetAgentWorkflowContextMutation,
    UpdateAgentMutation,
    UpdateAgentWorkflowMutation,
)

from .custom_connections import (
    POLICY_FEATURES,
    agent_client,
    bearer_definition,
    custom_connection,
    fetch_config,
    generation,
    grant,
    member_client,
    runtime_post,
    use_test_server_keypair,
    workspace,
)


@pytest.fixture(autouse=True)
def server_keypair(monkeypatch):
    use_test_server_keypair(monkeypatch)


@pytest.fixture
def space(db):
    """A Workflow granted a Connection, and a second Workflow of the same
    Agent that has nothing to do with it."""

    space = workspace("generation")
    space.connection = custom_connection(space, bearer_definition())
    space.grant = grant(space, space.connection)
    space.other = create_agent_workflow(
        agent=space.agent, name="Unrelated", created_by=space.member
    )
    return space


def _token(space):
    token, _, _ = mint_agent_token(
        agent=space.agent, workflow=space.workflow, name="laptop", created_by=space.member
    )
    return token


# Each change as a member makes it, and whether it reaches the other Workflow
# of the same Agent as well.
_CHANGES = {
    "a Connection is granted": (
        lambda space: GrantAgentWorkflowMutation.mutate(
            None,
            space.info,
            workflow_id=space.workflow.id,
            connection_id=custom_connection(space, name="Second API").id,
        ),
        False,
    ),
    "a grant is revoked": (
        lambda space: RevokeAgentWorkflowGrantMutation.mutate(
            None, space.info, grant_id=space.grant.id
        ),
        False,
    ),
    "a Connection's rules change": (
        lambda space: SetAgentConnectionPolicyMutation.mutate(
            None,
            space.info,
            connection_id=space.connection.id,
            policy={"version": 1, "default": "block", "rules": []},
        ),
        False,
    ),
    "a Connection is deleted": (
        lambda space: DeleteAgentConnectionMutation.mutate(
            None, space.info, connection_id=space.connection.id
        ),
        False,
    ),
    "a token is revoked": (
        lambda space: RevokeAgentTokenMutation.mutate(
            None, space.info, token_id=_token(space).id
        ),
        False,
    ),
    "a member leaves the Workflow": (
        lambda space: AgentWorkflowMembership.objects.get(
            workflow=space.workflow, agent_membership__member=space.member
        ).delete(),
        False,
    ),
    "the Workflow is deleted": (
        lambda space: DeleteAgentWorkflowMutation.mutate(
            None, space.info, workflow_id=space.workflow.id
        ),
        False,
    ),
    "a member leaves the Agent": (
        lambda space: RemoveAgentMemberMutation.mutate(
            None,
            space.info,
            membership_id=AgentMembership.objects.get(
                agent=space.agent, member=space.member
            ).id,
        ),
        True,
    ),
    "the Agent is disabled": (
        lambda space: UpdateAgentMutation.mutate(
            None, space.info, agent_id=space.agent.id, status="disabled"
        ),
        True,
    ),
    "the Agent's known credential formats are turned on": (
        lambda space: UpdateAgentMutation.mutate(
            None, space.info, agent_id=space.agent.id, detect_credential_formats=True
        ),
        True,
    ),
    "the Agent is deleted": (
        lambda space: DeleteAgentMutation.mutate(
            None, space.info, agent_id=space.agent.id
        ),
        True,
    ),
}


@pytest.mark.parametrize("change", sorted(_CHANGES))
def test_a_change_moves_the_generation_of_the_workflows_it_reaches(space, change):
    make, reaches_the_other = _CHANGES[change]
    stranger = workspace("generation-stranger")

    make(space)

    assert generation(space.workflow) > 1
    assert (generation(space.other) > 1) is reaches_the_other
    assert generation(stranger.workflow) == 1


# What leaves a proxy's config, and who may fetch it, as it was.
_NOT_CHANGES = {
    "the Agent is renamed": lambda space: UpdateAgentMutation.mutate(
        None, space.info, agent_id=space.agent.id, name="Renamed"
    ),
    "the Workflow is renamed": lambda space: UpdateAgentWorkflowMutation.mutate(
        None, space.info, workflow_id=space.workflow.id, name="Renamed"
    ),
    "the Workflow's notes are edited": lambda space: (
        SetAgentWorkflowContextMutation.mutate(
            None, space.info, workflow_id=space.workflow.id, markdown="Deploy on Tuesdays."
        )
    ),
    "a token is minted": _token,
}


@pytest.mark.parametrize("change", sorted(_NOT_CHANGES))
def test_what_changes_no_config_leaves_the_generation_alone(space, change):
    _NOT_CHANGES[change](space)

    assert generation(space.workflow) == 1
    # Saved by field, so a generation moved meanwhile is never written back.
    assert AgentWorkflow.objects.get(pk=space.workflow.pk).config_generation == 1


@pytest.mark.parametrize("as_agent", [False, True], ids=["member", "agent-token"])
def test_no_runtime_call_moves_the_generation(space, as_agent):
    client = agent_client(space)[0] if as_agent else member_client(space)

    started = fetch_config(client, space.workflow)
    for endpoint in ("config", "context", "capabilities", "config"):
        runtime_post(client, endpoint)
    listed = client.get("/v1/agents/requests/", {"workflowId": str(space.workflow.id)})

    assert listed.status_code == 200, listed.content
    assert started["configGeneration"] == 1
    assert generation(space.workflow) == 1


def test_a_proxy_sees_a_change_as_a_generation_it_has_not_applied(space):
    client = member_client(space)
    started = fetch_config(client, space.workflow, features=POLICY_FEATURES)
    assert runtime_post(client)["configGeneration"] == started["configGeneration"]

    SetAgentConnectionPolicyMutation.mutate(
        None,
        space.info,
        connection_id=space.connection.id,
        policy={"version": 1, "default": "block", "rules": []},
    )
    changed = runtime_post(client)

    assert changed["configGeneration"] == started["configGeneration"] + 1
    assert changed["connections"][0]["policy"]["default"] == "block"
    assert runtime_post(client)["configGeneration"] == changed["configGeneration"]
