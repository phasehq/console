"""The read log: one event per fetch, and the per-secret fallback."""

import hashlib
from contextlib import ExitStack, contextmanager
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.db import IntegrityError

from api.utils import secret_read_log as srl
from api.utils.partitions import SECRET_READ_EVENTS, SECRET_READ_TABLES, Leaf

_NOW = datetime(2026, 12, 11, 10, 30, 0, 123456, tzinfo=timezone.utc)

ENV = "5c0f4a0e-6a57-4f0b-9c39-0d1c5a0b7a11"
OTHER_ENV = "9a1d2b3c-4d5e-4f60-8a7b-1c2d3e4f5a6b"
S1 = "1b9d6bcd-bbfd-4b2d-9b5d-ab8dfbbd4bed"
S2 = "6ec0bd7f-11c0-43da-975e-2a8ad9ebae0b"
S3 = "9c858901-8a57-4791-81fe-4c455b099bc9"


def _secret(secret_id, version=1, environment_id=ENV):
    return SimpleNamespace(id=secret_id, version=version, environment_id=environment_id)


class TestReadSet:
    def test_the_digest_is_sha256_over_sorted_id_version_lines(self):
        ids, versions, digest = srl.read_set([_secret(S2, 1), _secret(S1, 3)])

        assert ids == [S1, S2]
        assert versions == [3, 1]
        assert digest == hashlib.sha256(f"{S1}:3\n{S2}:1".encode()).digest()

    def test_order_and_repeats_do_not_change_it(self):
        once = srl.read_set([_secret(S1, 3), _secret(S2, 1)])
        again = srl.read_set([_secret(S2, 1), _secret(S1, 3), _secret(S2, 1)])

        assert once == again

    def test_a_new_version_is_a_different_set(self):
        assert srl.read_set([_secret(S1, 3)])[2] != srl.read_set([_secret(S1, 4)])[2]


class TestEventRef:
    event = SimpleNamespace(id=42, timestamp=_NOW)

    def test_round_trips_to_the_microsecond(self):
        ref = srl.event_ref(self.event)

        assert ref.startswith("re-") and ref.endswith("-42")
        assert srl.parse_event_ref(ref) == (_NOW, 42)

    @pytest.mark.parametrize(
        "ref",
        [
            "",
            None,
            "nope",
            "re-x-1",
            "xx-1-1",
            "re-1",
            S1,
            "re-1-2-3",
            "re-9223372036854775807000000-1",
            "re-99999999999999999999999-1",
        ],
    )
    def test_anything_else_is_refused(self, ref):
        assert srl.parse_event_ref(ref) is None


class _Transaction:
    """Runs on_commit callbacks when an atomic block ends without an error."""

    def __init__(self):
        self.pending = []

    @contextmanager
    def atomic(self, *args, **kwargs):
        self.pending = []
        yield
        for callback in self.pending:
            callback()

    def on_commit(self, callback):
        self.pending.append(callback)


class _Log:
    """Runs log_secret_read with the database stood in for. `plan` is what
    the environment lookup returns; `create` can be made to fail."""

    def __init__(self, plan="FR", partitioning=True, in_atomic_block=False):
        self.partitioning = partitioning
        self.plan = plan
        self.in_atomic_block = in_atomic_block
        self.cursor = MagicMock()
        self.cursor.fetchone.side_effect = lambda: (self.plan,) if self.plan else None

    def __call__(self, secrets, **kwargs):
        connection = MagicMock(in_atomic_block=self.in_atomic_block)
        connection.cursor.return_value.__enter__.return_value = self.cursor
        with ExitStack() as stack:
            stack.enter_context(patch.object(srl, "connection", connection))
            stack.enter_context(patch.object(srl, "transaction", _Transaction()))
            stack.enter_context(patch.object(srl, "_create_failed", self.create_failed))
            stack.enter_context(patch.object(srl, "_failure_logged_at", None))
            stack.enter_context(
                patch.object(srl.timezone, "now", return_value=_NOW)
            )
            stack.enter_context(
                patch.object(
                    srl.settings, "SECRET_READ_LOG_PARTITIONING", self.partitioning
                )
            )
            stack.enter_context(patch.object(srl, "_stored_sets", self.stored))
            self.events = stack.enter_context(patch.object(srl, "SecretReadEvent"))
            self.per_secret = stack.enter_context(
                patch.object(srl, "log_secret_events_bulk")
            )
            self.ensure = stack.enter_context(
                patch.object(
                    srl,
                    "ensure_leaves",
                    return_value=["leaf"],
                    side_effect=self.ensure_effect,
                )
            )
            self.events.objects.create.side_effect = self.create_effect
            self.per_secret.side_effect = self.per_secret_effect
            try:
                srl.log_secret_read(secrets, **kwargs)
            finally:
                self.ensure_calls += self.ensure.call_count
        return self

    stored = None
    create_failed = None
    create_effect = None
    ensure_effect = None
    ensure_calls = 0
    per_secret_effect = None

    def created(self):
        return [c.kwargs for c in self.events.objects.create.call_args_list]

    def set_inserts(self):
        return [
            c.args[1]
            for c in self.cursor.execute.call_args_list
            if c.args[0].startswith("INSERT INTO api_secretreadset")
        ]


