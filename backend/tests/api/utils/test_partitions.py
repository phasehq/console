"""Partitioned log tables: windows, leaf creation and dropping, expiry."""

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import pytest
from django.db import IntegrityError, ProgrammingError

from api.utils import partitions
from api.utils.partitions import (
    DAY,
    MONTH,
    SECRET_READ_EVENTS,
    SECRET_READ_SETS,
    SECRET_READ_TABLES,
    WEEK,
    Leaf,
)


def _quote(name):
    return f'"{name}"'


def _at(year, month, day, hour=12):
    return datetime(year, month, day, hour, tzinfo=timezone.utc)


@contextmanager
def _host(app_host):
    with patch.object(partitions.settings, "APP_HOST", app_host):
        yield


@contextmanager
def _connection(fetchall=(), in_atomic_block=False, execute=None):
    """A stand-in for the database: records every statement."""
    cursor = MagicMock()
    cursor.fetchall.return_value = list(fetchall)
    if execute:
        cursor.execute.side_effect = execute
    connection = MagicMock(in_atomic_block=in_atomic_block)
    connection.ops.quote_name.side_effect = _quote
    connection.cursor.return_value.__enter__.return_value = cursor
    with patch.object(partitions, "connections", {"default": connection}), patch.object(
        partitions, "transaction"
    ):
        yield cursor


def _statements(cursor):
    return [c.args[0] for c in cursor.execute.call_args_list]


class TestWindows:
    def test_a_day_runs_from_midnight_to_midnight(self):
        assert partitions.window(DAY, date(2026, 12, 11)) == (
            date(2026, 12, 11),
            date(2026, 12, 12),
        )

    def test_a_week_starts_on_monday(self):
        assert partitions.window(WEEK, date(2026, 12, 11)) == (
            date(2026, 12, 7),
            date(2026, 12, 14),
        )
        assert partitions.window(WEEK, date(2026, 12, 7))[0] == date(2026, 12, 7)

    @pytest.mark.parametrize(
        "day, start, end",
        [
            (date(2026, 12, 31), date(2026, 12, 1), date(2027, 1, 1)),
            (date(2028, 2, 29), date(2028, 2, 1), date(2028, 3, 1)),
        ],
    )
    def test_a_month_ends_where_the_next_begins(self, day, start, end):
        assert partitions.window(MONTH, day) == (start, end)

    def test_the_day_is_taken_in_utc(self):
        ist = timezone(timedelta(hours=5, minutes=30))
        late = datetime(2026, 12, 12, 1, 0, tzinfo=ist)
        with _host("cloud"):
            assert partitions.window_of("FR", late)[0] == date(2026, 12, 11)

    def test_on_cloud_the_window_follows_the_plan(self):
        with _host("cloud"):
            assert [partitions.window_kind(c) for c in ("FR", "PR", "EN")] == [
                DAY,
                WEEK,
                MONTH,
            ]

    @pytest.mark.parametrize("app_host", ["self", None])
    def test_self_hosted_uses_months_for_every_plan(self, app_host):
        with _host(app_host):
            assert {partitions.window_kind(c) for c in ("FR", "PR", "EN")} == {MONTH}

    def test_windows_between_covers_a_week_that_spans_two_months(self):
        with _host("cloud"):
            assert partitions.windows_between(
                "EN", date(2026, 11, 30), date(2026, 12, 6)
            ) == [
                (date(2026, 11, 1), date(2026, 12, 1)),
                (date(2026, 12, 1), date(2027, 1, 1)),
            ]


class TestStatements:
    def test_leaf_names_carry_the_class_and_the_window_start(self):
        assert (
            SECRET_READ_EVENTS.leaf_name("FR", date(2026, 12, 11))
            == "api_secretreadevent_fr_20261211"
        )

    def test_the_class_level_is_itself_partitioned_by_time(self):
        assert partitions.class_partition_sql(SECRET_READ_EVENTS, "PR", _quote) == (
            'CREATE TABLE IF NOT EXISTS "api_secretreadevent_pr" '
            'PARTITION OF "api_secretreadevent" FOR VALUES IN (\'PR\') '
            'PARTITION BY RANGE ("timestamp")'
        )

    def test_a_leaf_is_created_on_its_own_and_then_attached(self):
        create, attach = partitions.leaf_sql(
            SECRET_READ_EVENTS, "FR", date(2026, 12, 11), date(2026, 12, 12), _quote
        )
        assert create == (
            'CREATE TABLE "api_secretreadevent_fr_20261211" '
            '(LIKE "api_secretreadevent_fr" INCLUDING DEFAULTS INCLUDING CONSTRAINTS)'
        )
        assert "PARTITION OF" not in create
        assert "IF NOT EXISTS" not in create
        assert attach == (
            'ALTER TABLE "api_secretreadevent_fr" ATTACH PARTITION '
            '"api_secretreadevent_fr_20261211" FOR VALUES '
            "FROM ('2026-12-11 00:00:00+00') TO ('2026-12-12 00:00:00+00')"
        )

    def test_a_date_keyed_table_is_bounded_by_dates(self):
        _, attach = partitions.leaf_sql(
            SECRET_READ_SETS, "FR", date(2026, 12, 11), date(2026, 12, 12), _quote
        )
        assert attach.endswith("FROM ('2026-12-11') TO ('2026-12-12')")


