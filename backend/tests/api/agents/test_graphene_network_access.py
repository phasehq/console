"""Agent operations hold a member to their network access policies, whatever
the operation is addressed by."""

from types import SimpleNamespace

import pytest
from django.test import RequestFactory
from graphql import GraphQLError

from api.models import (
    Agent,
    AgentWorkflow,
    CustomUser,
    NetworkAccessPolicy,
    Organisation,
    OrganisationMember,
    Role,
)
from backend.graphene.agents.mutations import (
    CreateAgentMutation,
    CreateAgentWorkflowMutation,
    MintAgentTokenMutation,
    UpdateAgentMutation,
)
from backend.graphene.agents.queries import resolve_agents
from backend.graphene.middleware import IPRestrictedError


ALLOWED = "203.0.113.7"
OUTSIDE = "198.51.100.7"


def _info(member, address):
    request = RequestFactory().post("/graphql/", REMOTE_ADDR=address)
    request.user = member.user
    return SimpleNamespace(context=request)


@pytest.fixture
def setup(db):
    organisation = Organisation.objects.create(
        name="Network policy organisation",
        identity_key="00" * 32,
        plan=Organisation.ENTERPRISE_PLAN,
    )
    owner_role = Role.objects.create(
        name="Owner", organisation=organisation, is_default=True, managed_key="owner"
    )
    user = CustomUser.objects.create_user(
        username="network-owner", email="network-owner@example.com"
    )
    owner = OrganisationMember.objects.create(
        organisation=organisation, user=user, role=owner_role
    )
    # Made through the mutation, before any policy exists, so the Agent has
    # its keyring and its first Workflow.
    agent = CreateAgentMutation.mutate(
        None,
        _info(owner, ALLOWED),
        organisation_id=organisation.id,
        name="Network Agent",
        harness_type=Agent.CODEX,
    ).agent
    workflow = AgentWorkflow.objects.get(agent=agent)
    return SimpleNamespace(
        organisation=organisation, owner=owner, agent=agent, workflow=workflow
    )


def _global_policy(organisation):
    return NetworkAccessPolicy.objects.create(
        name="Office",
        organisation=organisation,
        allowed_ips="203.0.113.0/24",
        is_global=True,
    )


def _refused(error):
    return (
        isinstance(error.value, IPRestrictedError)
        and error.value.extensions["code"] == "IP_RESTRICTED"
    )


@pytest.mark.django_db
def test_mutations_addressed_by_an_agent_or_workflow_are_held_to_the_policy(setup):
    _global_policy(setup.organisation)

    with pytest.raises(GraphQLError) as minted:
        MintAgentTokenMutation.mutate(
            None,
            _info(setup.owner, OUTSIDE),
            agent_id=setup.agent.id,
            workflow_id=setup.workflow.id,
            name="Outside",
        )
    assert _refused(minted)

    with pytest.raises(GraphQLError) as renamed:
        UpdateAgentMutation.mutate(
            None, _info(setup.owner, OUTSIDE), agent_id=setup.agent.id, name="Renamed"
        )
    assert _refused(renamed)

    with pytest.raises(GraphQLError) as created:
        CreateAgentWorkflowMutation.mutate(
            None,
            _info(setup.owner, OUTSIDE),
            agent_id=setup.agent.id,
            name="Second",
        )
    assert _refused(created)

    setup.agent.refresh_from_db()
    assert setup.agent.name == "Network Agent"
    assert setup.workflow.tokens.count() == 0
    assert AgentWorkflow.objects.filter(agent=setup.agent).count() == 1


@pytest.mark.django_db
def test_a_member_inside_the_policy_is_let_through(setup):
    _global_policy(setup.organisation)

    result = UpdateAgentMutation.mutate(
        None, _info(setup.owner, ALLOWED), agent_id=setup.agent.id, name="Renamed"
    )

    assert result.agent.name == "Renamed"


@pytest.mark.django_db
def test_a_members_own_policy_and_the_organisation_wide_ones_are_one_set(setup):
    _global_policy(setup.organisation)
    own = NetworkAccessPolicy.objects.create(
        name="Home",
        organisation=setup.organisation,
        allowed_ips=OUTSIDE,
        is_global=False,
    )
    setup.owner.network_policies.add(own)

    result = UpdateAgentMutation.mutate(
        None, _info(setup.owner, OUTSIDE), agent_id=setup.agent.id, name="From home"
    )

    assert result.agent.name == "From home"


@pytest.mark.django_db
def test_organisation_wide_policies_apply_on_enterprise_only(setup):
    _global_policy(setup.organisation)
    setup.organisation.plan = Organisation.PRO_PLAN
    setup.organisation.save(update_fields=["plan"])

    result = UpdateAgentMutation.mutate(
        None, _info(setup.owner, OUTSIDE), agent_id=setup.agent.id, name="On Pro"
    )

    assert result.agent.name == "On Pro"


@pytest.mark.django_db
def test_no_policy_refuses_nobody(setup):
    agents = resolve_agents(
        None, _info(setup.owner, OUTSIDE), organisation_id=setup.organisation.id
    )

    assert [str(agent.id) for agent in agents] == [str(setup.agent.id)]
