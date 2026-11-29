"""What goes with what: an Agent's events outlive the token and the member
behind them, and an organisation purge removes every Agent row it holds."""

from datetime import timedelta

import pytest
from django.apps import apps
from django.db.models import RestrictedError
from django.utils import timezone

from api.models import (
    Agent,
    AgentConnection,
    AgentDecoy,
    AgentEvent,
    AgentRequest,
    AgentToken,
    AgentWorkflowGrant,
    CustomUser,
    Organisation,
    OrganisationMember,
    ProviderCredentials,
    Role,
)
from api.tasks import organisation_deletion as jobs
from api.tasks.organisation_deletion import _delete_organisation
from api.utils.agent_config import get_config_registry
from api.utils.agents import create_agent_with_default_workflow, mint_agent_token

_ACTIONS = ["create", "read", "update", "delete"]


@pytest.fixture
def lifecycle(db):
    organisation = Organisation.objects.create(
        name="Agent lifecycle cascades", identity_key="00" * 32
    )
    role = Role.objects.create(
        organisation=organisation,
        name="Agent lifecycle owner",
        permissions={
            "permissions": {"Agents": _ACTIONS, "AgentConnections": _ACTIONS},
            "agent_permissions": {
                "AgentWorkflows": _ACTIONS,
                "AgentSessions": _ACTIONS,
                "AgentTokens": _ACTIONS,
            },
        },
    )
    user = CustomUser.objects.create_user(
        username="agent-lifecycle-owner", email="agent-lifecycle@example.com"
    )
    member = OrganisationMember.objects.create(
        organisation=organisation, user=user, role=role
    )
    agent, workflow = create_agent_with_default_workflow(
        organisation=organisation,
        name="Lifecycle agent",
        harness_type=Agent.CODEX,
        created_by=member,
    )
    credential = ProviderCredentials.objects.create(
        organisation=organisation, provider="aws", name="AWS", credentials={}
    )
    connection = AgentConnection.objects.create(
        organisation=organisation,
        name="AWS",
        service_type="aws",
        config=get_config_registry().validate_service_config("aws", {}),
        authentication=credential,
        state=AgentConnection.ACTIVE,
        created_by=member,
        updated_by=member,
    )
    return {
        "organisation": organisation,
        "member": member,
        "agent": agent,
        "workflow": workflow,
        "connection": connection,
    }


def _event(lifecycle, event_id, run="lifecycle-run-0001"):
    return AgentEvent.objects.create(
        event_id=event_id,
        organisation=lifecycle["organisation"],
        agent=lifecycle["agent"],
        workflow=lifecycle["workflow"],
        run=run,
        proxy_created_at=timezone.now(),
        event_type="request",
        protocol="http",
        host="sts.amazonaws.com",
        provider="aws",
        proxy_decision=AgentEvent.ALLOW,
    )


@pytest.mark.django_db
def test_an_agents_events_survive_its_token_and_its_member_being_deleted(lifecycle):
    token, _, _ = mint_agent_token(
        agent=lifecycle["agent"],
        workflow=lifecycle["workflow"],
        name="setup",
        created_by=lifecycle["member"],
    )
    event = _event(lifecycle, "kept-0001")

    AgentToken.objects.filter(id=token.id).delete()
    # A hard delete, as a user account deletion cascades into its memberships.
    OrganisationMember.objects.filter(id=lifecycle["member"].id).delete()

    event.refresh_from_db()
    assert event.run == "lifecycle-run-0001"
    assert str(event.workflow_id) == str(lifecycle["workflow"].id)


@pytest.mark.django_db
def test_organisation_purge_removes_workflow_grants(lifecycle):
    organisation = lifecycle["organisation"]
    retired = AgentWorkflowGrant.objects.create(
        organisation=organisation,
        workflow=lifecycle["workflow"],
        connection=lifecycle["connection"],
        created_by=lifecycle["member"],
    )
    retired.delete()
    assert retired.deleted_at is not None
    grant = AgentWorkflowGrant.objects.create(
        organisation=organisation,
        workflow=lifecycle["workflow"],
        connection=lifecycle["connection"],
        created_by=lifecycle["member"],
    )
    organisation.deleted_at = timezone.now() - timedelta(days=8)
    organisation.save(update_fields=["deleted_at"])

    _delete_organisation(organisation)

    assert not Organisation.objects.filter(id=organisation.id).exists()
    assert not AgentWorkflowGrant.objects.filter(
        id__in=[grant.id, retired.id]
    ).exists()
    assert not AgentConnection.objects.filter(
        id=lifecycle["connection"].id
    ).exists()