class _PgError(Exception):
    """What psycopg raises, and Django wraps: the SQLSTATE and its details."""

    def __init__(self, pgcode, table_name=None, constraint_name=None):
        super().__init__(pgcode)
        self.pgcode = pgcode
        self.diag = SimpleNamespace(
            table_name=table_name, constraint_name=constraint_name
        )


def _db_error(cls, pgcode, table_name=None, constraint_name=None):
    error = cls("boom")
    error.__cause__ = _PgError(pgcode, table_name, constraint_name)
    return error


class TestMissingPartition:
    @pytest.mark.parametrize(
        "table", ["api_secretreadevent", "api_secretreadevent_fr", "api_secretreadset_en"]
    )
    def test_a_row_with_no_leaf_is_recognised(self, table):
        error = _db_error(IntegrityError, "23514", table)
        assert partitions.is_missing_partition(error, SECRET_READ_TABLES)

    def test_a_check_constraint_shares_the_code_but_is_named(self):
        error = _db_error(IntegrityError, "23514", "api_secretreadevent_fr", "some_check")
        assert not partitions.is_missing_partition(error, SECRET_READ_TABLES)

    def test_another_table_is_not_ours(self):
        error = _db_error(IntegrityError, "23514", "api_secretevent")
        assert not partitions.is_missing_partition(error, SECRET_READ_TABLES)

    def test_another_error_is_not_a_missing_partition(self):
        assert not partitions.is_missing_partition(
            _db_error(IntegrityError, "23505", "api_secretreadevent_fr"),
            SECRET_READ_TABLES,
        )
        assert not partitions.is_missing_partition(ValueError(), SECRET_READ_TABLES)


class TestEnsureLeaves:
    window = ("FR", date(2026, 12, 11), date(2026, 12, 12))

    def test_creates_the_leaf_on_every_table_under_a_lock_and_a_timeout(self):
        with _connection() as cursor:
            created = partitions.ensure_leaves(SECRET_READ_TABLES, *self.window)

        assert created == [
            "api_secretreadevent_fr_20261211",
            "api_secretreadset_fr_20261211",
        ]
        statements = _statements(cursor)
        assert statements[0] == "SET LOCAL lock_timeout = '3s'"
        assert statements[1] == "SELECT pg_advisory_xact_lock(%s)"
        assert sum("ATTACH PARTITION" in s for s in statements) == 2

    def _attached(self, bounds):
        return [
            ("api_secretreadevent_fr_20261211", "api_secretreadevent_fr", bounds, False)
        ]

    def test_a_leaf_that_is_attached_already_is_left_alone(self, caplog):
        bounds = "FOR VALUES FROM ('2026-12-11 00:00:00+00') TO ('2026-12-12 00:00:00+00')"
        with _connection(fetchall=self._attached(bounds)) as cursor:
            created = partitions.ensure_leaves(SECRET_READ_TABLES, *self.window)

        assert created == ["api_secretreadset_fr_20261211"]
        assert not any(
            "api_secretreadevent_fr_20261211" in s for s in _statements(cursor)
        )
        assert "other bounds" not in caplog.text

    def test_a_leaf_of_that_name_with_other_bounds_is_reported(self, caplog):
        month = "FOR VALUES FROM ('2026-12-11 00:00:00+00') TO ('2027-01-11 00:00:00+00')"
        with _connection(fetchall=self._attached(month)):
            partitions.ensure_leaves(SECRET_READ_TABLES, *self.window)

        assert "api_secretreadevent_fr_20261211 exists with other bounds" in caplog.text

    def test_a_window_another_size_of_leaf_covers_creates_nothing(self):
        def execute(statement, *args):
            if "ATTACH PARTITION" in statement:
                raise _db_error(ProgrammingError, "42P17")

        with _connection(execute=execute):
            assert partitions.ensure_leaves(SECRET_READ_TABLES, *self.window) == []

    def test_any_other_failure_is_raised(self):
        def execute(statement, *args):
            if "ATTACH PARTITION" in statement:
                raise _db_error(ProgrammingError, "55P03")

        with _connection(execute=execute), pytest.raises(ProgrammingError):
            partitions.ensure_leaves(SECRET_READ_TABLES, *self.window)


