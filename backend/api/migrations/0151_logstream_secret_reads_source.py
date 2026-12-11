from django.db import migrations

SECRETS = "secrets"
SECRET_READS = "secret_reads"


def add_secret_reads(apps, schema_editor):
    """Reads used to ship from the `secrets` source, one event per secret.
    They are now logged per fetch and ship from `secret_reads`, so a stream
    that was getting them keeps getting them. Its cursor for the new source
    starts where a new stream's would, and the read log is empty until this
    release writes to it, so nothing is skipped or sent twice."""
    LogStream = apps.get_model("api", "LogStream")
    for stream in LogStream.objects.filter(sources__contains=[SECRETS]):
        if SECRET_READS not in stream.sources:
            stream.sources = [*stream.sources, SECRET_READS]
            stream.save(update_fields=["sources"])


def remove_secret_reads(apps, schema_editor):
    LogStream = apps.get_model("api", "LogStream")
    for stream in LogStream.objects.filter(sources__contains=[SECRET_READS]):
        stream.sources = [
            source for source in stream.sources if source != SECRET_READS
        ]
        stream.save(update_fields=["sources"])


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0150_secret_read_events"),
    ]

    operations = [
        migrations.RunPython(add_secret_reads, remove_secret_reads),
    ]
