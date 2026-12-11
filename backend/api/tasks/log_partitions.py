"""Partitioned log tables need each window's partitions to exist before a
row for it arrives. A recurring job creates them ahead of time.

Expired partitions are not dropped here. That is done by
ee/scripts/cull_log_retention.py, with the retention it is given."""

import logging

from api.tasks.recurring import ensure_recurring_job
from api.utils.partitions import PARTITIONED_GROUPS, ensure_partitions

logger = logging.getLogger(__name__)

MAINTENANCE_JOB_ID = "log-partition-maintenance"
# Windows are created days ahead, so several runs can be missed before a
# write finds none, and the write path then creates its own.
MAINTENANCE_INTERVAL_SECONDS = 6 * 60 * 60


def init_log_partition_maintenance():
    ensure_recurring_job(
        MAINTENANCE_JOB_ID,
        create_upcoming_partitions,
        MAINTENANCE_INTERVAL_SECONDS,
        # Nothing waits on this, so it runs on the maintenance worker.
        queue_name="maintenance",
    )


def create_upcoming_partitions():
    """Create the partitions of the current and coming windows that don't
    exist yet. One group failing doesn't stop the others."""
    for tables in PARTITIONED_GROUPS:
        try:
            created = ensure_partitions(tables)
        except Exception:
            logger.exception(
                "Could not create partitions for %s",
                ", ".join(table.name for table in tables),
            )
            continue
        if created:
            logger.info("Created partitions: %s", ", ".join(created))
