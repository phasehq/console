"""An approval carries out what was asked of the target as it was then. A
target that changed since, or access a member took away since, needs a new
request."""

from datetime import timedelta

import pytest
from django.db import transaction
from django.utils import timezone
from graphql import GraphQLError

from api.models import AgentRequest, AgentWorkflowGrant
from api.utils.agent_access import end_connection_access, iso_timestamp
from api.utils.agent_app_access import set_connection_environments
from api.utils.request_actions import action_handler
from backend.graphene.agents.mutations import (
    ResolveAgentRequestMutation,
    UpdateCustomAgentConnectionMutation,
)

from .app_secrets import app_connection, grant_app, lab  # noqa: F401
from .custom_connections import (
    agent_client,
    approve,
    ask,
    bearer_definition,
    custom_connection,
    filed,
    for_workflow,
    grant,
    info,
    seal,
    use_test_server_keypair,
    workspace,
)

@pytest.fixture(autouse=True)
def server_keypair(monkeypatch):
    use_test_server_keypair(monkeypatch)

@pytest.fixture
def space(db):
    space = workspace("rest-fix-approvals")
    space.client, _ = agent_client(space)
    for_workflow(space.client, space.workflow)
    return space

@pytest.fixture
def agent(lab):
    client, _ = agent_client(lab)
    for_workflow(client, lab.workflow)
    return client

def _revoke(granted):
    with transaction.atomic():
        end_connection_access(AgentWorkflowGrant.objects.filter(id=granted.id))

def test_a_secret_update_is_refused_once_the_definition_changed(space):
    reviewed = bearer_definition(path="/v1/*")
    connection = custom_connection(space, reviewed)
    grant(space, connection)
    agent_request = filed(
        ask(
            space.client,
            action={
                "type": "agent_connection.secret_update",
                "version": 1,
                "connectionId": str(connection.id),
            },
        )
    )
    plain = {**reviewed, "allowPlainHttp": True}
    UpdateCustomAgentConnectionMutation.mutate(
        None,
        space.info,
        connection_id=connection.id,
        definition=plain,
        sealed_value=seal(
            plain, connection.test_keys.public_key, fields={"token": "editor-token"}
        ),
    )
    connection.refresh_from_db()
    revision = connection.value_revision

    with pytest.raises(GraphQLError, match="changed after this request was made"):
        approve(
            space,
            agent_request,
            inputs={
                "sealedValue": seal(
                    reviewed,
                    connection.test_keys.public_key,
                    fields={"token": "reviewer-token"},
                )
            },
        )

    agent_request.refresh_from_db()
    connection.refresh_from_db()
    assert agent_request.status == AgentRequest.PENDING
    assert connection.value_revision == revision

def _allow_request(agent, connection, name="delete"):
    return filed(
        ask(
            agent,
            durationSeconds=600,
            action={
                "type": "agent_grant.allow",
                "version": 1,
                "connectionId": str(connection.id),
                "allow": {"class": name},
            },
        )
    )


def test_an_allow_does_not_follow_an_environment_added_after_it_was_asked(lab, agent):
    connection = app_connection(lab, [lab.dev])
    granted = grant_app(lab, connection)
    agent_request = _allow_request(agent, connection)
    set_connection_environments(connection, [lab.dev, lab.prod])

    with pytest.raises(GraphQLError, match="covers environments it did not"):
        approve(lab, agent_request, lab.approver_info)

    agent_request.refresh_from_db()
    granted.refresh_from_db()
    assert agent_request.status == AgentRequest.PENDING
    assert granted.temporary_allows == []


def test_an_allow_is_still_given_when_the_connection_covers_the_same_or_less(lab, agent):
    connection = app_connection(lab, [lab.dev, lab.staging])
    granted = grant_app(lab, connection)
    agent_request = _allow_request(agent, connection)
    set_connection_environments(connection, [lab.dev])

    approve(lab, agent_request, lab.approver_info)

    granted.refresh_from_db()
    assert [allow["class"] for allow in granted.temporary_allows] == ["delete"]


def _app_renewal(agent, connection):
    return filed(
        ask(
            agent,
            durationSeconds=900,
            action={
                "type": "agent_grant.renew",
                "version": 1,
                "connectionId": str(connection.id),
            },
        )
    )


def _lapsed(lab, connection):
    return grant_app(
        lab, connection, expires_at=timezone.now() - timedelta(minutes=1)
    )


def test_a_renewal_does_not_follow_an_environment_added_after_it_was_asked(lab, agent):
    connection = app_connection(lab, [lab.dev])
    _lapsed(lab, connection)
    agent_request = _app_renewal(agent, connection)
    set_connection_environments(connection, [lab.dev, lab.prod])

    with pytest.raises(GraphQLError, match="covers environments it did not"):
        approve(lab, agent_request, lab.approver_info)

    agent_request.refresh_from_db()
    assert agent_request.status == AgentRequest.PENDING
    assert not AgentWorkflowGrant.objects.active().filter(
        workflow=lab.workflow, connection=connection
    ).exists()


