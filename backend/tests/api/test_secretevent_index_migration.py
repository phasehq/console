"""Migration 0148 drops the secret event indexes that another index already
covers, or that only serve LIKE queries, and leaves the foreign keys and every
index the app queries through in place. It keeps an index when no other valid
index starts with the same column.

Migrations 0153 to 0155 index each Agent column of the secret log where it is
set, each in a concurrent build of its own."""

import importlib
import re
from unittest.mock import MagicMock

import pytest
from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import connection, migrations
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Q

from api.models import (
    Agent,
    App,
    CustomUser,
    Environment,
    Organisation,
    OrganisationMember,
    Role,
    Secret,
    SecretEvent,
)
from api.utils.agents import create_agent_with_default_workflow, mint_agent_token

migration = importlib.import_module(
    "api.migrations.0148_secretevent_drop_redundant_indexes"
)


def _index(table, column, opclass, name, single_column=True, valid=True):
    return (table, column, opclass, name, 8192, single_column, valid)


# Single-column, non-unique indexes as Django creates them: a plain and a
# text_pattern_ops ("_like") index per foreign key, and a _like one on the key.
DJANGO_INDEXES = [
    _index(
        "api_secretevent", "id", "text_pattern_ops", "api_secretevent_id_ed22ddff_like"
    )
] + [
    _index(table, column, opclass, f"{table}_{column}_{digest}{suffix}")
    for table, column, digest in (
        ("api_secretevent", "secret_id", "738a0205"),
        ("api_secretevent", "environment_id", "3bdb60e1"),
        ("api_secretevent", "folder_id", "c999052f"),
        ("api_secretevent", "user_id", "2592fcc2"),
        ("api_secretevent", "service_token_id", "9f7f79ff"),
        ("api_secretevent", "service_account_id", "8d3ea700"),
        ("api_secretevent", "service_account_token_id", "150acaaf"),
        ("api_secretevent_tags", "secretevent_id", "9270341e"),
        ("api_secretevent_tags", "secrettag_id", "f4d7f748"),
    )
    for opclass, suffix in (("text_ops", ""), ("text_pattern_ops", "_like"))
]

# The keys, the composites from 0112 and the tag pair, which stand in for them
COVERING_INDEXES = [
    _index("api_secretevent", "id", "text_ops", "api_secretevent_pkey", False),
    _index(
        "api_secretevent", "secret_id", "text_ops", "secret_event_history_idx", False
    ),
    _index(
        "api_secretevent", "environment_id", "text_ops", "secret_logs_env_idx", False
    ),
    _index(
        "api_secretevent",
        "service_account_token_id",
        "text_ops",
        "sa_token_last_used_idx",
        False,
    ),
    _index(
        "api_secretevent_tags", "id", "int8_ops", "api_secretevent_tags_pkey", False
    ),
    _index(
        "api_secretevent_tags",
        "secretevent_id",
        "text_ops",
        "api_secretevent_tags_secretevent_id_secrettag_id_uniq",
        False,
    ),
]

# Serve deletes of a member, service account, service token, folder or tag.
KEPT = {
    "api_secretevent_folder_id_c999052f",
    "api_secretevent_user_id_2592fcc2",
    "api_secretevent_service_token_id_9f7f79ff",
    "api_secretevent_service_account_id_8d3ea700",
    "api_secretevent_tags_secrettag_id_f4d7f748",
}


def _schema_editor(indexes):
    schema_editor = MagicMock()
    cursor = schema_editor.connection.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = indexes
    schema_editor.quote_name.side_effect = lambda name: f'"{name}"'
    return schema_editor


def _executed(schema_editor):
    return [call.args[0] for call in schema_editor.execute.call_args_list]


def _dropped(schema_editor):
    prefix = 'DROP INDEX CONCURRENTLY IF EXISTS "'
    return {sql[len(prefix) : -1] for sql in _executed(schema_editor)}


def _redundant(*kept):
    return {name for *_, name, _, _, _ in DJANGO_INDEXES} - KEPT - set(kept)


def test_drops_covered_and_pattern_indexes_concurrently():
    schema_editor = _schema_editor(DJANGO_INDEXES + COVERING_INDEXES)

    migration.drop_redundant_indexes(None, schema_editor)

    assert sorted(_executed(schema_editor)) == sorted(
        f'DROP INDEX CONCURRENTLY IF EXISTS "{name}"' for name in _redundant()
    )
    assert len(_executed(schema_editor)) == 14


