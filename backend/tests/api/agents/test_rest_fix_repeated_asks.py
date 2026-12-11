"""What answers an ask an Agent repeats: a request still waiting, a recent
refusal, or an approval whose access is still in force."""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.db import transaction
from django.utils import timezone

from api.models import (
    AgentConnection,
    AgentMembership,
    AgentOrganisationSettings,
    AgentRequest,
    AgentWorkflow,
    AgentWorkflowGrant,
    AgentWorkflowMembership,
    ProviderCredentials,
)
from api.utils.agent_access import end_connection_access
from api.utils.agent_app_access import set_connection_environments
from backend.graphene.agents.mutations import (
    FulfillAgentRequestMutation,
    SetAgentWorkflowContextMutation,
    UpdateCustomAgentConnectionMutation,
)

from .app_secrets import app_connection, grant_app, lab  # noqa: F401
from .custom_connections import (
    ACTIONS,
    add_member,
    agent_client,
    approve,
    ask,
    bearer_definition,
    custom_connection,
    filed,
    for_workflow,
    grant,
    info,
    packaged_connection,
    refused,
    seal,
    use_test_server_keypair,
    workspace,
)

@pytest.fixture(autouse=True)
def server_keypair(monkeypatch):
    use_test_server_keypair(monkeypatch)

@pytest.fixture
def space(db):
    space = workspace("rest-fix-repeated-asks")
    space.client, _ = agent_client(space)
    for_workflow(space.client, space.workflow)
    return space

def _packaged_setup(space, name="AWS deploy", **extra):
    body = {
        "kind": "setup",
        "serviceType": "aws",
        "credentialProvider": "aws",
        "credentialName": name,
        "markdown": "Connect this Workflow to AWS.",
        **extra,
    }
    return ask(space.client, **body)

def _fulfil(space, agent_request, credential_name, **arguments):
    """Fulfil a packaged setup with a credential a member picked."""

    integrator = add_member(
        space.organisation,
        f"integrator-{uuid4().hex[:4]}",
        permissions={
            "Agents": ACTIONS,
            "AgentConnections": ACTIONS,
            "AgentRequests": ACTIONS,
            "IntegrationCredentials": ACTIONS,
        },
    )
    membership = AgentMembership.objects.create(
        agent=space.agent, member=integrator, assigned_by=space.member
    )
    AgentWorkflowMembership.objects.create(
        workflow=space.workflow, agent_membership=membership, assigned_by=space.member
    )
    credential = ProviderCredentials.objects.create(
        organisation=space.organisation,
        provider="aws",
        name=credential_name,
        credentials={},
    )
    return FulfillAgentRequestMutation.mutate(
        None,
        info(integrator),
        request_id=agent_request.id,
        expected_revision=str(agent_request.revision),
        credential_id=credential.id,
        expected_credential_revision=str(credential.revision),
        **arguments,
    )


def _revoke(granted):
    with transaction.atomic():
        end_connection_access(AgentWorkflowGrant.objects.filter(id=granted.id))

def test_a_repeated_ask_is_answered_whatever_the_member_named_the_credential(space):
    agent_request = filed(_packaged_setup(space, name="AWS deploy"))
    _fulfil(space, agent_request, "Production AWS")

    retry = _packaged_setup(space, name="AWS deploy")

    assert retry.status_code == 200, retry.content
    assert retry.json()["id"] == str(agent_request.id)
    assert retry.json()["cooldown"] is True
    assert retry.json()["credentialName"] == "Production AWS"


def test_a_pending_request_still_refuses_its_key_for_another_target(space):
    filed(_packaged_setup(space, name="AWS deploy", dedupKey="deploy-key-0001"))

    refused(
        _packaged_setup(space, name="AWS billing", dedupKey="deploy-key-0001"),
        "dedup_key_conflict",
        409,
    )


@pytest.mark.parametrize("until_revoked", [True, False])
def test_an_approval_answers_only_while_its_grant_is_in_force(space, until_revoked):
    agent_request = filed(_packaged_setup(space))
    result = _fulfil(
        space,
        agent_request,
        "AWS deploy",
        **({"until_revoked": True} if until_revoked else {"duration_seconds": 3600}),
    )
    answered = _packaged_setup(space)
    assert (answered.status_code, answered.json()["id"]) == (200, str(agent_request.id))

    _revoke(result.grant)

    again = _packaged_setup(space)
    assert again.status_code == 201, again.content
    assert again.json()["id"] != str(agent_request.id)
    assert again.json()["status"] == "pending"