def _log(**options):
    log = _Log(**options)
    log.stored = srl.OrderedDict()
    log.create_failed = {}
    return log


def _missing_partition():
    error = IntegrityError("no partition")
    cause = Exception("23514")
    cause.pgcode = "23514"
    cause.diag = SimpleNamespace(
        table_name="api_secretreadevent_fr", constraint_name=None
    )
    error.__cause__ = cause
    return error


class TestLogSecretRead:
    def test_one_event_for_the_whole_fetch(self):
        member = SimpleNamespace(id="member-1")
        log = _log()(
            [_secret(S1, 3), _secret(S2, 1), _secret(S3, 7)],
            user=member,
            ip_address="10.0.0.1",
            user_agent="phase-cli",
        )

        (event,) = log.created()
        assert event["environment_id"] == ENV
        assert event["secret_count"] == 3
        assert event["timestamp"] == _NOW
        assert event["retention_class"] == "FR"
        assert (event["user_id"], event["service_account_id"]) == ("member-1", None)
        assert (event["ip_address"], event["user_agent"]) == ("10.0.0.1", "phase-cli")
        (stored,) = log.set_inserts()
        assert stored[:4] == [ENV, event["digest"], date(2026, 12, 11), "FR"]
        assert stored[4:] == [[S1, S2, S3], [3, 1, 7]]
        log.per_secret.assert_not_called()

    def test_a_service_account_token_names_its_account(self):
        token = SimpleNamespace(id="token-1", service_account_id="account-1")
        log = _log()([_secret(S1)], service_account_token=token)

        (event,) = log.created()
        assert event["service_account_id"] == "account-1"
        assert event["service_account_token_id"] == "token-1"
        assert event["user_id"] is None

    def test_a_secret_sent_twice_counts_once(self):
        log = _log()([_secret(S1), _secret(S2), _secret(S1)])

        assert log.created()[0]["secret_count"] == 2

    def test_one_event_per_environment(self):
        log = _log()(
            [_secret(S1), _secret(S2, environment_id=OTHER_ENV), _secret(S3)]
        )

        events = {e["environment_id"]: e["secret_count"] for e in log.created()}
        assert events == {ENV: 2, OTHER_ENV: 1}
        assert {e["timestamp"] for e in log.created()} == {_NOW}

    def test_the_plan_at_the_time_is_the_retention_class(self):
        assert _log(plan="EN")([_secret(S1)]).created()[0]["retention_class"] == "EN"

    def test_the_environment_row_is_locked_like_a_foreign_key_would(self):
        log = _log()([_secret(S1)])

        lookup = log.cursor.execute.call_args_list[0].args
        assert lookup[0].endswith("FOR KEY SHARE OF e")
        assert lookup[1] == [ENV]

    def test_an_environment_deleted_meanwhile_is_left_to_the_fallback(self):
        log = _log(plan=None)([_secret(S1)])

        assert log.created() == []
        assert log.set_inserts() == []
        log.per_secret.assert_called_once()

    def test_no_secrets_log_nothing(self):
        log = _log()([])

        log.cursor.execute.assert_not_called()
        log.per_secret.assert_not_called()

    def test_the_same_list_again_is_one_insert_not_two(self):
        log = _log()
        log([_secret(S1), _secret(S2)])
        log([_secret(S2), _secret(S1)])

        assert len(log.set_inserts()) == 1
        assert len(log.stored) == 1

    def test_a_set_is_only_remembered_once_its_write_succeeded(self):
        log = _log()
        log.create_effect = RuntimeError("database gone")
        log([_secret(S1)])

        assert len(log.stored) == 0

    def test_a_set_is_remembered_when_the_transaction_commits(self):
        registered = []
        fake = _Transaction()
        fake.on_commit = registered.append
        with patch.object(srl, "connection") as connection, patch.object(
            srl, "transaction", fake
        ), patch.object(srl, "SecretReadEvent"), patch.object(
            srl, "_stored_sets", srl.OrderedDict()
        ) as stored:
            cursor = connection.cursor.return_value.__enter__.return_value
            cursor.fetchone.return_value = ("FR",)
            srl._write(ENV, [_secret(S1)], {}, _NOW, {})

            assert len(stored) == 0
            registered[0]()
            assert len(stored) == 1

    def test_the_memory_of_stored_sets_is_bounded(self):
        with patch.object(srl, "_STORED_SETS_MAX", 2), patch.object(
            srl, "_stored_sets", srl.OrderedDict()
        ) as stored:
            for key in ("a", "b", "c"):
                srl._remember(key)

        assert list(stored) == ["b", "c"]