def test_matches_indexes_by_definition_not_name():
    schema_editor = _schema_editor(
        [
            _index("api_secretevent", "id", "text_pattern_ops", "renamed_by_hand"),
            _index("api_secretevent", "user_id", "text_ops", "also_renamed"),
        ]
        + COVERING_INDEXES
    )

    migration.drop_redundant_indexes(None, schema_editor)

    assert _executed(schema_editor) == [
        'DROP INDEX CONCURRENTLY IF EXISTS "renamed_by_hand"'
    ]


def test_keeps_indexes_whose_covering_index_is_invalid(capsys):
    covering = [
        (
            _index(*index[:4], single_column=False, valid=False)
            if index[3] == "secret_logs_env_idx"
            else index
        )
        for index in COVERING_INDEXES
    ]
    schema_editor = _schema_editor(DJANGO_INDEXES + covering)

    migration.drop_redundant_indexes(None, schema_editor)

    kept = (
        "api_secretevent_environment_id_3bdb60e1",
        "api_secretevent_environment_id_3bdb60e1_like",
    )
    assert _dropped(schema_editor) == _redundant(*kept)
    assert (
        "Keeping api_secretevent_environment_id_3bdb60e1 on api_secretevent: "
        "no other valid index starts with environment_id"
    ) in capsys.readouterr().out


def test_keeps_indexes_whose_covering_index_is_missing():
    covering = [i for i in COVERING_INDEXES if i[3] != "sa_token_last_used_idx"]
    schema_editor = _schema_editor(DJANGO_INDEXES + covering)

    migration.drop_redundant_indexes(None, schema_editor)

    assert _dropped(schema_editor) == _redundant(
        "api_secretevent_service_account_token_id_150acaaf",
        "api_secretevent_service_account_token_id_150acaaf_like",
    )


def test_drops_an_invalid_index_left_by_an_interrupted_run():
    leftover = [
        _index(*index[:4], valid=False) if index[3].endswith("738a0205") else index
        for index in DJANGO_INDEXES
    ]
    schema_editor = _schema_editor(leftover + COVERING_INDEXES)

    migration.drop_redundant_indexes(None, schema_editor)

    assert "api_secretevent_secret_id_738a0205" in _dropped(schema_editor)


def test_only_changes_state_and_runs_outside_a_transaction():
    assert migration.Migration.atomic is False
    state_only, drop = migration.Migration.operations
    assert isinstance(state_only, migrations.SeparateDatabaseAndState)
    assert state_only.database_operations == []
    assert {operation.name for operation in state_only.state_operations} == {
        "secret",
        "environment",
        "service_account_token",
    }
    assert all(
        operation.field.db_index is False for operation in state_only.state_operations
    )
    assert isinstance(drop, migrations.RunPython)


def test_model_matches_the_migrated_state():
    indexed = {
        field.name: field.db_index
        for field in SecretEvent._meta.get_fields()
        if field.is_relation and field.many_to_one
    }
    assert indexed == {
        "secret": False,
        "environment": False,
        "service_account_token": False,
        "folder": True,
        "user": True,
        "service_token": True,
        "service_account": True,
        # Added later; indexed where set, by the partial indexes in Meta.
        "agent": False,
        "agent_token": False,
        "agent_workflow": False,
    }


def test_reverse_restores_the_foreign_key_indexes():
    schema_editor = _schema_editor([])

    migration.restore_foreign_key_indexes(None, schema_editor)

    assert _executed(schema_editor) == [
        f'CREATE INDEX CONCURRENTLY IF NOT EXISTS "{index}" '
        f'ON "api_secretevent" ("{column}")'
        for index, column in migration.FOREIGN_KEY_INDEXES.items()
    ]


# Migration, column and index name of each Agent column's partial index.
AGENT_INDEXES = [
    ("0153_secretevent_agent_idx", "agent", "secret_event_agent_idx"),
    (
        "0154_secretevent_agent_token_idx",
        "agent_token",
        "secret_event_agent_token_idx",
    ),
    (
        "0155_secretevent_agent_workflow_idx",
        "agent_workflow",
        "secret_event_workflow_idx",
    ),
]


