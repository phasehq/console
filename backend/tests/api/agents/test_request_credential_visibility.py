"""A request names the Integration Credential it was fulfilled with only to a
member who may read Integration Credentials, as its Connection and grant are
kept from one who may not read Agent Connections."""

import pytest

from api.models import (
    AgentMembership,
    AgentRequest,
    AgentWorkflowMembership,
    ProviderCredentials,
)

from .custom_connections import add_member, graphql, workspace


REQUESTS = """
query($organisationId: ID!) {
  agentRequests(organisationId: $organisationId) {
    id
    credential { id name provider { id } }
  }
}
"""
SAVED = """
query($orgId: ID!) { savedCredentials(orgId: $orgId) { id name } }
"""


@pytest.fixture
def space(db):
    space = workspace("request-credential")
    space.credential = ProviderCredentials.objects.create(
        organisation=space.organisation,
        provider="aws",
        name="Production root account",
        credentials={},
    )
    AgentRequest.objects.create(
        organisation=space.organisation,
        workflow=space.workflow,
        kind=AgentRequest.CREDENTIAL_UPDATE,
        credential=space.credential,
        title="t",
    )
    return space


def _reviewer(space, name, permissions):
    reviewer = add_member(
        space.organisation,
        name,
        permissions={
            "Agents": ["read"],
            "AgentRequests": ["read", "update"],
            **permissions,
        },
        agent_permissions={"AgentWorkflows": ["read", "update"]},
    )
    membership = AgentMembership.objects.create(agent=space.agent, member=reviewer)
    AgentWorkflowMembership.objects.create(
        workflow=space.workflow, agent_membership=membership
    )
    return reviewer


def _requests(space, member):
    result = graphql(
        space, REQUESTS, member=member, organisationId=str(space.organisation.id)
    )
    assert result.errors is None, result.errors
    return result.data["agentRequests"]


def test_a_member_who_cannot_read_integration_credentials_is_not_told_the_credential(
    space,
):
    reviewer = _reviewer(space, "no-credentials", {})

    saved = graphql(
        space, SAVED, member=reviewer, orgId=str(space.organisation.id)
    )
    assert not (saved.data or {}).get("savedCredentials")
    [request] = _requests(space, reviewer)

    assert request["credential"] is None


def test_a_member_who_can_read_integration_credentials_is(space):
    reviewer = _reviewer(
        space, "reads-credentials", {"IntegrationCredentials": ["read"]}
    )

    [request] = _requests(space, reviewer)

    assert request["credential"] == {
        "id": str(space.credential.id),
        "name": "Production root account",
        "provider": {"id": "aws"},
    }
