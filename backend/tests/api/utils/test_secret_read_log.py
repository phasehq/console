"""A fetch of secrets is logged as one event per environment, pointing at a
list of what it returned that is stored once. If that can't be written, the
read is logged as it was before, one row per secret, and never not at all."""

import hashlib
from contextlib import ExitStack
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
        "ref", ["", None, "nope", "re-x-1", "xx-1-1", "re-1", S1, "re-1-2-3"]
    )
    def test_anything_else_is_refused(self, ref):
        # A SecretEvent id, which is a UUID, among them
        assert srl.parse_event_ref(ref) is None


class _Log:
    """Runs log_secret_read with the database stood in for. `plan` is what
    the environment lookup returns; `create` can be made to fail."""

    def __init__(self, plan="FR", enabled=True, in_atomic_block=False):
        self.plan = plan
        self.enabled = enabled
        self.in_atomic_block = in_atomic_block
        self.cursor = MagicMock()
        self.cursor.fetchone.side_effect = lambda: (self.plan,) if self.plan else None

    def __call__(self, secrets, **kwargs):
        connection = MagicMock(in_atomic_block=self.in_atomic_block)
        connection.cursor.return_value.__enter__.return_value = self.cursor
        with ExitStack() as stack:
            stack.enter_context(patch.object(srl, "connection", connection))
            stack.enter_context(patch.object(srl, "transaction"))
            stack.enter_context(
                patch.object(srl.timezone, "now", return_value=_NOW)
            )
            stack.enter_context(
                patch.object(srl.settings, "SECRET_READ_LOG_ENABLED", self.enabled)
            )
            stack.enter_context(patch.object(srl, "_stored_sets", self.stored))
            self.events = stack.enter_context(patch.object(srl, "SecretReadEvent"))
            self.per_secret = stack.enter_context(
                patch.object(srl, "log_secret_events_bulk")
            )
            self.ensure = stack.enter_context(
                patch.object(srl, "ensure_leaves", return_value=["leaf"])
            )
            self.events.objects.create.side_effect = self.create_effect
            self.per_secret.side_effect = self.per_secret_effect
            srl.log_secret_read(secrets, **kwargs)
        return self

    stored = None
    create_effect = None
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
        # The list is stored once, under the digest the event carries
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
        # One request, one timestamp
        assert {e["timestamp"] for e in log.created()} == {_NOW}

    def test_the_plan_at_the_time_is_the_retention_class(self):
        assert _log(plan="EN")([_secret(S1)]).created()[0]["retention_class"] == "EN"

    def test_the_environment_row_is_locked_like_a_foreign_key_would(self):
        # So a purge's final delete waits for the write, and the write finds
        # no row once the purge has committed
        log = _log()([_secret(S1)])

        lookup = log.cursor.execute.call_args_list[0].args
        assert lookup[0].endswith("FOR KEY SHARE OF e")
        assert lookup[1] == [ENV]

    def test_an_environment_deleted_meanwhile_logs_nothing(self):
        log = _log(plan=None)([_secret(S1)])

        assert log.created() == []
        assert log.set_inserts() == []
        log.per_secret.assert_not_called()

    def test_no_secrets_log_nothing(self):
        log = _log()([])

        log.cursor.execute.assert_not_called()
        log.per_secret.assert_not_called()

    def test_the_same_list_again_is_one_insert_not_two(self):
        log = _log()
        log([_secret(S1), _secret(S2)])
        log([_secret(S2), _secret(S1)])

        # Across both calls: the second found the set remembered
        assert len(log.set_inserts()) == 1
        assert len(log.stored) == 1

    def test_a_set_is_only_remembered_once_its_write_succeeded(self):
        log = _log()
        log.create_effect = RuntimeError("database gone")
        log([_secret(S1)])

        assert len(log.stored) == 0

    def test_the_memory_of_stored_sets_is_bounded(self):
        with patch.object(srl, "_STORED_SETS_MAX", 2), patch.object(
            srl, "_stored_sets", srl.OrderedDict()
        ) as stored:
            for key in ("a", "b", "c"):
                srl._remember(key)

        assert list(stored) == ["b", "c"]