class TestFallback:
    def test_with_partitioning_off_reads_are_logged_per_secret_as_before(self):
        secrets = [_secret(S1), _secret(S2, environment_id=OTHER_ENV)]
        token = SimpleNamespace(id="token-1", service_account_id="account-1")
        log = _log(partitioning=False)(
            secrets, service_account_token=token, ip_address="10.0.0.1"
        )

        log.per_secret.assert_called_once_with(
            secrets, "R", None, token, "10.0.0.1", None
        )
        # Nothing touches the read log, and no partition is created
        log.cursor.execute.assert_not_called()
        log.events.objects.create.assert_not_called()
        log.ensure.assert_not_called()

    def test_the_fallback_logs_per_secret_as_before(self):
        secrets = [_secret(S1), _secret(S2)]
        token = SimpleNamespace(id="token-1", service_account_id="account-1")
        log = _log()
        log.create_effect = RuntimeError("lock timeout")
        log(secrets, service_account_token=token, ip_address="10.0.0.1")

        log.per_secret.assert_called_once_with(
            secrets, "R", None, token, "10.0.0.1", None
        )

    def test_an_id_that_is_not_a_uuid_logs_per_secret(self):
        odd = _secret("not-a-uuid")
        log = _log()([odd, _secret(S1)])

        assert log.per_secret.call_args.args[0] == [odd, _secret(S1)]
        assert log.created() == []

    @pytest.mark.parametrize("value", [S1.upper(), "{" + S1 + "}", S1.replace("-", "")])
    def test_only_the_canonical_form_counts(self, value):
        assert not srl._is_canonical_uuid(value)
        assert srl._is_canonical_uuid(S1)

    def test_a_failed_write_logs_that_environment_per_secret(self):
        ours, theirs = _secret(S1), _secret(S2, environment_id=OTHER_ENV)
        log = _log()

        def create(**fields):
            if fields["environment_id"] == ENV:
                raise RuntimeError("lock timeout")

        log.create_effect = create
        log([ours, theirs])

        log.per_secret.assert_called_once()
        assert log.per_secret.call_args.args[0] == [ours]
        assert [e["environment_id"] for e in log.created()] == [ENV, OTHER_ENV]

    def test_a_failed_fallback_fails_the_request(self):
        log = _log()
        log.create_effect = RuntimeError("lock timeout")
        log.per_secret_effect = RuntimeError("no database")

        with pytest.raises(RuntimeError, match="no database"):
            log([_secret(S1)])


class TestMissingPartition:
    def test_the_leaf_is_created_and_the_write_tried_once_more(self):
        log = _log()
        attempts = iter([_missing_partition(), None])

        def create(**fields):
            error = next(attempts)
            if error:
                raise error

        log.create_effect = create
        log([_secret(S1)])

        log.ensure.assert_called_once_with(
            SECRET_READ_TABLES, "FR", date(2026, 12, 1), date(2027, 1, 1)
        )
        assert len(log.created()) == 2
        log.per_secret.assert_not_called()

    def test_a_second_failure_falls_back(self):
        log = _log()
        log.create_effect = lambda **fields: (_ for _ in ()).throw(_missing_partition())
        log([_secret(S1)])

        log.ensure.assert_called_once()
        assert len(log.created()) == 2
        log.per_secret.assert_called_once()

    def test_no_partition_is_created_inside_a_callers_transaction(self):
        log = _log(in_atomic_block=True)
        log.create_effect = lambda **fields: (_ for _ in ()).throw(_missing_partition())
        log([_secret(S1)])

        log.ensure.assert_not_called()
        log.per_secret.assert_called_once()

    def test_a_failed_creation_is_not_retried_at_once(self):
        log = _log()
        log.create_effect = lambda **fields: (_ for _ in ()).throw(_missing_partition())
        log.ensure_effect = RuntimeError("permission denied")
        log([_secret(S1)])
        log([_secret(S1)])

        assert log.ensure_calls == 1
        assert log.per_secret.call_count == 1

    def test_another_integrity_error_creates_nothing(self):
        log = _log()
        log.create_effect = lambda **fields: (_ for _ in ()).throw(IntegrityError("x"))
        log([_secret(S1)])

        log.ensure.assert_not_called()
        log.per_secret.assert_called_once()