@pytest.mark.parametrize("name,field,index_name", AGENT_INDEXES)
def test_each_agent_index_is_built_concurrently_alone_in_its_migration(
    name, field, index_name
):
    agent_migration = importlib.import_module(f"api.migrations.{name}")

    assert agent_migration.Migration.atomic is False
    [operation] = agent_migration.Migration.operations
    assert isinstance(operation, AddIndexConcurrently)
    assert operation.model_name == "secretevent"
    assert operation.index.name == index_name
    assert operation.index.fields == [field]
    assert operation.index.condition == Q(**{f"{field}__isnull": False})
    [declared] = [i for i in SecretEvent._meta.indexes if i.name == index_name]
    assert declared == operation.index


def _index_definitions():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT indexname, indexdef FROM pg_indexes "
            "WHERE tablename = 'api_secretevent'"
        )
        return dict(cursor.fetchall())


@pytest.mark.django_db
def test_the_agent_indexes_hold_only_rows_where_the_column_is_set():
    definitions = _index_definitions()

    for _, field, index_name in AGENT_INDEXES:
        assert definitions[index_name].endswith(
            f"USING btree ({field}_id) WHERE ({field}_id IS NOT NULL)"
        )


def _agent_secret_log(rows):
    """A secret log of ``rows`` events with no Agent and a few from one Agent
    token, with fresh planner statistics."""

    organisation = Organisation.objects.create(
        name="Secret log indexes", identity_key="00" * 32
    )
    actions = ["create", "read", "update", "delete"]
    role = Role.objects.create(
        organisation=organisation,
        name="Secret log indexes",
        permissions={
            "permissions": {"Agents": actions},
            "agent_permissions": {
                "AgentWorkflows": actions,
                "AgentSessions": actions,
                "AgentTokens": actions,
            },
        },
    )
    user = CustomUser.objects.create_user(
        username="secret-log-indexes", email="secret-log-indexes@example.com"
    )
    member = OrganisationMember.objects.create(
        organisation=organisation, user=user, role=role
    )
    agent, workflow = create_agent_with_default_workflow(
        organisation=organisation,
        name="Indexed agent",
        harness_type=Agent.CODEX,
        created_by=member,
    )
    token, _, _ = mint_agent_token(
        agent=agent, workflow=workflow, name="laptop", created_by=member
    )
    app = App.objects.create(
        organisation=organisation,
        name="Indexed app",
        identity_key="00" * 32,
        app_token="00" * 32,
        app_seed="00",
        wrapped_key_share="00",
    )
    environment = Environment.objects.create(
        app=app,
        name="Development",
        env_type="dev",
        identity_key="00" * 32,
        wrapped_seed="00",
        wrapped_salt="00",
    )
    secret = Secret.objects.create(
        environment=environment, key="K", key_digest="d", value="v", comment=""
    )
    event = {
        "secret": secret,
        "environment": environment,
        "key": "",
        "key_digest": "",
        "value": "",
        "comment": "",
    }
    by_agent = {"agent": agent, "agent_token": token, "agent_workflow": workflow}
    SecretEvent.objects.bulk_create(
        [SecretEvent(**event) for _ in range(rows)]
        + [SecretEvent(**event, **by_agent) for _ in range(3)],
        batch_size=5000,
    )
    with connection.cursor() as cursor:
        cursor.execute("ANALYZE api_secretevent")
    return by_agent


@pytest.mark.django_db
def test_emptying_an_agent_column_for_one_row_it_names_uses_the_index():
    by_agent = _agent_secret_log(20000)

    for _, field, index_name in AGENT_INDEXES:
        with connection.cursor() as cursor:
            # Django's SET_NULL step when the row a column names is deleted.
            cursor.execute(
                f"EXPLAIN UPDATE api_secretevent SET {field}_id = NULL "
                f"WHERE {field}_id IN (%s)",
                [str(by_agent[field].pk)],
            )
            plan = "\n".join(row[0] for row in cursor.fetchall())
        assert re.search(rf"Index Scan (using|on) {index_name}\b", plan), plan
        assert "Seq Scan" not in plan, plan


def _migrate(target):
    executor = MigrationExecutor(connection)
    if target is None:
        target = executor.loader.graph.leaf_nodes("api")[0]
    executor.migrate([target])


@pytest.mark.django_db(transaction=True)
def test_the_agent_index_migrations_reverse():
    names = {index_name for _, _, index_name in AGENT_INDEXES}
    try:
        _migrate(("api", "0152_agenttoken_created_by_set_null"))
        assert not names & set(_index_definitions())

        _migrate(None)
        assert names <= set(_index_definitions())
    finally:
        _migrate(None)
