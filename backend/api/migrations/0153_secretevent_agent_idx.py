# Concurrent, and alone in its atomic=False migration, as 0136 explains.

from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ('api', '0152_agenttoken_created_by_set_null'),
    ]

    operations = [
        AddIndexConcurrently(
            model_name='secretevent',
            index=models.Index(condition=models.Q(('agent__isnull', False)), fields=['agent'], name='secret_event_agent_idx'),
        ),
    ]