def test_an_approval_stops_answering_when_its_grant_runs_out(space):
    agent_request = filed(_packaged_setup(space))
    result = _fulfil(space, agent_request, "AWS deploy", duration_seconds=3600)
    AgentWorkflowGrant.objects.filter(id=result.grant.id).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )

    assert _packaged_setup(space).status_code == 201


def _credential_update(space, connection, **extra):
    return ask(
        space.client,
        kind="credential_update",
        connectionId=str(connection.id),
        markdown="The AWS credential stopped working.",
        **extra,
    )


def test_an_approved_credential_update_does_not_answer_the_same_ask_again(space):
    aws = packaged_connection(space, "aws")
    grant(space, aws)
    agent_request = filed(_credential_update(space, aws))
    _fulfil(space, agent_request, "aws")

    again = _credential_update(space, aws)

    assert again.status_code == 201, again.content
    assert again.json()["id"] != str(agent_request.id)
    assert again.json()["status"] == "pending"


# An ask is the same ask by what the Agent sent, not by what the Console filled
# in for what it left out.


def _default_duration(space, seconds):
    AgentOrganisationSettings.objects.update_or_create(
        organisation=space.organisation,
        defaults={"default_request_duration_seconds": seconds},
    )


def _key(dedup_key):
    return {"dedupKey": dedup_key} if dedup_key else {}


@pytest.mark.parametrize("dedup_key", [None, "deploy-key-0001"])
def test_a_setup_naming_no_duration_is_the_same_ask_after_the_default_changes(
    space, dedup_key
):
    agent_request = filed(_packaged_setup(space, **_key(dedup_key)))
    _default_duration(space, 7200)

    again = _packaged_setup(space, **_key(dedup_key))

    assert again.status_code == 200, again.content
    assert again.json()["id"] == str(agent_request.id)
    assert AgentConnection.objects.filter(organisation=space.organisation).count() == 1
    agent_request.refresh_from_db()
    assert agent_request.duration_seconds == 3600


@pytest.mark.parametrize("dedup_key", [None, "renew-key-0001"])
def test_a_renewal_naming_no_duration_is_the_same_ask_after_the_default_changes(
    space, dedup_key
):
    connection = custom_connection(space)
    grant(space, connection)
    agent_request = filed(
        ask(space.client, action=_renew(connection), **_key(dedup_key))
    )
    _default_duration(space, 7200)

    again = ask(space.client, action=_renew(connection), **_key(dedup_key))

    assert again.status_code == 200, again.content
    assert again.json()["id"] == str(agent_request.id)


def test_a_duration_named_again_is_still_compared_with_the_one_stored(space):
    filed(_packaged_setup(space, dedupKey="deploy-key-0001"))
    _default_duration(space, 7200)

    refused(
        _packaged_setup(space, dedupKey="deploy-key-0001", durationSeconds=7200),
        "dedup_key_conflict",
        409,
    )


@pytest.mark.parametrize("dedup_key", [None, "rotate-key-0001"])
def test_a_credential_update_naming_no_credential_is_the_same_ask_after_a_rename(
    space, dedup_key
):
    aws = packaged_connection(space, "aws")
    grant(space, aws)
    agent_request = filed(_credential_update(space, aws, **_key(dedup_key)))
    ProviderCredentials.objects.filter(id=aws.authentication_id).update(
        name="Production AWS"
    )

    again = _credential_update(space, aws, **_key(dedup_key))

    assert again.status_code == 200, again.content
    assert again.json()["id"] == str(agent_request.id)
    agent_request.refresh_from_db()
    assert agent_request.credential_name == "aws"


def test_a_credential_update_naming_another_credential_is_another_ask(space):
    aws = packaged_connection(space, "aws")
    grant(space, aws)
    filed(_credential_update(space, aws, dedupKey="rotate-key-0001"))

    refused(
        _credential_update(
            space, aws, dedupKey="rotate-key-0001", credentialName="Production AWS"
        ),
        "dedup_key_conflict",
        409,
    )


# A pending request that can no longer be approved as it was made gives way to
# the same ask, which is filed again for a member to approve.


def _gave_way(stale, again):
    assert again.status_code == 201, again.content
    assert again.json()["id"] != str(stale.id)
    stale.refresh_from_db()
    assert stale.status == AgentRequest.CANCELLED
    return AgentRequest.objects.get(id=again.json()["id"])


