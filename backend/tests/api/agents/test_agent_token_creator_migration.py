"""Migration 0152 lets an Agent token keep its row once its creator is gone.
It applies to, and reverses on, a database that holds tokens."""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from api.models import (
    Agent,
    AgentToken,
    CustomUser,
    Organisation,
    OrganisationMember,
    Role,
)
from api.utils.agents import create_agent_with_default_workflow, mint_agent_token

_ACTIONS = ["create", "read", "update", "delete"]


def _migrate(target):
    executor = MigrationExecutor(connection)
    if target is None:
        target = executor.loader.graph.leaf_nodes("api")[0]
    executor.migrate([target])


def _creator_column_is_nullable():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'api_agenttoken' AND column_name = 'created_by_id'"
        )
        return cursor.fetchone()[0] == "YES"


def _token():
    organisation = Organisation.objects.create(
        name="Token creator migration", identity_key="00" * 32
    )
    role = Role.objects.create(
        organisation=organisation,
        name="Token creator migration",
        permissions={
            "permissions": {"Agents": _ACTIONS},
            "agent_permissions": {
                "AgentWorkflows": _ACTIONS,
                "AgentSessions": _ACTIONS,
                "AgentTokens": _ACTIONS,
            },
        },
    )
    user = CustomUser.objects.create_user(
        username="token-creator-migration", email="token-creator@example.com"
    )
    member = OrganisationMember.objects.create(
        organisation=organisation, user=user, role=role
    )
    agent, workflow = create_agent_with_default_workflow(
        organisation=organisation,
        name="Migration agent",
        harness_type=Agent.CODEX,
        created_by=member,
    )
    token, _, _ = mint_agent_token(
        agent=agent, workflow=workflow, name="laptop", created_by=member
    )
    return token, member


@pytest.mark.django_db(transaction=True)
def test_the_token_creator_migration_applies_and_reverses_with_tokens_present():
    token, member = _token()
    try:
        _migrate(("api", "0151_custom_role_agent_permissions"))
        assert not _creator_column_is_nullable()
        assert AgentToken.objects.filter(pk=token.pk, created_by=member).exists()

        _migrate(None)
        assert _creator_column_is_nullable()
        assert AgentToken.objects.filter(pk=token.pk, created_by=member).exists()
    finally:
        _migrate(None)
