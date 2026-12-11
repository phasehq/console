from types import SimpleNamespace

import pytest
from django.test import RequestFactory
from graphql import GraphQLError

from api.models import (
    Agent,
    AgentMembership,
    AgentWorkflow,
    AgentWorkflowMembership,
    CustomUser,
    Organisation,
    OrganisationMember,
    Role,
)
from api.utils.rest import get_agent_token
from backend.schema import schema
from backend.graphene.agents.mutations import (
    AssignAgentMemberMutation,
    CreateAgentMutation,
    CreateAgentWorkflowMutation,
    MintAgentTokenMutation,
    RemoveAgentMemberMutation,
    UpdateAgentMemberWorkflowsMutation,
)
from backend.graphene.agents.queries import (
    resolve_agent_workflows,
    resolve_agents,
)


def _info(member):
    request = RequestFactory().post("/graphql/")
    request.user = member.user
    return SimpleNamespace(context=request)


def _bearer(minted):
    token_value = minted.full_token.split(":")[2]
    return f"Bearer Agent {token_value}"


def _member(organisation, role, suffix):
    user = CustomUser.objects.create_user(
        username=f"agent-graphql-{suffix}",
        email=f"agent-graphql-{suffix}@example.com",
    )
    return OrganisationMember.objects.create(
        organisation=organisation,
        user=user,
        role=role,
    )


@pytest.fixture
def management(db):
    organisation = Organisation.objects.create(
        name="Agent GraphQL organisation",
        identity_key="00" * 32,
    )
    owner_role = Role.objects.create(
        name="Owner",
        organisation=organisation,
        is_default=True,
        managed_key="owner",
    )
    developer_role = Role.objects.create(
        name="Agent developer",
        organisation=organisation,
        permissions={
            "permissions": {
                "Agents": ["create", "read", "update"],
            },
            "agent_permissions": {
                "AgentWorkflows": ["create", "read", "update", "delete"],
                "AgentTokens": ["create", "read", "delete"],
                "AgentSessions": ["create", "read", "delete"],
            }
        },
    )
    return {
        "organisation": organisation,
        "owner": _member(organisation, owner_role, "owner"),
        "creator": _member(organisation, developer_role, "creator"),
        "assignee": _member(organisation, developer_role, "assignee"),
    }


def test_agent_graphql_surface_uses_memberships_not_teams_or_local_bindings():
    graphql_schema = schema.graphql_schema
    query_fields = graphql_schema.query_type.fields
    mutation_fields = graphql_schema.mutation_type.fields
    agent_fields = graphql_schema.get_type("AgentType").fields

    assert "agentMemberships" in query_fields
    assert "agentTeamOptions" not in query_fields
    assert {
        "assignAgentMember",
        "updateAgentMemberWorkflows",
        "removeAgentMember",
    } <= set(mutation_fields)
    assert "updateAgentAccessBindings" not in mutation_fields
    assert "team" not in agent_fields
    assert "networkPolicies" not in agent_fields
    assert "identities" not in agent_fields
    assert {
        "createdBy",
        "memberships",
        "canManageMembers",
        "viewerWorkflowIds",
    } <= set(agent_fields)
    assert "teamId" not in mutation_fields["createAgent"].args
    assert "teamId" not in mutation_fields["updateAgent"].args


@pytest.mark.django_db
def test_creator_gets_only_workflows_they_create(management):
    organisation = management["organisation"]
    creator = management["creator"]
    created = CreateAgentMutation.mutate(
        None,
        _info(creator),
        organisation_id=organisation.id,
        name="Creator Agent",
        harness_type=Agent.CODEX,
    )
    second = CreateAgentWorkflowMutation.mutate(
        None,
        _info(creator),
        agent_id=created.agent.id,
        name="Second",
    ).workflow

    membership = AgentMembership.objects.get(
        agent=created.agent,
        member=creator,
        deleted_at__isnull=True,
    )
    assert set(
        AgentWorkflowMembership.objects.filter(
            agent_membership=membership,
            deleted_at__isnull=True,
        ).values_list("workflow_id", flat=True)
    ) == {created.default_workflow.id, second.id}
    assert list(
        resolve_agents(None, _info(management["assignee"]), organisation.id)
    ) == []