def test_a_renewal_is_still_given_when_the_connection_covers_the_same_or_less(lab, agent):
    connection = app_connection(lab, [lab.dev, lab.staging])
    _lapsed(lab, connection)
    agent_request = _app_renewal(agent, connection)
    set_connection_environments(connection, [lab.dev])

    approve(lab, agent_request, lab.approver_info)

    assert AgentWorkflowGrant.objects.active().filter(
        workflow=lab.workflow, connection=connection
    ).exists()


def test_a_renewals_review_names_the_app_and_environments_it_would_reach(lab, agent):
    connection = app_connection(lab, [lab.dev, lab.prod])
    _lapsed(lab, connection)
    agent_request = _app_renewal(agent, connection)

    review = action_handler(agent_request.action).describe(
        agent_request, agent_request.action, lab.approver
    )

    assert review["current"]["app"] == {"id": str(lab.app.id), "name": lab.app.name}
    assert {environment["id"] for environment in review["current"]["environments"]} == {
        str(lab.dev.id),
        str(lab.prod.id),
    }
    assert review["current"]["state"] == "expired"


def test_a_renewals_review_shows_the_rules_the_renewed_access_runs_under(lab, agent):
    writes = {"version": 1, "default": "allow", "rules": []}
    connection = app_connection(lab, [lab.dev], policy=writes)
    _lapsed(lab, connection)
    agent_request = _app_renewal(agent, connection)

    review = action_handler(agent_request.action).describe(
        agent_request, agent_request.action, lab.approver
    )

    assert review["current"]["policy"] == {"version": 1, "default": "allow", "rules": []}


def _renewal(space, connection, duration=3600):
    return filed(
        ask(
            space.client,
            durationSeconds=duration,
            action={
                "type": "agent_grant.renew",
                "version": 1,
                "connectionId": str(connection.id),
            },
        )
    )


@pytest.mark.parametrize(
    "ended_hours_ago,state",
    [(3, "revoked"), (0.5, "expired")],
    ids=["ended-before-its-expiry", "ended-after-its-expiry"],
)
def test_a_renewals_review_tells_a_revoked_grant_from_an_expired_one(
    space, ended_hours_ago, state
):
    connection = custom_connection(space)
    granted = grant(space, connection)
    now = timezone.now()
    ended_at = now - timedelta(hours=ended_hours_ago)
    AgentWorkflowGrant.objects.filter(id=granted.id).update(
        expires_at=now - timedelta(hours=1), deleted_at=ended_at
    )
    agent_request = _renewal(space, connection)

    review = action_handler(agent_request.action).describe(
        agent_request, agent_request.action, space.member
    )

    assert review["current"]["state"] == state
    assert review["current"].get("revokedAt") == (
        iso_timestamp(ended_at) if state == "revoked" else None
    )


def test_a_renewal_asked_before_a_revocation_does_not_restore_access(space):
    connection = custom_connection(space)
    granted = grant(space, connection)
    agent_request = _renewal(space, connection)
    _revoke(granted)
    in_force = AgentWorkflowGrant.objects.active().filter(
        workflow=space.workflow, connection=connection
    )

    with pytest.raises(GraphQLError, match="removed this access after"):
        approve(space, agent_request)

    agent_request.refresh_from_db()
    assert agent_request.status == AgentRequest.PENDING
    assert not in_force.exists()
    # Asked again after the revocation, it is the member's to give back.
    approve(space, _renewal(space, connection, duration=7200))
    assert in_force.exists()


def test_a_renewal_still_gives_back_access_that_ran_out_after_it_was_asked(space):
    connection = custom_connection(space)
    granted = grant(space, connection)
    agent_request = _renewal(space, connection)
    AgentWorkflowGrant.objects.filter(id=granted.id).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )

    approve(space, agent_request)

    assert AgentWorkflowGrant.objects.active().filter(
        workflow=space.workflow, connection=connection
    ).exists()


def _outsider():
    return info(workspace("rest-fix-approvals-elsewhere").member)


def test_a_member_of_another_organisation_cannot_approve_a_request(space):
    connection = custom_connection(space)
    grant(space, connection)
    agent_request = _renewal(space, connection)

    with pytest.raises(GraphQLError, match="access to this organisation"):
        approve(space, agent_request, _outsider())

    agent_request.refresh_from_db()
    assert agent_request.status == AgentRequest.PENDING


def test_a_member_of_another_organisation_cannot_deny_a_request(space):
    connection = custom_connection(space)
    grant(space, connection)
    agent_request = _renewal(space, connection)

    with pytest.raises(GraphQLError, match="access to this organisation"):
        ResolveAgentRequestMutation.mutate(
            None,
            _outsider(),
            request_id=agent_request.id,
            expected_revision=str(agent_request.revision),
            approved=False,
        )

    agent_request.refresh_from_db()
    assert agent_request.status == AgentRequest.PENDING