def _cursor(rowcounts=(), fetchall=()):
    cursor = MagicMock()
    counts = iter(rowcounts)

    def execute(statement, params=None):
        if statement.startswith(("DELETE FROM api_secretreadevent", "UPDATE")):
            cursor.rowcount = next(counts)

    cursor.execute.side_effect = execute
    cursor.fetchall.return_value = list(fetchall)
    connection = MagicMock()
    connection.ops.quote_name.side_effect = lambda name: f'"{name}"'
    connection.cursor.return_value.__enter__.return_value = cursor
    return cursor, connection


def _statements(cursor, prefix):
    return [c for c in cursor.execute.call_args_list if c.args[0].startswith(prefix)]


class _DeleteCursor:
    """`batch_ends` are what the batch-end lookups return, in turn."""

    def __init__(self, batch_ends, rowcounts):
        self.cursor = MagicMock()
        self.cursor.fetchone.side_effect = [
            (end,) if end is not None else None for end in batch_ends
        ]
        counts = iter(rowcounts)

        def execute(statement, params=None):
            if statement.startswith("DELETE FROM api_secretreadevent"):
                self.cursor.rowcount = next(counts)

        self.cursor.execute.side_effect = execute
        self.connection = MagicMock()
        self.connection.cursor.return_value.__enter__.return_value = self.cursor

    def calls(self, prefix):
        return [
            c.args
            for c in self.cursor.execute.call_args_list
            if c.args[0].startswith(prefix)
        ]


class TestDeleteEnvironmentReadLogs:
    first_end = _NOW - timedelta(days=3)

    def test_each_batch_is_bounded_by_the_timestamp_it_ends_at(self):
        db = _DeleteCursor(batch_ends=[self.first_end, None], rowcounts=[2, 1])
        with patch.object(srl, "connection", db.connection):
            result = srl.delete_environment_read_logs(ENV, batch_size=2)

        assert result == (3, True)
        lookups = db.calls('SELECT "timestamp"')
        assert lookups[0][1] == [ENV, 1]
        deletes = db.calls("DELETE FROM api_secretreadevent")
        assert deletes[0][0].endswith('WHERE environment_id = %s AND "timestamp" <= %s')
        assert deletes[0][1] == [ENV, self.first_end]
        assert deletes[1][1] == [ENV]

    def test_the_sets_go_last(self):
        db = _DeleteCursor(batch_ends=[None], rowcounts=[1])
        with patch.object(srl, "connection", db.connection):
            srl.delete_environment_read_logs(ENV)

        last = db.cursor.execute.call_args_list[-1].args
        assert last[0] == "DELETE FROM api_secretreadset WHERE environment_id = %s"
        assert last[1] == [ENV]

    def test_with_a_cutoff_only_older_reads_and_earlier_days_sets_go(self):
        cutoff = _NOW - timedelta(days=30)
        db = _DeleteCursor(batch_ends=[None], rowcounts=[4])
        with patch.object(srl, "connection", db.connection):
            result = srl.delete_environment_read_logs(ENV, before=cutoff)

        assert result == (4, True)
        (lookup,) = db.calls('SELECT "timestamp"')
        assert 'AND "timestamp" < %s' in lookup[0]
        assert lookup[1] == [ENV, cutoff, srl.DELETE_BATCH_SIZE - 1]
        (delete,) = db.calls("DELETE FROM api_secretreadevent")
        assert delete[1] == [ENV, cutoff]
        (sets,) = db.calls("DELETE FROM api_secretreadset")
        assert sets[0].endswith("AND bucket < %s")
        assert sets[1] == [ENV, date(2026, 11, 11)]

    def test_stops_at_the_deadline_with_the_sets_still_there(self):
        db = _DeleteCursor(batch_ends=[self.first_end, self.first_end], rowcounts=[2, 2])
        with patch.object(srl, "connection", db.connection), patch.object(
            srl.time, "monotonic", side_effect=[0, 100]
        ):
            result = srl.delete_environment_read_logs(ENV, batch_size=2, deadline=50)

        assert result == (2, False)
        assert db.calls("DELETE FROM api_secretreadset") == []


