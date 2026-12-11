"""Migration 0150 creates the read log: two partitioned tables with no
foreign keys, their plan-level partitions and the first windows. Migration
0151 points existing log streams at it.

Django can't declare a partitioned table, so the SQL is the migration's own
and the model is unmanaged. Nothing else would notice the two drifting
apart, so one test holds the model to the table."""

import importlib
import re
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from api.models import SecretReadEvent

tables = importlib.import_module("api.migrations.0150_secret_read_events")
streams = importlib.import_module("api.migrations.0151_logstream_secret_reads_source")


def _schema_editor():
    schema_editor = MagicMock()
    schema_editor.quote_name.side_effect = lambda name: f'"{name}"'
    schema_editor.connection.alias = "default"
    return schema_editor


def _executed(schema_editor):
    return [" ".join(call.args[0].split()) for call in schema_editor.execute.call_args_list]


def _create():
    schema_editor = _schema_editor()
    with patch.object(tables, "ensure_partitions") as ensure:
        tables.create_tables(None, schema_editor)
    return _executed(schema_editor), ensure


def test_creates_both_tables_partitioned_by_plan():
    executed, _ = _create()

    roots = [s for s in executed if s.endswith("PARTITION BY LIST (retention_class)")]
    assert [s.split()[5] for s in roots] == ["api_secretreadevent", "api_secretreadset"]


def test_each_plan_gets_a_partition_that_is_split_by_time():
    executed, _ = _create()

    by_plan = [s for s in executed if "PARTITION OF" in s]
    assert len(by_plan) == 6
    assert (
        'CREATE TABLE IF NOT EXISTS "api_secretreadevent_fr" PARTITION OF '
        "\"api_secretreadevent\" FOR VALUES IN ('FR') PARTITION BY RANGE (\"timestamp\")"
    ) in by_plan
    assert (
        'CREATE TABLE IF NOT EXISTS "api_secretreadset_en" PARTITION OF '
        "\"api_secretreadset\" FOR VALUES IN ('EN') PARTITION BY RANGE (\"bucket\")"
    ) in by_plan


def test_the_first_windows_are_created_once_the_tables_exist():
    executed, ensure = _create()

    ensure.assert_called_once_with(tables.SECRET_READ_TABLES, using="default")
    assert len(executed) == 10


def test_there_are_no_foreign_keys_and_no_default_partition():
    # With a foreign key, attaching or dropping a leaf waits on the table it
    # references. With a default partition, a leaf can't be detached without
    # blocking the table.
    executed, _ = _create()

    assert not any("REFERENCES" in s.upper() for s in executed)
    assert not any("DEFAULT;" in s.upper() or s.upper().endswith(" DEFAULT") for s in executed)


def test_every_statement_can_be_repeated():
    executed, _ = _create()

    creates = [s for s in executed if s.startswith("CREATE")]
    assert creates and all("IF NOT EXISTS" in s for s in creates)


def test_the_primary_keys_hold_both_partition_keys():
    # A key on a partitioned table must
    assert 'PRIMARY KEY (environment_id, "timestamp", id, retention_class)' in tables.EVENTS
    assert "PRIMARY KEY (environment_id, digest, bucket, retention_class)" in tables.SETS


def test_reversing_drops_the_tables():
    schema_editor = _schema_editor()

    tables.drop_tables(None, schema_editor)

    assert _executed(schema_editor) == [
        "DROP TABLE IF EXISTS api_secretreadevent CASCADE",
        "DROP TABLE IF EXISTS api_secretreadset CASCADE",
    ]


def test_the_model_has_the_tables_columns():
    declared = re.findall(r'^\s+"?(\w+)"? (?:bigint|text|bytea|integer|timestamptz|inet|varchar)', tables.EVENTS, re.M)

    assert sorted(declared) == sorted(
        field.column for field in SecretReadEvent._meta.concrete_fields
    )
    assert SecretReadEvent._meta.managed is False
    assert SecretReadEvent._meta.db_table == "api_secretreadevent"


def test_the_model_declares_no_database_constraint_or_cascade():
    relations = [f for f in SecretReadEvent._meta.concrete_fields if f.is_relation]

    assert {f.name for f in relations} == {
        "environment",
        "user",
        "service_account",
        "service_account_token",
    }
    for field in relations:
        assert field.db_constraint is False
        # Deleting an actor or an environment must not go looking for reads
        assert field.remote_field.on_delete.__name__ == "DO_NOTHING"
        assert field.remote_field.related_name == "+"


def _stream(sources):
    return SimpleNamespace(sources=list(sources), save=MagicMock())


def _migrate_streams(step, found):
    model = MagicMock()
    model.objects.filter.return_value = found
    apps = MagicMock()
    apps.get_model.return_value = model
    step(apps, None)
    return model


def test_a_stream_that_ships_secret_events_also_ships_reads():
    stream = _stream(["org_audit", "secrets"])

    model = _migrate_streams(streams.add_secret_reads, [stream])

    model.objects.filter.assert_called_once_with(sources__contains=["secrets"])
    assert stream.sources == ["org_audit", "secrets", "secret_reads"]
    stream.save.assert_called_once_with(update_fields=["sources"])


def test_a_stream_that_has_the_source_already_is_left_alone():
    stream = _stream(["secrets", "secret_reads"])

    _migrate_streams(streams.add_secret_reads, [stream])

    assert stream.sources == ["secrets", "secret_reads"]
    stream.save.assert_not_called()


def test_reversing_takes_the_source_off_again():
    stream = _stream(["secrets", "secret_reads"])

    _migrate_streams(streams.remove_secret_reads, [stream])

    assert stream.sources == ["secrets"]
