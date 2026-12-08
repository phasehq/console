"""An expiry a member types is stored only if it can be read back.

A time whose UTC offset carries it past the last year a timestamp can hold was accepted as "in the
future", saved as year 10000, and then failed every read of its row: the Agent's token list, the
Workflow list, revoking the token, and any change to its creator's role.
"""

import pytest

from api.models import AgentToken, AgentWorkflowGrant

from .custom_connections import (
    custom_connection,
    graphql,
    use_test_server_keypair,
    workspace,
)


MINT = """
mutation($agentId: ID!, $workflowId: ID!, $expiresAt: String) {
  mintAgentToken(agentId: $agentId, workflowId: $workflowId, name: "x", expiresAt: $expiresAt) {
    minted { token { id expiresAt } }
  }
}
"""
GRANT = """
mutation($workflowId: ID!, $connectionId: ID!, $expiresAt: String) {
  grantAgentWorkflow(workflowId: $workflowId, connectionId: $connectionId, expiresAt: $expiresAt) {
    grant { id expiresAt }
  }
}
"""
AGENTS = """
query($organisationId: ID!) {
  agents(organisationId: $organisationId) { id tokens { id expiresAt } }
}
"""
WORKFLOWS = """
query($organisationId: ID!) {
  agentWorkflows(organisationId: $organisationId) { id grants { id expiresAt } }
}
"""

# Each is "in the future" as written and past year 9999 in UTC, or before year 1.
OUT_OF_RANGE = [
    "9999-12-31T23:59:59-12:00",
    "9999-12-31T23:59:59.999999-00:01",
]
MESSAGE = "expiresAt must be an ISO-8601 timestamp"


@pytest.fixture
def space(db, monkeypatch):
    use_test_server_keypair(monkeypatch)
    return workspace("expiry-bounds")


@pytest.mark.parametrize("expires_at", OUT_OF_RANGE)
def test_a_token_expiry_no_timestamp_can_hold_is_refused(space, expires_at):
    refused = graphql(
        space,
        MINT,
        agentId=str(space.agent.id),
        workflowId=str(space.workflow.id),
        expiresAt=expires_at,
    )

    assert [error.message for error in refused.errors] == [MESSAGE]
    assert not AgentToken.objects.filter(workflow=space.workflow).exists()


@pytest.mark.parametrize("expires_at", OUT_OF_RANGE)
def test_a_grant_expiry_no_timestamp_can_hold_is_refused(space, expires_at):
    connection = custom_connection(space)

    refused = graphql(
        space,
        GRANT,
        workflowId=str(space.workflow.id),
        connectionId=str(connection.id),
        expiresAt=expires_at,
    )

    assert [error.message for error in refused.errors] == [MESSAGE]
    assert not AgentWorkflowGrant.objects.filter(workflow=space.workflow).exists()


def test_the_last_moment_a_timestamp_can_hold_is_stored_and_read_back(space):
    connection = custom_connection(space)
    # The same instant, written with an offset: it is stored in UTC.
    last = "9999-12-31T11:59:59-12:00"

    minted = graphql(
        space,
        MINT,
        agentId=str(space.agent.id),
        workflowId=str(space.workflow.id),
        expiresAt=last,
    )
    granted = graphql(
        space,
        GRANT,
        workflowId=str(space.workflow.id),
        connectionId=str(connection.id),
        expiresAt=last,
    )

    assert minted.errors is None and granted.errors is None
    organisation = str(space.organisation.id)
    agents = graphql(space, AGENTS, organisationId=organisation)
    workflows = graphql(space, WORKFLOWS, organisationId=organisation)
    assert agents.errors is None and workflows.errors is None
    [token] = agents.data["agents"][0]["tokens"]
    assert token["expiresAt"].startswith("9999-12-31T23:59:59")
    [grant] = [
        grant for workflow in workflows.data["agentWorkflows"] for grant in workflow["grants"]
    ]
    assert grant["expiresAt"].startswith("9999-12-31T23:59:59")
