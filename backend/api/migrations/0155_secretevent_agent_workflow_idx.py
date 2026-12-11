# Concurrent, and alone in its atomic=False migration, as 0136 explains.

from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ('api', '0154_secretevent_agent_token_idx'),
    ]

    operations = [
        AddIndexConcurrently(
            model_name='secretevent',
            index=models.Index(condition=models.Q(('agent_workflow__isnull', False)), fields=['agent_workflow'], name='secret_event_workflow_idx'),
        ),
    ]
