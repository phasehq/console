"""An app Connection still covers an environment scheduled for deletion.

Restoring it gives it back to every grant, so a member who gives an Agent the
Connection must reach that environment too. The Agent is not shown it meanwhile.
"""

from datetime import timedelta

import pytest
from django.utils import timezone
from graphql import GraphQLError

from api.models import AgentRequest, AgentWorkflowGrant
from api.utils.agent_app_access import DEFAULT_POLICY, connection_environments
from api.utils.resource_deletion import schedule_environment_deletion
from backend.graphene.agents.mutations import (
    GrantAgentWorkflowMutation,
    SetAgentConnectionPolicyMutation,
)

from .app_secrets import (
    app_connection,
    give_environment,
    grant_app,
    lab,  # noqa: F401
    member,
)
from .custom_connections import agent_client, approve, ask, filed, for_workflow, info


# Writes ask except update, which the rules allow.
UPDATE_ALLOWED = {
    "version": 1,
    "default": "allow",
    "rules": [
        {"class": "create", "effect": "ask"},
        {"class": "delete", "effect": "ask"},
    ],
}


@pytest.fixture
def scene(lab):
    """A Connection covering Development and Production, Production scheduled
    for deletion, and a manager who can reach Development only."""

    lab.connection = app_connection(lab, [lab.dev, lab.prod], name="Orders dev+prod")
    schedule_environment_deletion(lab.prod)
    lab.manager = member(
        lab, "manager-dev", managed_key="manager", app=lab.app, environments=[lab.dev]
    )
    return lab


def _grant(organisation_member, scene):
    return GrantAgentWorkflowMutation.mutate(
        None,
        info(organisation_member),
        workflow_id=scene.workflow.id,
        connection_id=scene.connection.id,
    )


def _allow_and_renew(scene):
    """An allow and a renewal the Agent files for the Connection it holds."""

    client, _ = agent_client(scene)
    for_workflow(client, scene.workflow)
    connection_id = str(scene.connection.id)
    return [
        filed(
            ask(
                client,
                kind="access_change",
                durationSeconds=900,
                action={"version": 1, "connectionId": connection_id, **action},
            )
        )
        for action in (
            {"type": "agent_grant.allow", "allow": {"classes": ["create"]}},
            {"type": "agent_grant.renew"},
        )
    ]


def test_the_agent_is_not_shown_an_environment_pending_deletion(scene):
    covered = connection_environments(scene.connection)

    assert [str(environment.id) for environment in covered] == [str(scene.dev.id)]


def test_granting_needs_access_to_an_environment_pending_deletion(scene):
    with pytest.raises(GraphQLError, match="scheduled for deletion"):
        _grant(scene.manager, scene)

    assert not AgentWorkflowGrant.objects.filter(connection=scene.connection).exists()


def test_approving_a_request_needs_access_to_an_environment_pending_deletion(scene):
    grant_app(
        scene, scene.connection, expires_at=timezone.now() + timedelta(minutes=30)
    )

    for agent_request in _allow_and_renew(scene):
        with pytest.raises(GraphQLError, match="scheduled for deletion"):
            approve(scene, agent_request, info(scene.manager))
        agent_request.refresh_from_db()
        assert agent_request.status == AgentRequest.PENDING


def test_allowing_a_class_needs_access_to_an_environment_pending_deletion(scene):
    with pytest.raises(GraphQLError, match="scheduled for deletion"):
        SetAgentConnectionPolicyMutation.mutate(
            None,
            info(scene.manager),
            connection_id=scene.connection.id,
            policy=UPDATE_ALLOWED,
        )

    scene.connection.refresh_from_db()
    assert scene.connection.policy == DEFAULT_POLICY


def test_a_member_who_reaches_every_environment_may_still_give_access(scene):
    give_environment(scene.manager, scene.prod)

    assert _grant(scene.manager, scene).grant.is_active
    for agent_request in _allow_and_renew(scene):
        approve(scene, agent_request, info(scene.manager))
        agent_request.refresh_from_db()
        assert agent_request.status == AgentRequest.APPROVED
    SetAgentConnectionPolicyMutation.mutate(
        None,
        info(scene.manager),
        connection_id=scene.connection.id,
        policy=UPDATE_ALLOWED,
    )
    scene.connection.refresh_from_db()
    assert scene.connection.policy == UPDATE_ALLOWED