class TestEnsurePartitions:
    def _windows(self, app_host):
        with _host(app_host), patch.object(
            partitions, "ensure_leaves", return_value=[]
        ) as ensure:
            partitions.ensure_partitions(SECRET_READ_TABLES, now=_at(2026, 12, 11))
        return [c.args[1:4] for c in ensure.call_args_list]

    def test_on_cloud_it_creates_the_current_window_and_those_ahead(self):
        windows = self._windows("cloud")

        free = [w[1] for w in windows if w[0] == "FR"]
        assert free == [date(2026, 12, d) for d in (11, 12, 13, 14)]
        assert [w[1] for w in windows if w[0] == "PR"] == [
            date(2026, 12, 7),
            date(2026, 12, 14),
        ]
        assert [w[1] for w in windows if w[0] == "EN"] == [
            date(2026, 12, 1),
            date(2027, 1, 1),
        ]

    def test_self_hosted_creates_this_month_and_the_next_for_each_plan(self):
        windows = self._windows("self")

        assert len(windows) == 6
        assert {w[1] for w in windows} == {date(2026, 12, 1), date(2027, 1, 1)}


class TestLeaves:
    def test_reads_class_and_bounds_from_the_catalog(self):
        rows = [
            (
                "api_secretreadevent_pr_20261207",
                "api_secretreadevent_pr",
                "FOR VALUES FROM ('2026-12-07 00:00:00+00') TO ('2026-12-14 00:00:00+00')",
                False,
            ),
            (
                "api_secretreadevent_fr_20261210",
                "api_secretreadevent_fr",
                "FOR VALUES FROM ('2026-12-10 00:00:00+00') TO ('2026-12-11 00:00:00+00')",
                True,
            ),
        ]
        with _connection(fetchall=rows):
            found = partitions.leaves(SECRET_READ_EVENTS)

        assert [(l.retention_class, l.start, l.end, l.detach_pending) for l in found] == [
            ("FR", date(2026, 12, 10), date(2026, 12, 11), True),
            ("PR", date(2026, 12, 7), date(2026, 12, 14), False),
        ]
        assert found[0].parent == "api_secretreadevent_fr"

    def test_date_bounds_are_read_too(self):
        rows = [
            (
                "api_secretreadset_fr_20261210",
                "api_secretreadset_fr",
                "FOR VALUES FROM ('2026-12-10') TO ('2026-12-11')",
                False,
            )
        ]
        with _connection(fetchall=rows):
            (leaf,) = partitions.leaves(SECRET_READ_SETS)

        assert (leaf.start, leaf.end) == (date(2026, 12, 10), date(2026, 12, 11))

    @pytest.mark.parametrize(
        "bounds",
        [
            "FOR VALUES FROM ('2026-12-10 05:30:00+05:30') TO ('2026-12-11 05:30:00+05:30')",
            "DEFAULT",
            None,
        ],
    )
    def test_a_leaf_whose_bounds_cant_be_read_is_left_out(self, bounds):
        rows = [("api_secretreadevent_fr_x", "api_secretreadevent_fr", bounds, False)]
        with _connection(fetchall=rows):
            assert partitions.leaves(SECRET_READ_EVENTS) == []