class TestKeepsLonger:
    retain = {"FR": 1, "PR": 30, "EN": None}

    @pytest.mark.parametrize(
        "plan, retention_class, longer",
        [
            ("PR", "FR", True),
            ("EN", "FR", True),
            ("EN", "PR", True),
            ("FR", "PR", False),
            ("PR", "EN", False),
            ("PR", "PR", False),
            ("ZZ", "FR", False),
        ],
    )
    def test_compares_the_two_plans_retention(self, plan, retention_class, longer):
        assert srl.keeps_longer(plan, retention_class, self.retain) is longer

    def test_two_plans_with_set_days_compare_by_days(self):
        assert srl.keeps_longer("EN", "PR", {"PR": 30, "EN": 90})
        assert not srl.keeps_longer("EN", "PR", {"PR": 90, "EN": 90})


def _event_leaf(retention_class, start, end):
    return Leaf(
        SECRET_READ_EVENTS,
        retention_class,
        SECRET_READ_EVENTS.leaf_name(retention_class, start),
        start,
        end,
    )


class TestPlanChanges:
    retain = {"FR": 1, "PR": 30, "EN": None}
    free_day = _event_leaf("FR", date(2026, 12, 8), date(2026, 12, 9))

    def test_finds_the_reads_of_organisations_now_on_a_longer_plan(self):
        rows = [("PR", "env-up", 7), ("EN", "env-ent", 2), ("ZZ", "env-odd", 1)]
        cursor, connection = _cursor(fetchall=rows)
        with patch.object(srl, "connection", connection):
            found = srl.upgraded_reads(self.free_day, self.retain)

        assert found == {"PR": {"env-up": 7}, "EN": {"env-ent": 2}}
        statement, params = cursor.execute.call_args.args
        assert '"api_secretreadevent_fr_20261208"' in statement
        assert params == ["FR"]

    def test_a_downgrade_moves_nothing(self):
        pro_week = _event_leaf("PR", date(2026, 11, 2), date(2026, 11, 9))
        cursor, connection = _cursor(fetchall=[("FR", "env-down", 5)])
        with patch.object(srl, "connection", connection):
            assert srl.upgraded_reads(pro_week, self.retain) == {}

    def _rescue(self, leaf, upgraded, rowcounts):
        cursor, connection = _cursor(rowcounts=rowcounts)
        with patch.object(srl, "connection", connection), patch.object(
            srl, "transaction"
        ), patch.object(srl, "ensure_leaves") as ensure, patch(
            "api.utils.partitions.settings.APP_HOST", "cloud"
        ):
            moved = srl.rescue_upgraded_reads(
                leaf, upgraded, self.retain, now=_NOW
            )
        return moved, cursor, ensure

    def test_moves_the_sets_and_then_the_events_to_the_new_plan(self):
        moved, cursor, ensure = self._rescue(
            self.free_day, {"PR": {"env-up": 7}}, rowcounts=[7]
        )

        assert moved == 7
        ensure.assert_called_once_with(
            SECRET_READ_TABLES, "PR", date(2026, 12, 7), date(2026, 12, 14)
        )
        sets, events = cursor.execute.call_args_list
        assert sets.args[0].startswith("INSERT INTO api_secretreadset")
        assert sets.args[0].endswith("ON CONFLICT DO NOTHING")
        assert sets.args[1] == [
            "PR",
            "FR",
            date(2026, 12, 8),
            date(2026, 12, 9),
            ["env-up"],
        ]
        assert events.args[0].startswith(
            "UPDATE api_secretreadevent SET retention_class = %s"
        )
        assert events.args[1] == [
            "PR",
            "FR",
            "2026-12-08 00:00:00+00",
            "2026-12-09 00:00:00+00",
            ["env-up"],
        ]

    def test_a_week_that_spans_two_months_moves_in_two_steps(self):
        pro_week = _event_leaf("PR", date(2026, 10, 26), date(2026, 11, 2))
        moved, cursor, ensure = self._rescue(
            pro_week, {"EN": {"env-ent": 5}}, rowcounts=[3, 2]
        )

        assert moved == 5
        assert [c.args[1:] for c in ensure.call_args_list] == [
            ("EN", date(2026, 10, 1), date(2026, 11, 1)),
            ("EN", date(2026, 11, 1), date(2026, 12, 1)),
        ]
        updates = _statements(cursor, "UPDATE")
        assert [u.args[1][2:4] for u in updates] == [
            ["2026-10-26 00:00:00+00", "2026-11-01 00:00:00+00"],
            ["2026-11-01 00:00:00+00", "2026-11-02 00:00:00+00"],
        ]

    def test_reads_too_old_for_the_new_plan_as_well_stay_put(self):
        old_day = _event_leaf("FR", date(2026, 10, 5), date(2026, 10, 6))
        moved, cursor, ensure = self._rescue(old_day, {"PR": {"env-up": 4}}, [])

        assert moved == 0
        ensure.assert_not_called()
        cursor.execute.assert_not_called()


