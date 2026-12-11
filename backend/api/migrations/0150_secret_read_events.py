from django.db import migrations, models

from api.utils.partitions import (
    RETENTION_CLASSES,
    SECRET_READ_TABLES,
    class_partition_sql,
    ensure_partitions,
)

# One row per fetch of secrets from one environment. Partitioned by the
# organisation's plan when the fetch happened, then by time, so a window of
# one plan's rows expires by dropping its leaf. No foreign keys: with one,
# attaching or dropping a leaf would wait on the table it references. The
# primary key leads with what the logs page filters on, and holds both
# partition keys, as a key on a partitioned table must.
EVENTS = """
    CREATE TABLE IF NOT EXISTS api_secretreadevent (
        id bigint NOT NULL DEFAULT nextval('api_secretreadevent_id_seq'),
        environment_id text NOT NULL,
        digest bytea NOT NULL,
        secret_count integer NOT NULL,
        user_id text,
        service_account_id text,
        service_account_token_id text,
        "timestamp" timestamptz NOT NULL,
        ip_address inet,
        user_agent text,
        retention_class varchar(2) NOT NULL,
        PRIMARY KEY (environment_id, "timestamp", id, retention_class)
    ) PARTITION BY LIST (retention_class)
"""

# What a fetch returned: the secret ids, sorted, and the version of each in
# the same order. Stored once per environment and UTC day under the digest
# of the pairs, in a leaf with the same bounds as the events that point at
# it, so the two expire together.
SETS = """
    CREATE TABLE IF NOT EXISTS api_secretreadset (
        environment_id text NOT NULL,
        digest bytea NOT NULL,
        bucket date NOT NULL,
        retention_class varchar(2) NOT NULL,
        secret_ids uuid[] NOT NULL,
        versions integer[] NOT NULL,
        PRIMARY KEY (environment_id, digest, bucket, retention_class)
    ) PARTITION BY LIST (retention_class)
"""


def create_tables(apps, schema_editor):
    """Every statement is safe to repeat. The tables are new and empty, so
    nothing here waits on, or holds up, a table in use."""
    quote = schema_editor.quote_name
    schema_editor.execute("CREATE SEQUENCE IF NOT EXISTS api_secretreadevent_id_seq")
    schema_editor.execute(EVENTS)
    schema_editor.execute(
        "ALTER SEQUENCE api_secretreadevent_id_seq OWNED BY api_secretreadevent.id"
    )
    schema_editor.execute(SETS)
    for table in SECRET_READ_TABLES:
        for retention_class in RETENTION_CLASSES:
            schema_editor.execute(class_partition_sql(table, retention_class, quote))
    # The first windows. The worker keeps creating the ones after them.
    ensure_partitions(SECRET_READ_TABLES, using=schema_editor.connection.alias)


def drop_tables(apps, schema_editor):
    # Takes the partitions, and the sequence the id column owns, with it
    schema_editor.execute("DROP TABLE IF EXISTS api_secretreadevent CASCADE")
    schema_editor.execute("DROP TABLE IF EXISTS api_secretreadset CASCADE")


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0149_user_passkey"),
    ]

    operations = [
        # State only: the model is unmanaged, since Django can't declare a
        # partitioned table.
        migrations.CreateModel(
            name="SecretReadEvent",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("digest", models.BinaryField()),
                ("secret_count", models.PositiveIntegerField()),
                ("timestamp", models.DateTimeField()),
                ("ip_address", models.GenericIPAddressField(blank=True, null=True)),
                ("user_agent", models.TextField(blank=True, null=True)),
                ("retention_class", models.CharField(max_length=2)),
            ],
            options={
                "db_table": "api_secretreadevent",
                "managed": False,
            },
        ),
        migrations.RunPython(create_tables, drop_tables),
    ]