class TestDetachedLeaves:
    def test_finds_tables_named_like_a_leaf_that_are_no_partition(self):
        rows = [("api_secretreadevent_fr_20261208",)]
        with _connection(fetchall=rows) as cursor:
            found = partitions.detached_leaves(SECRET_READ_EVENTS)

        assert found == ["api_secretreadevent_fr_20261208"]
        statement, (pattern,) = cursor.execute.call_args.args
        assert "NOT EXISTS (SELECT 1 FROM pg_inherits" in statement
        assert pattern == "^api_secretreadevent_(fr|pr|en)_[0-9]{8}$"

    def test_the_pattern_matches_leaves_only(self):
        import re

        with _connection() as cursor:
            partitions.detached_leaves(SECRET_READ_EVENTS)
        pattern = re.compile(cursor.execute.call_args.args[1][0])

        assert pattern.match("api_secretreadevent_en_20270101")
        for other in (
            "api_secretreadevent",
            "api_secretreadevent_fr",
            "api_secretreadevent_fr_pkey",
            "api_secretreadset_fr_20270101",
            "api_secretreadevent_fr_20270101_pkey",
        ):
            assert not pattern.match(other)

    def test_dropping_one_drops_that_table(self):
        with _connection() as cursor:
            partitions.drop_detached_leaf("api_secretreadevent_fr_20261208")

        assert _statements(cursor) == ['DROP TABLE "api_secretreadevent_fr_20261208"']


def test_retention_classes_are_the_organisation_plans():
    from api.models import Organisation

    assert set(partitions.RETENTION_CLASSES) == {
        code for code, _ in Organisation.PLAN_TIERS
    }


def _leaf(retention_class, start, end, detach_pending=False):
    return Leaf(
        SECRET_READ_EVENTS,
        retention_class,
        SECRET_READ_EVENTS.leaf_name(retention_class, start),
        start,
        end,
        detach_pending,
    )


class TestExpiry:
    now = _at(2026, 12, 11)

    def _expired(self, leaf, retain_days):
        with _host("cloud"):
            return partitions.is_expired(leaf, self.now, retain_days)

    def test_a_free_day_past_its_retention_is_expired(self):
        assert self._expired(_leaf("FR", date(2026, 12, 8), date(2026, 12, 9)), {"FR": 1})

    def test_never_the_current_window_or_the_one_before_it(self):
        today = _leaf("FR", date(2026, 12, 11), date(2026, 12, 12))
        yesterday = _leaf("FR", date(2026, 12, 10), date(2026, 12, 11))
        assert not self._expired(today, {"FR": 0})
        assert not self._expired(yesterday, {"FR": 0})
        assert self._expired(_leaf("FR", date(2026, 12, 9), date(2026, 12, 10)), {"FR": 0})

    def test_the_whole_window_must_be_past_retention(self):
        ended_26_days_ago = _leaf("PR", date(2026, 11, 9), date(2026, 11, 16))
        ended_33_days_ago = _leaf("PR", date(2026, 11, 2), date(2026, 11, 9))
        assert not self._expired(ended_26_days_ago, {"PR": 30})
        assert self._expired(ended_33_days_ago, {"PR": 30})

    @pytest.mark.parametrize("retain_days", [{}, {"EN": None}])
    def test_a_class_with_no_retention_never_expires(self, retain_days):
        ancient = _leaf("EN", date(2020, 1, 1), date(2020, 2, 1))
        assert not self._expired(ancient, retain_days)


class TestDropLeaf:
    leaf = _leaf("FR", date(2026, 12, 8), date(2026, 12, 9))

    def test_detaches_without_blocking_then_drops(self):
        with _connection() as cursor:
            partitions.drop_leaf(self.leaf)

        assert _statements(cursor) == [
            "SET lock_timeout = '30s'",
            'ALTER TABLE "api_secretreadevent_fr" DETACH PARTITION '
            '"api_secretreadevent_fr_20261208" CONCURRENTLY',
            'DROP TABLE "api_secretreadevent_fr_20261208"',
            "RESET lock_timeout",
        ]

    def test_a_detach_begun_by_an_earlier_run_is_finished(self):
        pending = _leaf("FR", date(2026, 12, 8), date(2026, 12, 9), detach_pending=True)
        with _connection() as cursor:
            partitions.drop_leaf(pending)

        assert _statements(cursor)[1].endswith("FINALIZE")

    def test_a_detach_that_times_out_drops_nothing(self):
        def execute(statement, *args):
            if "DETACH PARTITION" in statement:
                raise _db_error(ProgrammingError, "55P03")

        with _connection(execute=execute) as cursor, pytest.raises(ProgrammingError):
            partitions.drop_leaf(self.leaf)

        statements = _statements(cursor)
        assert not any(s.startswith("DROP TABLE") for s in statements)
        assert statements[-1] == "RESET lock_timeout"

    def test_refuses_inside_a_transaction(self):
        with _connection(in_atomic_block=True) as cursor, pytest.raises(RuntimeError):
            partitions.drop_leaf(self.leaf)

        cursor.execute.assert_not_called()