class TestReadSets:
    def _event(self, digest, when, retention_class="FR", environment_id=ENV):
        return SimpleNamespace(
            environment_id=environment_id,
            digest=digest,
            timestamp=when,
            retention_class=retention_class,
        )

    def test_one_statement_per_partition(self):
        yesterday = _NOW - timedelta(days=1)
        events = [
            self._event(memoryview(b"\x01"), _NOW),
            self._event(b"\x02", _NOW),
            self._event(b"\x03", yesterday, "PR"),
        ]
        cursor, connection = _cursor()
        cursor.fetchall.side_effect = [
            [(ENV, memoryview(b"\x01"), [S1], [3])],
            [],
        ]
        with patch.object(srl, "connection", connection):
            found = srl.read_sets(events)

        calls = {c.args[1][0]: c.args[1] for c in cursor.execute.call_args_list}
        assert sorted(calls) == ["FR", "PR"]
        assert calls["FR"][1] == date(2026, 12, 11)
        assert sorted(calls["FR"][2]) == [(ENV, b"\x01"), (ENV, b"\x02")]
        assert calls["PR"][1:] == [date(2026, 12, 10), ((ENV, b"\x03"),)]
        assert found == {(ENV, b"\x01", date(2026, 12, 11), "FR"): ([S1], [3])}
        assert srl.set_key(events[2]) not in found

    def test_many_keys_are_looked_up_in_chunks(self):
        events = [self._event(bytes([n]), _NOW) for n in range(5)]
        cursor, connection = _cursor()
        with patch.object(srl, "connection", connection), patch.object(
            srl, "READ_SETS_CHUNK", 2
        ):
            srl.read_sets(events)

        assert [len(c.args[1][2]) for c in cursor.execute.call_args_list] == [2, 2, 1]

    def test_no_events_run_no_query(self):
        cursor, connection = _cursor()
        with patch.object(srl, "connection", connection):
            assert srl.read_sets([]) == {}

        cursor.execute.assert_not_called()


class TestPageAfter:
    last = _NOW.replace(microsecond=442865)

    def test_after_a_fetch_come_older_fetches_and_secret_events_of_that_instant(self):
        events, reads = srl.page_after(self.last, srl.event_ref(
            SimpleNamespace(id=36, timestamp=self.last)
        ))

        assert str(events) == str(srl.Q(timestamp__lte=self.last))
        assert "('id__lt', 36)" in str(reads)
        assert "timestamp__lte" in str(reads)

    def test_after_a_secret_event_fetches_of_that_instant_are_already_shown(self):
        events, reads = srl.page_after(self.last, S1)

        assert str(reads) == str(srl.Q(timestamp__lt=self.last))
        assert f"('id__lt', '{S1}')" in str(events)
        assert "timestamp__lte" in str(events)

    def test_without_an_id_it_is_what_is_strictly_older(self):
        events, reads = srl.page_after(self.last, None)

        assert str(events) == str(reads) == str(srl.Q(timestamp__lt=self.last))


def test_a_failure_that_persists_is_logged_once_a_minute(caplog):
    with patch.object(srl, "_failure_logged_at", None), patch.object(
        srl.time, "monotonic", side_effect=[100, 130, 161]
    ):
        for _ in range(3):
            try:
                raise RuntimeError("lock timeout")
            except RuntimeError:
                srl._log_failure(ENV)

    assert caplog.text.count("Could not write the read log") == 2
