"""The recurring job that creates upcoming log partitions."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from api.tasks import log_partitions as jobs
from api.tasks import recurring


def test_it_is_scheduled_every_six_hours_on_the_maintenance_queue():
    scheduler = MagicMock()
    scheduler.__contains__.return_value = False
    with patch.object(recurring.django_rq, "get_scheduler", return_value=scheduler):
        jobs.init_log_partition_maintenance()

    kwargs = scheduler.schedule.call_args.kwargs
    assert kwargs["id"] == jobs.MAINTENANCE_JOB_ID
    assert kwargs["func"] == jobs.create_upcoming_partitions
    assert kwargs["interval"] == 6 * 60 * 60
    assert kwargs["queue_name"] == "maintenance"
    assert ":" not in jobs.MAINTENANCE_JOB_ID


def test_with_partitioning_off_it_creates_nothing():
    with patch.object(jobs.settings, "SECRET_READ_LOG_PARTITIONING", False), patch.object(
        jobs, "ensure_partitions"
    ) as ensure:
        jobs.create_upcoming_partitions()

    ensure.assert_not_called()


def test_it_creates_partitions_for_every_group():
    groups = (
        (SimpleNamespace(name="events"), SimpleNamespace(name="sets")),
        (SimpleNamespace(name="audit"),),
    )
    with patch.object(jobs, "PARTITIONED_GROUPS", groups), patch.object(
        jobs, "ensure_partitions", return_value=[]
    ) as ensure:
        jobs.create_upcoming_partitions()

    assert [call.args[0] for call in ensure.call_args_list] == list(groups)


def test_one_group_failing_does_not_stop_the_others_and_fails_the_job():
    first = (SimpleNamespace(name="api_secretreadevent"),)
    second = (SimpleNamespace(name="api_auditevent"),)
    with patch.object(jobs, "PARTITIONED_GROUPS", (first, second)), patch.object(
        jobs, "ensure_partitions", side_effect=[RuntimeError("lock timeout"), ["leaf"]]
    ) as ensure, pytest.raises(RuntimeError, match="api_secretreadevent"):
        jobs.create_upcoming_partitions()

    assert ensure.call_count == 2
