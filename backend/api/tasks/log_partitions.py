"""A recurring job that creates the upcoming partitions of the partitioned
log tables."""

import logging

from django.conf import settings

from api.tasks.recurring import ensure_recurring_job
from api.utils.partitions import PARTITIONED_GROUPS, ensure_partitions

logger = logging.getLogger(__name__)

MAINTENANCE_JOB_ID = "log-partition-maintenance"
MAINTENANCE_INTERVAL_SECONDS = 6 * 60 * 60


def init_log_partition_maintenance():
    ensure_recurring_job(
        MAINTENANCE_JOB_ID,
        create_upcoming_partitions,
        MAINTENANCE_INTERVAL_SECONDS,
        queue_name="maintenance",
    )


def create_upcoming_partitions():
    if not settings.SECRET_READ_LOG_PARTITIONING:
        logger.info("SECRET_READ_LOG_PARTITIONING is off: no partitions created")
        return
    failed = []
    for tables in PARTITIONED_GROUPS:
        names = ", ".join(table.name for table in tables)
        try:
            created = ensure_partitions(tables)
        except Exception:
            logger.exception("Could not create partitions for %s", names)
            failed.append(names)
            continue
        if created:
            logger.info("Created partitions: %s", ", ".join(created))
    if failed:
        # So the job is recorded as failed
        raise RuntimeError(f"Could not create partitions for {'; '.join(failed)}")