def _answered_by(pending, again):
    assert again.status_code == 200, again.content
    assert (again.json()["id"], again.json()["cooldown"]) == (str(pending.id), True)
    pending.refresh_from_db()
    assert pending.status == AgentRequest.PENDING


def _renew(connection):
    return {"type": "agent_grant.renew", "version": 1, "connectionId": str(connection.id)}


def _lab_client(lab):
    client, _ = agent_client(lab)
    return for_workflow(client, lab.workflow)


def _app_renewal(client, connection):
    return ask(client, durationSeconds=900, action=_renew(connection))


def test_a_renewal_for_an_app_connection_that_gained_an_environment_gives_way(lab):
    client = _lab_client(lab)
    connection = app_connection(lab, [lab.dev])
    grant_app(lab, connection, expires_at=timezone.now() - timedelta(minutes=1))
    stale = filed(_app_renewal(client, connection))
    set_connection_environments(connection, [lab.dev, lab.prod])

    fresh = _gave_way(stale, _app_renewal(client, connection))

    approve(lab, fresh, lab.approver_info)
    assert AgentWorkflowGrant.objects.active().filter(
        workflow=lab.workflow, connection=connection
    ).exists()


def test_a_renewal_that_can_still_be_approved_answers_the_same_ask(lab):
    client = _lab_client(lab)
    connection = app_connection(lab, [lab.dev, lab.staging])
    grant_app(lab, connection, expires_at=timezone.now() - timedelta(minutes=1))
    pending = filed(_app_renewal(client, connection))
    set_connection_environments(connection, [lab.dev])

    _answered_by(pending, _app_renewal(client, connection))


def test_app_access_asked_before_a_revocation_gives_way_to_the_same_ask(lab):
    client = _lab_client(lab)
    connection = app_connection(lab, [lab.dev])
    granted = grant_app(lab, connection)
    app_access = {
        "type": "agent_connection.app_access",
        "version": 1,
        "appId": str(lab.app.id),
        "environmentIds": [str(lab.dev.id)],
        "access": "read",
    }
    stale = filed(ask(client, durationSeconds=900, action=app_access))
    _revoke(granted)

    fresh = _gave_way(stale, ask(client, durationSeconds=900, action=app_access))

    approve(lab, fresh, lab.approver_info)
    assert AgentWorkflowGrant.objects.active().filter(
        workflow=lab.workflow, connection=connection
    ).exists()


def test_a_renewal_asked_before_a_revocation_gives_way_to_the_same_ask(space):
    connection = custom_connection(space)
    granted = grant(space, connection)
    stale = filed(ask(space.client, durationSeconds=3600, action=_renew(connection)))
    _revoke(granted)

    fresh = _gave_way(
        stale, ask(space.client, durationSeconds=3600, action=_renew(connection))
    )

    approve(space, fresh)
    assert AgentWorkflowGrant.objects.active().filter(
        workflow=space.workflow, connection=connection
    ).exists()


def _allow(connection):
    return {
        "type": "agent_grant.allow",
        "version": 1,
        "connectionId": str(connection.id),
        "allow": {"class": "delete"},
    }


def test_an_allow_asked_under_a_grant_that_ended_gives_way_to_the_same_ask(space):
    connection = custom_connection(space)
    granted = grant(space, connection)
    stale = filed(ask(space.client, durationSeconds=600, action=_allow(connection)))
    _revoke(granted)
    regranted = grant(space, connection)

    fresh = _gave_way(
        stale, ask(space.client, durationSeconds=600, action=_allow(connection))
    )

    approve(space, fresh)
    regranted.refresh_from_db()
    assert [entry["class"] for entry in regranted.temporary_allows] == ["delete"]


def test_an_allow_under_the_same_grant_answers_the_same_ask(space):
    connection = custom_connection(space)
    grant(space, connection)
    pending = filed(ask(space.client, durationSeconds=600, action=_allow(connection)))

    _answered_by(
        pending, ask(space.client, durationSeconds=600, action=_allow(connection))
    )


def test_a_removal_asked_under_a_grant_that_ended_gives_way_to_the_same_ask(space):
    connection = custom_connection(space)
    granted = grant(space, connection)
    removal = {
        "type": "agent_connection.remove",
        "version": 1,
        "connectionId": str(connection.id),
    }
    stale = filed(ask(space.client, action=removal))
    _revoke(granted)
    grant(space, connection)

    fresh = _gave_way(stale, ask(space.client, action=removal))

    approve(space, fresh)
    assert not AgentWorkflowGrant.objects.active().filter(
        workflow=space.workflow, connection=connection
    ).exists()


