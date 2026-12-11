"""The retention script drops the read log's expired partitions, after its
per-organisation purge of old SecretEvent reads and with the same retention.

Before a partition goes, the reads of organisations that have since moved to
a plan with longer retention are moved out of it."""

from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import pytest

from api.utils.partitions import SECRET_READ_EVENTS, SECRET_READ_SETS, Leaf
from ee.scripts import cull_log_retention as cull

_NOW = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)


def _args(*argv):
    return cull.build_arg_parser().parse_args(list(argv))


def _leaf(table, retention_class, start, end, detach_pending=False):
    return Leaf(
        table,
        retention_class,
        table.leaf_name(retention_class, start),
        start,
        end,
        detach_pending,
    )


def _pair(retention_class, start, end):
    return (
        _leaf(SECRET_READ_EVENTS, retention_class, start, end),
        _leaf(SECRET_READ_SETS, retention_class, start, end),
    )


FREE_OLD = _pair("FR", date(2026, 12, 8), date(2026, 12, 9))
FREE_NOW = _pair("FR", date(2026, 12, 11), date(2026, 12, 12))
PRO_OLD = _pair("PR", date(2026, 8, 3), date(2026, 8, 10))
ENT_OLD = _pair("EN", date(2026, 6, 1), date(2026, 7, 1))


class TestRetention:
    def test_the_defaults_are_unchanged_and_enterprise_is_skipped(self):
        args = _args()

        assert cull.retain_days(args) == {"FR": 1, "PR": 90, "EN": None}
        assert cull.selected_plans(args) == ["FR", "PR"]

    def test_enterprise_is_culled_only_when_given_days(self):
        args = _args("--enterprise-retain-days", "90", "--pro-retain-days", "30")

        assert cull.retain_days(args) == {"FR": 1, "PR": 30, "EN": 90}
        assert cull.selected_plans(args) == ["FR", "PR", "EN"]

    def test_plan_narrows_it(self):
        assert cull.selected_plans(_args("--plan", "free")) == ["FR"]
        assert cull.selected_plans(_args("--plan", "both")) == ["FR", "PR"]
        # Named, but with no retention: still skipped
        assert cull.selected_plans(_args("--plan", "enterprise")) == []

    def test_organisations_of_a_plan_with_no_retention_are_not_selected(self):
        with patch.object(cull, "Organisation") as organisation:
            organisation.FREE_PLAN, organisation.PRO_PLAN = "FR", "PR"
            organisation.ENTERPRISE_PLAN = "EN"
            cull.select_orgs(_args())

        organisation.objects.filter.assert_called_once_with(plan__in=["FR", "PR"])


def _expired(args, events, sets):
    by_table = {SECRET_READ_EVENTS: events, SECRET_READ_SETS: sets}
    with patch.object(cull, "leaves", side_effect=lambda table: by_table[table]), patch(
        "api.utils.partitions.settings.APP_HOST", "cloud"
    ):
        return cull.expired_partitions(args, _NOW)


class TestExpiredPartitions:
    everything = [FREE_OLD, FREE_NOW, PRO_OLD, ENT_OLD]
    events = [pair[0] for pair in everything]
    sets = [pair[1] for pair in everything]

    def test_pairs_each_expired_event_partition_with_its_sets(self):
        assert _expired(_args(), self.events, self.sets) == [FREE_OLD, PRO_OLD]

    def test_enterprise_partitions_go_only_with_enterprise_days(self):
        args = _args("--enterprise-retain-days", "90")

        assert ENT_OLD in _expired(args, self.events, self.sets)

    def test_plan_limits_which_partitions_are_looked_at(self):
        assert _expired(_args("--plan", "pro"), self.events, self.sets) == [PRO_OLD]

    def test_a_half_dropped_window_is_finished(self):
        # An earlier run dropped the events and was stopped before the sets
        pairs = _expired(_args(), [], [FREE_OLD[1]])

        assert pairs == [(None, FREE_OLD[1])]

    def test_a_pending_detach_is_always_picked_up(self):
        pending = _leaf(
            SECRET_READ_EVENTS, "EN", date(2026, 6, 1), date(2026, 7, 1), True
        )

        # Even though Enterprise has no retention in this run
        assert _expired(_args(), [pending], []) == [(pending, None)]


class _Drop:
    def __init__(self, upgraded=None, lock=True, drop_effect=None):
        self.order = MagicMock()
        self.order.upgraded.return_value = upgraded or {}
        self.order.rescue.return_value = 3
        self.order.drop.side_effect = drop_effect
        self.lock = lock

    def __call__(self, pairs, args=None):
        with patch.object(cull, "try_drop_lock", return_value=self.lock), patch.object(
            cull, "release_drop_lock"
        ) as self.release, patch.object(
            cull, "upgraded_reads", self.order.upgraded
        ), patch.object(
            cull, "rescue_upgraded_reads", self.order.rescue
        ), patch.object(
            cull, "drop_leaf", self.order.drop
        ):
            cull.drop_partitions(pairs, args or _args())
        return self

    def dropped(self):
        return [c.args[0] for c in self.order.drop.call_args_list]


