"""An Agent token whose creator lost the access it needs is retired then, so
nothing that gives the access back makes it work again."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from django.test import RequestFactory
from rest_framework.test import APIRequestFactory, force_authenticate

from api.models import (
    Agent,
    AgentToken,
    CustomUser,
    Organisation,
    OrganisationMember,
    Role,
)
from api.utils.agents import retire_unusable_agent_tokens
from api.utils.rest import get_agent_token
from api.views.members import PublicMemberDetailView
from api.views.roles import PublicRoleDetailView
from backend.graphene.agents.mutations import (
    AssignAgentMemberMutation,
    CreateAgentMutation,
    CreateAgentWorkflowMutation,
    MintAgentTokenMutation,
    UpdateAgentMemberWorkflowsMutation,
)
from backend.graphene.mutations.access import UpdateCustomRoleMutation
from backend.graphene.mutations.organisation import UpdateOrganisationMemberRole


AGENT_PERMISSIONS = {
    "permissions": {"Agents": ["create", "read", "update"]},
    "agent_permissions": {
        "AgentWorkflows": ["create", "read", "update", "delete"],
        "AgentTokens": ["create", "read", "delete"],
        "AgentSessions": ["create", "read", "delete"],
    },
}


def _info(member):
    request = RequestFactory().post("/graphql/")
    request.user = member.user
    return SimpleNamespace(context=request)


def _member(organisation, role, suffix):
    user = CustomUser.objects.create_user(
        username=f"retire-{suffix}", email=f"retire-{suffix}@example.com"
    )
    return OrganisationMember.objects.create(
        organisation=organisation, user=user, role=role, identity_key="11" * 32
    )


def _mint(member, agent, workflow, name="laptop"):
    return MintAgentTokenMutation.mutate(
        None, _info(member), agent_id=agent.id, workflow_id=workflow.id, name=name
    ).minted


def _works(minted):
    return get_agent_token(f"Bearer Agent {minted.full_token.split(':')[2]}") is not None


def _live(minted):
    return AgentToken.objects.filter(
        id=minted.token.id, deleted_at__isnull=True
    ).exists()


def _update_role_over_rest(actor, role, permissions):
    request = APIRequestFactory().put(
        f"/public/v1/roles/{role.id}/", {"permissions": permissions}, format="json"
    )
    force_authenticate(
        request,
        user=actor.user,
        token={
            "auth_type": "User",
            "org_member": actor,
            "service_account": None,
            "organisation": actor.organisation,
            "org_only": True,
        },
    )
    response = PublicRoleDetailView.as_view()(request, role_id=role.id)
    assert response.status_code == 200, response.data


def _update_role_over_graphql(actor, role, permissions):
    UpdateCustomRoleMutation.mutate(
        None,
        _info(actor),
        id=role.id,
        name=role.name,
        description=role.description,
        color=role.color,
        permissions=permissions,
    )


ROLE_UPDATES = pytest.mark.parametrize(
    "update_role",
    [_update_role_over_rest, _update_role_over_graphql],
    ids=["rest", "graphql"],
)


def _change_member_role_over_rest(actor, member, role, *, fails=False):
    request = APIRequestFactory().put(
        f"/public/v1/members/{member.id}/", {"role_id": str(role.id)}, format="json"
    )
    force_authenticate(
        request,
        user=actor.user,
        token={
            "auth_type": "User",
            "org_member": actor,
            "service_account": None,
            "organisation": actor.organisation,
            "org_only": True,
        },
    )
    response = PublicMemberDetailView.as_view()(request, member_id=member.id)
    assert response.status_code == (500 if fails else 200)


def _change_member_role_over_graphql(actor, member, role, *, fails=False):
    with pytest.raises(RuntimeError) if fails else nullcontext():
        UpdateOrganisationMemberRole.mutate(
            None, _info(actor), member_id=member.id, role_id=role.id
        )


MEMBER_ROLE_CHANGES = pytest.mark.parametrize(
    "change_role, retire_path",
    [
        (_change_member_role_over_rest, "api.views.members"),
        (_change_member_role_over_graphql, "backend.graphene.mutations.organisation"),
    ],
    ids=["rest", "graphql"],
)


@pytest.fixture
def setup(db):
    organisation = Organisation.objects.create(
        name="Retirement organisation",
        identity_key="00" * 32,
        plan=Organisation.PRO_PLAN,
    )
    owner_role = Role.objects.create(
        name="Owner", organisation=organisation, is_default=True, managed_key="owner"
    )
    admin_role = Role.objects.create(
        name="Admin", organisation=organisation, is_default=True, managed_key="admin"
    )
    developer_role = Role.objects.create(
        name="Agent developer", organisation=organisation, permissions=AGENT_PERMISSIONS
    )
    owner = _member(organisation, owner_role, "owner")
    created = CreateAgentMutation.mutate(
        None,
        _info(owner),
        organisation_id=organisation.id,
        name="Retirement Agent",
        harness_type=Agent.CODEX,
    )
    return SimpleNamespace(
        organisation=organisation,
        owner=owner,
        admin=_member(organisation, admin_role, "admin"),
        developer=_member(organisation, developer_role, "developer"),
        developer_role=developer_role,
        agent=created.agent,
        workflow=created.default_workflow,
    )


@pytest.mark.django_db
def test_a_demoted_admins_token_is_retired_and_assignment_does_not_revive_it(setup):
    minted = _mint(setup.admin, setup.agent, setup.workflow)
    assert _works(minted)

    UpdateOrganisationMemberRole.mutate(
        None,
        _info(setup.owner),
        member_id=setup.admin.id,
        role_id=setup.developer_role.id,
    )

    assert not _live(minted)
    token = AgentToken.objects.get(id=minted.token.id)
    assert token.wrapped_key_share == ""

    AssignAgentMemberMutation.mutate(
        None,
        _info(setup.owner),
        agent_id=setup.agent.id,
        member_id=setup.admin.id,
        workflow_ids=[setup.workflow.id],
    )

    assert not _live(minted)
    assert not _works(minted)
    # A token minted after the assignment is the one that works.
    assert _works(_mint(setup.admin, setup.agent, setup.workflow, name="new laptop"))


@pytest.mark.django_db
@MEMBER_ROLE_CHANGES
def test_a_role_change_whose_token_retirement_fails_keeps_the_old_role(
    setup, monkeypatch, change_role, retire_path
):
    minted = _mint(setup.admin, setup.agent, setup.workflow)

    def retirement_fails(**kwargs):
        raise RuntimeError("retirement failed")

    monkeypatch.setattr(
        f"{retire_path}.retire_unusable_agent_tokens", retirement_fails
    )
    change_role(setup.owner, setup.admin, setup.developer_role, fails=True)

    assert OrganisationMember.objects.get(id=setup.admin.id).role.managed_key == "admin"
    assert _live(minted)


@pytest.mark.django_db
@MEMBER_ROLE_CHANGES
def test_a_role_change_retires_the_tokens_the_new_role_cannot_use(
    setup, change_role, retire_path
):
    minted = _mint(setup.admin, setup.agent, setup.workflow)

    change_role(setup.owner, setup.admin, setup.developer_role)

    member = OrganisationMember.objects.get(id=setup.admin.id)
    assert member.role.name == setup.developer_role.name
    assert not _live(minted)
    assert not _works(minted)


@pytest.mark.django_db
def test_a_role_change_that_keeps_the_access_keeps_the_token(setup):
    AssignAgentMemberMutation.mutate(
        None,
        _info(setup.owner),
        agent_id=setup.agent.id,
        member_id=setup.developer.id,
        workflow_ids=[setup.workflow.id],
    )
    minted = _mint(setup.developer, setup.agent, setup.workflow)
    other_role = Role.objects.create(
        name="Agent operator",
        organisation=setup.organisation,
        permissions=AGENT_PERMISSIONS,
    )

    UpdateOrganisationMemberRole.mutate(
        None,
        _info(setup.owner),
        member_id=setup.developer.id,
        role_id=other_role.id,
    )

    assert _live(minted)
    assert _works(minted)


@pytest.mark.django_db
def test_a_role_that_loses_the_permission_retires_its_holders_tokens(setup):
    AssignAgentMemberMutation.mutate(
        None,
        _info(setup.owner),
        agent_id=setup.agent.id,
        member_id=setup.developer.id,
        workflow_ids=[setup.workflow.id],
    )
    minted = _mint(setup.developer, setup.agent, setup.workflow)
    owners = _mint(setup.owner, setup.agent, setup.workflow, name="owner laptop")

    role = setup.developer_role
    role.permissions = {
        **AGENT_PERMISSIONS,
        "agent_permissions": {
            **AGENT_PERMISSIONS["agent_permissions"],
            "AgentSessions": ["read"],
        },
    }
    role.save()
    assert retire_unusable_agent_tokens(role=role) == 1

    assert not _live(minted)
    assert _live(owners)

    # Giving the permission back does not bring the token back.
    role.permissions = AGENT_PERMISSIONS
    role.save()
    assert retire_unusable_agent_tokens(role=role) == 0
    assert not _works(minted)


@pytest.mark.django_db
@ROLE_UPDATES
def test_a_role_update_that_leaves_out_agent_permissions_keeps_them_and_the_token(
    setup, update_role
):
    AssignAgentMemberMutation.mutate(
        None,
        _info(setup.owner),
        agent_id=setup.agent.id,
        member_id=setup.developer.id,
        workflow_ids=[setup.workflow.id],
    )
    minted = _mint(setup.developer, setup.agent, setup.workflow)

    update_role(
        setup.owner,
        setup.developer_role,
        {
            "permissions": AGENT_PERMISSIONS["permissions"],
            "app_permissions": {"Secrets": ["read"]},
        },
    )

    setup.developer_role.refresh_from_db()
    assert setup.developer_role.permissions == {
        **AGENT_PERMISSIONS,
        "app_permissions": {"Secrets": ["read"]},
    }
    assert _live(minted)
    assert _works(minted)


@pytest.mark.django_db
@ROLE_UPDATES
@pytest.mark.parametrize("key", ["agent_permissions", "agentPermissions"])
def test_a_role_update_with_empty_agent_permissions_removes_them_and_retires_the_token(
    setup, update_role, key
):
    AssignAgentMemberMutation.mutate(
        None,
        _info(setup.owner),
        agent_id=setup.agent.id,
        member_id=setup.developer.id,
        workflow_ids=[setup.workflow.id],
    )
    minted = _mint(setup.developer, setup.agent, setup.workflow)

    update_role(
        setup.owner,
        setup.developer_role,
        {
            "permissions": AGENT_PERMISSIONS["permissions"],
            "app_permissions": {},
            key: {},
        },
    )

    setup.developer_role.refresh_from_db()
    assert setup.developer_role.permissions["agent_permissions"] == {}
    assert not _live(minted)
    assert not _works(minted)


@pytest.mark.django_db
def test_adding_a_workflow_retires_a_token_the_member_could_not_use_there(setup):
    second = CreateAgentWorkflowMutation.mutate(
        None, _info(setup.owner), agent_id=setup.agent.id, name="Second"
    ).workflow
    # Minted for the second Workflow while an Admin, then demoted by a path
    # that retired nothing, as a token from before this rule would be.
    stale = _mint(setup.admin, setup.agent, second)
    OrganisationMember.objects.filter(id=setup.admin.id).update(
        role=setup.developer_role
    )
    membership = AssignAgentMemberMutation.mutate(
        None,
        _info(setup.owner),
        agent_id=setup.agent.id,
        member_id=setup.admin.id,
        workflow_ids=[setup.workflow.id],
    ).membership
    assert not _live(stale)

    kept = _mint(
        OrganisationMember.objects.get(id=setup.admin.id), setup.agent, setup.workflow
    )
    UpdateAgentMemberWorkflowsMutation.mutate(
        None,
        _info(setup.owner),
        membership_id=membership.id,
        workflow_ids=[setup.workflow.id, second.id],
    )

    assert _live(kept)
    assert _works(kept)