def test_a_secret_update_for_a_changed_definition_gives_way_to_the_same_ask(space):
    reviewed = bearer_definition(path="/v1/*")
    connection = custom_connection(space, reviewed)
    grant(space, connection)
    secret_update = {
        "type": "agent_connection.secret_update",
        "version": 1,
        "connectionId": str(connection.id),
    }
    stale = filed(ask(space.client, action=secret_update))
    changed = bearer_definition(path="/v2/*")
    UpdateCustomAgentConnectionMutation.mutate(
        None,
        space.info,
        connection_id=connection.id,
        definition=changed,
        sealed_value=seal(
            changed, connection.test_keys.public_key, fields={"token": "editor-token"}
        ),
    )

    fresh = _gave_way(stale, ask(space.client, action=secret_update))

    approve(
        space,
        fresh,
        inputs={
            "sealedValue": seal(
                changed,
                connection.test_keys.public_key,
                fields={"token": "reviewer-token"},
            )
        },
    )
    fresh.refresh_from_db()
    assert fresh.status == AgentRequest.APPROVED


def _context_update(markdown="Deploys go out on Tuesdays."):
    return {"type": "agent_workflow.context_update", "version": 1, "markdown": markdown}


def _member_edits_the_context(space):
    SetAgentWorkflowContextMutation.mutate(
        None,
        space.info,
        workflow_id=space.workflow.id,
        markdown="A member wrote this in the meantime.",
    )


def test_a_context_update_written_from_older_text_gives_way_to_the_same_ask(space):
    stale = filed(ask(space.client, action=_context_update()))
    _member_edits_the_context(space)

    fresh = _gave_way(stale, ask(space.client, action=_context_update()))

    approve(space, fresh)
    assert (
        AgentWorkflow.objects.get(id=space.workflow.id).context_markdown
        == "Deploys go out on Tuesdays."
    )


def test_a_request_that_can_no_longer_be_approved_keeps_its_key_from_another_ask(
    space,
):
    stale = filed(
        ask(space.client, dedupKey="context-key-0001", action=_context_update())
    )
    _member_edits_the_context(space)

    refused(
        ask(
            space.client,
            dedupKey="context-key-0001",
            action=_context_update("Deploys go out on Thursdays."),
        ),
        "dedup_key_conflict",
        409,
    )
    stale.refresh_from_db()
    assert stale.status == AgentRequest.PENDING


def _member_replaces_the_credential(space, connection):
    connection.authentication = ProviderCredentials.objects.create(
        organisation=space.organisation, provider="aws", name="aws", credentials={}
    )
    connection.save(update_fields=["authentication", "updated_at"])


@pytest.mark.parametrize("dedup_key", [None, "rotate-key-0001"])
def test_a_credential_update_for_a_replaced_credential_gives_way_to_the_same_ask(
    space, dedup_key
):
    aws = packaged_connection(space, "aws")
    grant(space, aws)
    stale = filed(_credential_update(space, aws, **_key(dedup_key)))
    _member_replaces_the_credential(space, aws)

    fresh = _gave_way(stale, _credential_update(space, aws, **_key(dedup_key)))

    _fulfil(space, fresh, "Rotated AWS")
    fresh.refresh_from_db()
    assert fresh.status == AgentRequest.APPROVED


@pytest.mark.parametrize("dedup_key", [None, "rotate-key-0001"])
def test_a_credential_update_under_a_grant_that_ended_gives_way_to_the_same_ask(
    space, dedup_key
):
    aws = packaged_connection(space, "aws")
    granted = grant(space, aws)
    stale = filed(_credential_update(space, aws, **_key(dedup_key)))
    _revoke(granted)
    grant(space, aws)

    fresh = _gave_way(stale, _credential_update(space, aws, **_key(dedup_key)))

    _fulfil(space, fresh, "Rotated AWS")
    fresh.refresh_from_db()
    assert fresh.status == AgentRequest.APPROVED


@pytest.mark.parametrize("dedup_key", [None, "rotate-key-0001"])
def test_a_credential_update_that_can_still_be_fulfilled_answers_the_same_ask(
    space, dedup_key
):
    aws = packaged_connection(space, "aws")
    grant(space, aws)
    pending = filed(_credential_update(space, aws, **_key(dedup_key)))

    _answered_by(pending, _credential_update(space, aws, **_key(dedup_key)))