class TestFallback:
    def test_switched_off_logs_per_secret_as_before(self):
        secrets = [_secret(S1), _secret(S2)]
        token = SimpleNamespace(id="token-1", service_account_id="account-1")
        log = _log(enabled=False)(
            secrets, service_account_token=token, ip_address="10.0.0.1"
        )

        log.per_secret.assert_called_once_with(
            secrets, "R", None, token, "10.0.0.1", None
        )
        log.cursor.execute.assert_not_called()

    def test_an_id_that_is_not_a_uuid_logs_per_secret(self):
        # The set stores ids as uuid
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

        # Only the environment that failed
        log.per_secret.assert_called_once()
        assert log.per_secret.call_args.args[0] == [ours]
        assert [e["environment_id"] for e in log.created()] == [ENV, OTHER_ENV]

    def test_a_failed_fallback_fails_the_request(self):
        # A read is never served unlogged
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
        # It would hold its locks until that transaction ends
        log = _log(in_atomic_block=True)
        log.create_effect = lambda **fields: (_ for _ in ()).throw(_missing_partition())
        log([_secret(S1)])

        log.ensure.assert_not_called()
        log.per_secret.assert_called_once()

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


class TestDeleteEnvironmentReadLogs:
    def test_events_go_in_batches_then_the_sets(self):
        cursor, connection = _cursor(rowcounts=[2, 2, 1])
        with patch.object(srl, "connection", connection):
            assert srl.delete_environment_read_logs(ENV, batch_size=2) is True

        events = _statements(cursor, "DELETE FROM api_secretreadevent")
        assert len(events) == 3
        assert events[0].args[1] == [ENV, 2, ENV]
        # Events first: an event never outlives its set
        last = cursor.execute.call_args_list[-1]
        assert last.args[0].startswith("DELETE FROM api_secretreadset")
        assert last.args[1] == [ENV]

    def test_stops_at_the_deadline_with_the_sets_still_there(self):
        cursor, connection = _cursor(rowcounts=[2, 2])
        with patch.object(srl, "connection", connection), patch.object(
            srl.time, "monotonic", side_effect=[0, 100]
        ):
            finished = srl.delete_environment_read_logs(ENV, batch_size=2, deadline=50)

        assert finished is False
        assert len(_statements(cursor, "DELETE FROM api_secretreadevent")) == 1
        assert _statements(cursor, "DELETE FROM api_secretreadset") == []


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
    """A read stays in the partition of the plan it was logged under. Before
    that partition is dropped, the reads of an organisation that has since
    moved to a plan with longer retention are moved to that plan's."""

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
        # Pro reads of an organisation now on Free age out as Pro reads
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
        # The Pro week that holds the Free day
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
        # Free reads from October, of an organisation now on Pro at 30 days
        old_day = _event_leaf("FR", date(2026, 10, 5), date(2026, 10, 6))
        moved, cursor, ensure = self._rescue(old_day, {"PR": {"env-up": 4}}, [])

        assert moved == 0
        ensure.assert_not_called()
        cursor.execute.assert_not_called()


class TestReadSets:
    def test_each_key_is_spelled_out_so_it_prunes_to_one_partition(self):
        events = [
            SimpleNamespace(
                environment_id=ENV,
                digest=memoryview(b"\x01"),
                timestamp=_NOW,
                retention_class="FR",
            ),
            SimpleNamespace(
                environment_id=ENV,
                digest=b"\x02",
                timestamp=_NOW - timedelta(days=1),
                retention_class="PR",
            ),
        ]
        rows = [(ENV, memoryview(b"\x01"), date(2026, 12, 11), "FR", [S1], [3])]
        cursor, connection = _cursor(fetchall=rows)
        with patch.object(srl, "connection", connection):
            found = srl.read_sets(events)

        statement, params = cursor.execute.call_args.args
        assert statement.count("retention_class = %s") == 2
        assert len(params) == 8
        assert found == {(ENV, b"\x01", date(2026, 12, 11), "FR"): ([S1], [3])}
        # The event whose set is gone simply has no entry
        assert srl.set_key(events[1]) not in found

    def test_no_events_run_no_query(self):
        cursor, connection = _cursor()
        with patch.object(srl, "connection", connection):
            assert srl.read_sets([]) == {}

        cursor.execute.assert_not_called()