@pytest.mark.django_db
def test_owner_manages_exact_workflow_scope_and_removal(management):
    organisation = management["organisation"]
    creator = management["creator"]
    owner = management["owner"]
    assignee = management["assignee"]
    created = CreateAgentMutation.mutate(
        None,
        _info(creator),
        organisation_id=organisation.id,
        name="Shared Agent",
        harness_type=Agent.OTHER,
    )
    second = CreateAgentWorkflowMutation.mutate(
        None,
        _info(creator),
        agent_id=created.agent.id,
        name="Scoped",
    ).workflow

    assigned = AssignAgentMemberMutation.mutate(
        None,
        _info(owner),
        agent_id=created.agent.id,
        member_id=assignee.id,
        workflow_ids=[created.default_workflow.id, second.id],
    ).membership
    visible = resolve_agent_workflows(
        None,
        _info(assignee),
        organisation.id,
        agent_id=created.agent.id,
    )
    assert set(visible.values_list("id", flat=True)) == {
        created.default_workflow.id,
        second.id,
    }

    first_minted = MintAgentTokenMutation.mutate(
        None,
        _info(assignee),
        agent_id=created.agent.id,
        workflow_id=created.default_workflow.id,
        name="first workflow",
    ).minted
    first_token = first_minted.token
    second_minted = MintAgentTokenMutation.mutate(
        None,
        _info(assignee),
        agent_id=created.agent.id,
        workflow_id=second.id,
        name="second workflow",
    ).minted
    second_token = second_minted.token

    def generations():
        return [
            AgentWorkflow.objects.get(pk=workflow.pk).config_generation
            for workflow in (created.default_workflow, second)
        ]

    before = generations()

    UpdateAgentMemberWorkflowsMutation.mutate(
        None,
        _info(owner),
        membership_id=assigned.id,
        workflow_ids=[second.id],
    )
    # Only the Workflow the member left: a config being built for it, by the
    # member's own login or by a token of theirs, is not sent.
    assert generations() == [before[0] + 1, before[1]]
    first_token.refresh_from_db()
    second_token.refresh_from_db()
    assert first_token.deleted_at is not None
    assert second_token.deleted_at is None
    assert get_agent_token(_bearer(first_minted)) is None
    assert list(
        resolve_agent_workflows(
            None,
            _info(assignee),
            organisation.id,
            agent_id=created.agent.id,
        ).values_list("id", flat=True)
    ) == [second.id]

    with pytest.raises(GraphQLError, match="Workflow"):
        MintAgentTokenMutation.mutate(
            None,
            _info(assignee),
            agent_id=created.agent.id,
            workflow_id=created.default_workflow.id,
            name="not allowed",
        )
    assert str(second_token.created_by_id) == str(assignee.id)

    assert RemoveAgentMemberMutation.mutate(
        None,
        _info(owner),
        membership_id=assigned.id,
    ).ok is True
    assert list(resolve_agents(None, _info(assignee), organisation.id)) == []
    second_token.refresh_from_db()
    assert second_token.deleted_at is not None

    AssignAgentMemberMutation.mutate(
        None,
        _info(owner),
        agent_id=created.agent.id,
        member_id=assignee.id,
        workflow_ids=[created.default_workflow.id, second.id],
    )
    first_token.refresh_from_db()
    second_token.refresh_from_db()
    assert first_token.deleted_at is not None
    assert second_token.deleted_at is not None
    assert get_agent_token(_bearer(first_minted)) is None
    assert get_agent_token(_bearer(second_minted)) is None


@pytest.mark.django_db
def test_owner_implicit_access_cannot_be_assigned(management):
    creator = management["creator"]
    owner = management["owner"]
    created = CreateAgentMutation.mutate(
        None,
        _info(creator),
        organisation_id=management["organisation"].id,
        name="Implicit owner access",
        harness_type=Agent.OTHER,
    )

    with pytest.raises(GraphQLError, match="implicit access"):
        AssignAgentMemberMutation.mutate(
            None,
            _info(owner),
            agent_id=created.agent.id,
            member_id=owner.id,
            workflow_ids=[created.default_workflow.id],
        )


@pytest.mark.django_db
def test_a_save_from_an_outdated_list_leaves_the_members_workflows_alone(management):
    creator = management["creator"]
    owner = management["owner"]
    created = CreateAgentMutation.mutate(
        None,
        _info(creator),
        organisation_id=management["organisation"].id,
        name="Outdated list",
        harness_type=Agent.OTHER,
    )
    default = created.default_workflow
    second, third = (
        CreateAgentWorkflowMutation.mutate(
            None, _info(creator), agent_id=created.agent.id, name=name
        ).workflow
        for name in ("Second", "Third")
    )
    assigned = AssignAgentMemberMutation.mutate(
        None,
        _info(owner),
        agent_id=created.agent.id,
        member_id=management["assignee"].id,
        workflow_ids=[default.id, second.id],
    ).membership

    def held():
        return set(
            AgentWorkflowMembership.objects.filter(
                agent_membership=assigned, deleted_at__isnull=True
            ).values_list("workflow_id", flat=True)
        )

    # Second is taken away after the other page loaded.
    UpdateAgentMemberWorkflowsMutation.mutate(
        None,
        _info(owner),
        membership_id=assigned.id,
        workflow_ids=[default.id],
        expected_workflow_ids=[second.id, default.id],
    )

    with pytest.raises(GraphQLError, match="This member's Workflows changed"):
        UpdateAgentMemberWorkflowsMutation.mutate(
            None,
            _info(owner),
            membership_id=assigned.id,
            workflow_ids=[default.id, second.id, third.id],
            expected_workflow_ids=[default.id, second.id],
        )
    assert held() == {default.id}

    UpdateAgentMemberWorkflowsMutation.mutate(
        None,
        _info(owner),
        membership_id=assigned.id,
        workflow_ids=[default.id, third.id],
        expected_workflow_ids=[default.id],
    )
    assert held() == {default.id, third.id}