class TestDropPartitions:
    def test_events_are_dropped_before_their_sets(self):
        # An event may never outlive the set it points at
        run = _Drop()([FREE_OLD, PRO_OLD])

        assert run.dropped() == [*FREE_OLD, *PRO_OLD]
        run.release.assert_called_once()

    def test_upgraded_organisations_reads_are_moved_out_first(self):
        upgraded = {"PR": {"env-1": 3}}
        run = _Drop(upgraded=upgraded)([FREE_OLD])

        retain = {"FR": 1, "PR": 90, "EN": None}
        assert run.order.mock_calls == [
            call.upgraded(FREE_OLD[0], retain),
            call.rescue(FREE_OLD[0], upgraded, retain),
            call.drop(FREE_OLD[0]),
            call.drop(FREE_OLD[1]),
        ]

    def test_nothing_to_move_moves_nothing(self):
        run = _Drop()([FREE_OLD])

        run.order.rescue.assert_not_called()

    def test_a_partition_already_being_detached_is_not_read_again(self):
        # Its rows are no longer visible through the table
        pending = _leaf(
            SECRET_READ_EVENTS, "FR", date(2026, 12, 8), date(2026, 12, 9), True
        )
        run = _Drop()([(pending, None)])

        run.order.upgraded.assert_not_called()
        assert run.dropped() == [pending]

    def test_a_failure_leaves_that_window_and_carries_on(self, capsys):
        # A detach that timed out behind a long-running reader, for instance
        def drop(leaf):
            if leaf is FREE_OLD[0]:
                raise RuntimeError("canceling statement due to lock timeout")

        run = _Drop(drop_effect=drop)([FREE_OLD, PRO_OLD])

        # Not the sets of the window whose events are still there
        assert run.dropped() == [FREE_OLD[0], *PRO_OLD]
        assert "FAILED on api_secretreadevent_fr_20261208" in capsys.readouterr().err
        run.release.assert_called_once()

    def test_a_failed_move_drops_nothing_of_that_window(self):
        run = _Drop(upgraded={"PR": {"env-1": 3}})
        run.order.rescue.side_effect = RuntimeError("no partition")
        run([FREE_OLD])

        assert run.dropped() == []

    def test_another_run_holding_the_lock_is_left_to_it(self):
        run = _Drop(lock=False)([FREE_OLD])

        assert run.dropped() == []
        run.release.assert_not_called()


class TestCullPartitions:
    def _cull(self, *argv, pairs=(FREE_OLD,)):
        with patch.object(
            cull, "expired_partitions", return_value=list(pairs)
        ) as expired, patch.object(cull, "report_partitions") as report, patch.object(
            cull, "drop_partitions"
        ) as drop:
            cull.cull_partitions(_args(*argv))
        return expired, report, drop

    def test_without_apply_it_only_reports(self):
        _, report, drop = self._cull()

        report.assert_called_once()
        drop.assert_not_called()

    def test_with_apply_it_drops_what_it_reported(self):
        _, report, drop = self._cull("--apply")

        assert drop.call_args.args[0] == report.call_args.args[0] == [FREE_OLD]

    def test_one_organisation_is_not_a_reason_to_drop_a_partition(self):
        # A partition holds every organisation on its plan
        expired, _, drop = self._cull("--apply", "--org-id", "org-1")

        expired.assert_not_called()
        drop.assert_not_called()

    def test_nothing_expired_takes_no_lock(self):
        _, _, drop = self._cull("--apply", pairs=())

        drop.assert_not_called()


def test_the_report_says_what_would_be_moved(capsys):
    upgraded = {"PR": {"env-1": 3, "env-2": 4}}
    with patch.object(cull, "_size", return_value=(1200, 5 * 1024**2)), patch.object(
        cull, "upgraded_reads", return_value=upgraded
    ):
        cull.report_partitions([FREE_OLD], _args())

    out = capsys.readouterr().out
    assert "api_secretreadevent_fr_20261208" in out
    assert "~1,200 rows" in out
    assert "7 read(s) of 2 environment(s) now on Pro would be moved there first" in out


@pytest.mark.parametrize("apply", [False, True])
def test_partitions_are_culled_even_when_no_organisation_matches(apply):
    argv = ["cull_log_retention.py"] + (["--apply"] if apply else [])
    with patch.object(cull.sys, "argv", argv), patch.object(
        cull.settings, "APP_HOST", "cloud"
    ), patch.object(cull, "select_orgs", return_value=[]), patch.object(
        cull, "apply_purge"
    ) as purge, patch.object(
        cull, "cull_partitions"
    ) as partitions:
        assert cull.main() == 0

    purge.assert_not_called()
    partitions.assert_called_once()
    assert partitions.call_args.args[0].apply is apply


def test_it_still_refuses_to_run_off_cloud():
    with patch.object(cull.sys, "argv", ["cull_log_retention.py", "--apply"]), patch.object(
        cull.settings, "APP_HOST", "self"
    ), patch.object(cull, "cull_partitions") as partitions:
        assert cull.main() == 2

    partitions.assert_not_called()