@pytest.mark.django_db
def test_connections_with_grants_still_cannot_be_hard_deleted(lifecycle):
    AgentWorkflowGrant.objects.create(
        organisation=lifecycle["organisation"],
        workflow=lifecycle["workflow"],
        connection=lifecycle["connection"],
        created_by=lifecycle["member"],
    )

    with pytest.raises(RestrictedError):
        AgentConnection.objects.filter(id=lifecycle["connection"].id).delete()


def _agent_models():
    """Every model of the Agents feature, whatever is added to it later."""

    return [
        model
        for model in apps.get_app_config("api").get_models()
        if model.__name__.startswith("Agent")
    ]


@pytest.mark.django_db
def test_organisation_purge_batches_agent_runtime_rows(lifecycle, monkeypatch):
    organisation = lifecycle["organisation"]
    grant = AgentWorkflowGrant.objects.create(
        organisation=organisation,
        workflow=lifecycle["workflow"],
        connection=lifecycle["connection"],
        created_by=lifecycle["member"],
    )
    AgentDecoy.objects.create(
        organisation=organisation,
        agent=lifecycle["agent"],
        grant=grant,
        kind="secret_access_key",
        field_name="secret_access_key",
        decoy_value="PHX-purge-decoy",
    )
    for index in range(3):
        _event(lifecycle, f"purge-{index}")
    # A row the Console wrote itself, for no run.
    _event(lifecycle, "purge-console", run="")
    monkeypatch.setattr(jobs, "SECRET_EVENT_BATCH_SIZE", 2)
    monkeypatch.setattr(jobs, "SECRET_EVENT_SLEEP_MS", 0)
    organisation.deleted_at = timezone.now() - timedelta(days=8)
    organisation.save(update_fields=["deleted_at"])

    assert jobs._delete_agent_runtime_rows(organisation) is True
    for model in (AgentEvent, AgentDecoy):
        assert not model.objects.filter(organisation_id=organisation.id).exists()
    _delete_organisation(organisation)

    assert not Organisation.objects.filter(id=organisation.id).exists()


@pytest.mark.django_db
def test_the_rows_batched_ahead_of_a_purge_are_models_that_exist():
    assert jobs.AGENT_RUNTIME_MODELS == ("AgentEvent", "AgentDecoy")
    for name in jobs.AGENT_RUNTIME_MODELS:
        assert apps.get_model("api", name) in _agent_models()


@pytest.mark.django_db
def test_organisation_purge_leaves_no_agent_row_of_any_kind(lifecycle):
    """Whatever an Agent, a Workflow, a token, a request, a grant, a decoy or
    an event left behind goes with its organisation."""

    organisation = lifecycle["organisation"]
    mint_agent_token(
        agent=lifecycle["agent"],
        workflow=lifecycle["workflow"],
        name="setup",
        created_by=lifecycle["member"],
    )
    grant = AgentWorkflowGrant.objects.create(
        organisation=organisation,
        workflow=lifecycle["workflow"],
        connection=lifecycle["connection"],
        created_by=lifecycle["member"],
    )
    AgentDecoy.objects.create(
        organisation=organisation,
        agent=lifecycle["agent"],
        grant=grant,
        kind="secret_access_key",
        field_name="secret_access_key",
        decoy_value="PHX-purge-decoy",
    )
    _event(lifecycle, "purge-everything")
    AgentRequest.objects.create(
        organisation=organisation,
        workflow=lifecycle["workflow"],
        connection=lifecycle["connection"],
        grant=grant,
        kind=AgentRequest.CREDENTIAL_UPDATE,
        markdown="Rotate the key.",
    )
    populated = {
        model.__name__ for model in _agent_models() if model._base_manager.exists()
    }
    assert {
        "Agent",
        "AgentWorkflow",
        "AgentMembership",
        "AgentWorkflowMembership",
        "AgentToken",
        "AgentConnection",
        "AgentWorkflowGrant",
        "AgentDecoy",
        "AgentEvent",
        "AgentRequest",
    } <= populated
    organisation.deleted_at = timezone.now() - timedelta(days=8)
    organisation.save(update_fields=["deleted_at"])

    assert jobs._delete_agent_runtime_rows(organisation) is True
    _delete_organisation(organisation)

    assert not Organisation.objects.filter(id=organisation.id).exists()
    left = {
        model.__name__: model._base_manager.count()
        for model in _agent_models()
        if model._base_manager.exists()
    }
    assert left == {}
