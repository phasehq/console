"""The logs list merges SecretEvent rows and fetches from the read log."""

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.db import DatabaseError
from django.db.models import Q
from graphql import GraphQLNonNull, parse, validate

from api.models import SecretEvent
from backend.graphene import types
from backend.graphene.types import ReadLogEntry, SecretLogEntryType
from backend.schema import Query, schema

_M = "backend.schema"
_NOW = datetime(2026, 12, 11, 10, 30, tzinfo=timezone.utc)

V2_85_QUERY = """
query GetAppSecretsLogs($appId: ID!, $start: BigInt, $end: BigInt, $eventTypes: [String],
    $memberId: ID, $memberType: MemberType, $environmentId: ID) {
  secretLogs(appId: $appId, start: $start, end: $end, eventTypes: $eventTypes,
      memberId: $memberId, memberType: $memberType, environmentId: $environmentId) {
    logs {
      id path key value version comment timestamp ipAddress userAgent actorDeleted
      user { email username fullName avatarUrl }
      serviceToken { id name }
      serviceAccount { id name deletedAt }
      serviceAccountToken { id name deletedAt }
      eventType
      environment { id envType name }
      secret { id path }
    }
    count
  }
}
"""


class TestSchema:
    def test_the_query_of_the_last_release_is_still_valid(self):
        assert validate(schema.graphql_schema, parse(V2_85_QUERY)) == []

    def test_an_entry_says_how_many_secrets_it_covers(self):
        fields = schema.graphql_schema.type_map["SecretLogEntryType"].fields

        assert isinstance(fields["secretCount"].type, GraphQLNonNull)

    @pytest.mark.parametrize("field", ["secret", "path", "version"])
    def test_what_a_fetch_of_several_secrets_lacks_is_nullable(self, field):
        fields = schema.graphql_schema.type_map["SecretLogEntryType"].fields

        assert not isinstance(fields[field].type, GraphQLNonNull)

    def test_the_event_type_is_the_enum_secret_events_use(self):
        entry = schema.graphql_schema.type_map["SecretLogEntryType"].fields
        event = schema.graphql_schema.type_map["SecretEventType"].fields

        assert entry["eventType"].type.of_type is event["eventType"].type.of_type

    def test_secret_history_still_returns_secret_events(self):
        history = schema.graphql_schema.query_type.fields["secretHistory"]

        assert history.type.of_type.name == "SecretEventType"


def _read_event(row_id=7, secret_count=3, **overrides):
    fields = dict(
        id=row_id,
        timestamp=_NOW,
        ip_address="10.0.0.1",
        user_agent="phase-cli",
        environment=SimpleNamespace(id="env-1"),
        environment_id="env-1",
        digest=b"\x01",
        retention_class="FR",
        secret_count=secret_count,
        user=None,
        user_id=None,
        service_account=None,
        service_account_id=None,
        service_account_token=None,
        service_account_token_id=None,
    )
    fields.update(overrides)
    return SimpleNamespace(**fields)


class TestReadLogEntry:
    def test_reads_like_a_secret_event_of_type_read(self):
        entry = ReadLogEntry(_read_event())

        assert entry.event_type == SecretEvent.READ
        assert entry.id.startswith("re-") and entry.id.endswith("-7")
        assert (entry.secret_count, entry.timestamp) == (3, _NOW)
        assert (entry.key, entry.value, entry.comment) == ("", "", "")
        assert entry.service_token is None

    def test_an_actor_whose_row_is_gone_is_a_deleted_actor(self):
        member_gone = ReadLogEntry(_read_event(user_id="member-1", user=None))
        account_gone = ReadLogEntry(_read_event(service_account_id="sa-1"))
        member_there = ReadLogEntry(
            _read_event(user_id="member-1", user=SimpleNamespace(id="member-1"))
        )

        assert member_gone.actor_deleted and account_gone.actor_deleted
        assert not member_there.actor_deleted


class TestReadLogEntries:
    def _entries(self, events, sets, secrets):
        with patch.object(types, "read_sets", return_value=sets) as read_sets, patch.object(
            types, "Secret"
        ) as secret_model:
            secret_model.objects.in_bulk.return_value = secrets
            entries = types.read_log_entries(events)
        return entries, read_sets, secret_model

    def test_a_fetch_of_one_secret_carries_that_secret(self):
        event = _read_event(secret_count=1)
        secret = SimpleNamespace(id="s-1", path="/api", key="ph:v1:current")
        entries, _, _ = self._entries(
            [event], {types.set_key(event): (["s-1"], [4])}, {"s-1": secret}
        )

        (entry,) = entries
        assert entry.secret is secret
        assert (entry.secret_id, entry.version, entry.path) == ("s-1", 4, "/api")

    def test_a_fetch_of_several_loads_nothing(self):
        entries, read_sets, secret_model = self._entries(
            [_read_event(secret_count=500)], {}, {}
        )

        assert entries[0].secret is None
        read_sets.assert_not_called()
        secret_model.objects.in_bulk.assert_not_called()

    def test_one_lookup_serves_every_single_secret_fetch(self):
        events = [_read_event(row_id=i, secret_count=1) for i in range(5)]
        _, read_sets, secret_model = self._entries(events, {}, {})

        read_sets.assert_called_once()
        secret_model.objects.in_bulk.assert_called_once()

    def test_a_secret_deleted_since_leaves_the_entry_without_one(self):
        event = _read_event(secret_count=1)
        entries, _, _ = self._entries(
            [event], {types.set_key(event): (["s-1"], [4])}, {}
        )

        assert entries[0].secret is None
        assert entries[0].secret_id == "s-1"


class TestEntryResolvers:
    info = SimpleNamespace(context=SimpleNamespace(can_view_members=True))

    def test_a_fetch_of_several_has_no_key(self):
        entry = ReadLogEntry(_read_event())

        assert SecretLogEntryType.resolve_key(entry, self.info) == ""
        assert SecretLogEntryType.resolve_value(entry, self.info) == ""
        assert SecretLogEntryType.resolve_secret_count(entry, self.info) == 3

    def test_a_single_secret_fetch_shows_the_key_as_it_was_read(self):
        entry = ReadLogEntry(_read_event(secret_count=1))
        entry.secret = SimpleNamespace(key="ph:v1:current")
        entry.secret_id = "s-1"
        entry._key_when_read = "ph:v1:then"

        assert SecretLogEntryType.resolve_key(entry, self.info) == "ph:v1:then"

    def test_a_secret_event_resolves_as_it_always_did(self):
        row = SimpleNamespace(
            key="ph:v1:key",
            value="ph:v1:value",
            type="secret",
            secret_id="s-1",
            secret=SimpleNamespace(rotating_secret_id=None),
            user="member",
            user_id="member-1",
            service_token_id=None,
            service_account_id=None,
            service_account_token_id=None,
            service_account=None,
        )

        assert SecretLogEntryType.resolve_key(row, self.info) == "ph:v1:key"
        assert SecretLogEntryType.resolve_value(row, self.info) == "ph:v1:value"
        assert SecretLogEntryType.resolve_user(row, self.info) == "member"
        assert SecretLogEntryType.resolve_actor_deleted(row, self.info) is False
        assert SecretLogEntryType.resolve_secret_count(row, self.info) == 1

    def test_members_are_withheld_from_a_viewer_who_may_not_see_them(self):
        entry = ReadLogEntry(_read_event(user_id="m", user=SimpleNamespace(id="m")))
        info = SimpleNamespace(context=SimpleNamespace(can_view_members=False))

        assert SecretLogEntryType.resolve_user(entry, info) is None


class TestReadEventSecrets:
    def _secrets(self, stored, secrets, keys):
        event = _read_event()
        sets = {} if stored is None else {types.set_key(event): stored}

        def attach(reads):
            for read in reads:
                read._key_when_read = keys.get((read.secret_id, read.version))

        with patch.object(types, "read_sets", return_value=sets), patch.object(
            types, "Secret"
        ) as secret_model, patch.object(types, "attach_keys_when_read", attach):
            secret_model.objects.in_bulk.return_value = secrets
            return types.read_event_secrets(event)

    def test_each_secret_has_the_key_of_the_version_that_was_read(self):
        secrets = {
            "s-1": SimpleNamespace(key="ph:v1:now-1", path="/", deleted_at=None),
            "s-2": SimpleNamespace(key="ph:v1:now-2", path="/api", deleted_at=None),
        }
        found = self._secrets(
            (["s-1", "s-2"], [3, 1]), secrets, {("s-1", 3): "ph:v1:then-1"}
        )

        assert [(s.secret_id, s.key, s.path, s.version, s.deleted) for s in found] == [
            ("s-1", "ph:v1:then-1", "/", 3, False),
            ("s-2", "ph:v1:now-2", "/api", 1, False),
        ]

    def test_a_secret_that_no_longer_exists_is_listed_as_deleted(self):
        (gone,) = self._secrets((["s-1"], [3]), {}, {})

        assert (gone.secret_id, gone.key, gone.path, gone.deleted) == (
            "s-1",
            "",
            None,
            True,
        )

    def test_a_secret_deleted_the_usual_way_keeps_its_name_and_is_marked(self):
        secrets = {"s-1": SimpleNamespace(key="ph:v1:now", path="/", deleted_at=_NOW)}
        (deleted,) = self._secrets((["s-1"], [3]), secrets, {})

        assert (deleted.key, deleted.deleted) == ("ph:v1:now", True)

    def test_the_type_has_no_id_field_for_a_client_cache_to_merge_on(self):
        fields = schema.graphql_schema.type_map["ReadEventSecretType"].fields

        assert "id" not in fields
        assert "secretId" in fields

    def test_a_list_that_is_no_longer_stored_is_none(self):
        assert self._secrets(None, {}, {}) is None


def _event(event_id, seconds_ago=0):
    return SimpleNamespace(id=event_id, timestamp=_NOW - timedelta(seconds=seconds_ago))


def _fetch(row_id, seconds_ago=0):
    return _read_event(row_id=row_id, timestamp=_NOW - timedelta(seconds=seconds_ago))


def _listed(result):
    return [
        f"fetch-{entry.event.id}" if isinstance(entry, ReadLogEntry) else entry.id
        for entry in result.logs
    ]


class _Logs:
    """Runs resolve_secret_logs with two environments the viewer can read."""

    def __init__(self, old=(), reads=(), env_ids=("env-1", "env-2"), can_read_logs=True):
        self.old, self.reads = list(old), list(reads)
        self.env_ids = list(env_ids)
        self.can_read_logs = can_read_logs

    read_error = None

    def _query(self, rows, error=None):
        model = MagicMock()
        per_env = iter([rows] + [[]] * 10)

        def failing():
            raise error
            yield

        def page(_):
            # A queryset runs when it is iterated, not when it is sliced
            return failing() if error else next(per_env)

        related = model.objects.filter.return_value.select_related.return_value
        related.order_by.return_value.__getitem__.side_effect = page
        return model

    def __call__(self, **arguments):
        info = MagicMock()
        with ExitStack() as stack:
            enter = lambda name, **kw: stack.enter_context(patch(f"{_M}.{name}", **kw))
            enter("user_can_access_app", return_value=True)
            enter("App")
            enter("OrganisationMember")
            keys = enter("EnvironmentKey")
            keys.objects.filter.return_value.values_list.return_value.distinct.return_value = (
                self.env_ids
            )
            enter("user_has_permission", return_value=self.can_read_logs)
            self.events = enter("SecretEvent", new=self._query(self.old))
            self.events.READ = "R"
            self.read_events = enter(
                "SecretReadEvent", new=self._query(self.reads, self.read_error)
            )
            enter("get_approximate_count", side_effect=[40, 2])
            enter(
                "read_log_entries",
                side_effect=lambda events: [ReadLogEntry(event) for event in events],
            )
            self.attach = enter("attach_keys_when_read")
            self.page_after = enter(
                "page_after", return_value=(Q(id="after-events"), Q(id="after-reads"))
            )
            return Query.resolve_secret_logs(None, info, app_id="app-1", **arguments)

    def read_filters(self):
        return [c.kwargs for c in self.read_events.objects.filter.call_args_list]


class TestResolveSecretLogs:
    def test_both_stores_are_merged_newest_first(self):
        old = [_event("create", 10), _event("old-read", 30)]
        reads = [_fetch(2, 5), _fetch(1, 20)]

        result = _Logs(old, reads)()

        assert _listed(result) == ["fetch-2", "create", "fetch-1", "old-read"]
        assert result.count == 42

    def test_at_one_instant_fetches_come_first_and_each_kind_goes_by_id(self):
        # The order page_after continues from
        old = [_event("b"), _event("a")]
        reads = [_fetch(8), _fetch(7)]

        result = _Logs(old, reads)()

        assert _listed(result) == ["fetch-8", "fetch-7", "b", "a"]

    def test_a_page_is_twenty_five_whatever_each_store_holds(self):
        old = [_event(f"old-{i:02d}", 2 * i) for i in range(25)]
        reads = [_fetch(100 - i, 2 * i + 1) for i in range(25)]

        result = _Logs(old, reads)()

        assert len(result.logs) == 25
        assert sum(isinstance(entry, ReadLogEntry) for entry in result.logs) == 12

    def test_names_are_attached_to_the_page_that_is_returned(self):
        logs = _Logs([_event("create", 10)], [_fetch(1, 5)])
        result = logs()

        logs.attach.assert_called_once_with(result.logs)

    def test_the_read_log_is_asked_per_environment_with_the_same_range(self):
        logs = _Logs()
        logs(start=1_000, end=2_000)

        filters = logs.read_filters()
        assert [f["environment_id"] for f in filters[:2]] == ["env-1", "env-2"]
        assert filters[0]["timestamp__gte"] == datetime.fromtimestamp(1, tz=timezone.utc)
        assert filters[0]["timestamp__lte"] == datetime.fromtimestamp(2, tz=timezone.utc)
        assert "event_type__in" not in filters[0]

    def test_the_next_page_follows_the_last_entry_shown_in_both_stores(self):
        last_shown = _NOW.replace(microsecond=442865)
        logs = _Logs()
        logs(before=last_shown, before_id="re-1-36")

        logs.page_after.assert_called_once_with(last_shown, "re-1-36")
        assert logs.events.objects.filter.call_args_list[0].args == (
            Q(id="after-events"),
        )
        assert logs.read_events.objects.filter.call_args_list[0].args == (
            Q(id="after-reads"),
        )

    def test_the_first_page_has_no_such_bound(self):
        logs = _Logs()
        logs()

        logs.page_after.assert_not_called()
        assert logs.read_events.objects.filter.call_args_list[0].args == (Q(),)

    def test_a_filter_on_writes_leaves_the_read_log_alone(self):
        logs = _Logs(reads=[_fetch(1)])
        result = logs(event_types=["C", "U"])

        logs.read_events.objects.filter.assert_not_called()
        assert result.logs == []

    def test_a_filter_that_includes_reads_asks_it(self):
        logs = _Logs(reads=[_fetch(1)])
        result = logs(event_types=["R"])

        assert _listed(result) == ["fetch-1"]

    def test_a_member_filter_applies_to_both_stores(self):
        from backend.schema import MemberType

        logs = _Logs()
        logs(member_id="sa-1", member_type=MemberType.SERVICE)

        assert logs.read_filters()[0]["service_account_id"] == "sa-1"
        assert logs.events.objects.filter.call_args_list[0].kwargs[
            "service_account_id"
        ] == "sa-1"

    def test_without_the_logs_permission_nothing_is_read(self):
        logs = _Logs(reads=[_fetch(1)], can_read_logs=False)
        result = logs()

        assert (result.logs, result.count) == ([], 0)
        logs.read_events.objects.filter.assert_not_called()

    def test_a_read_log_that_cant_be_read_still_shows_secret_events(self):
        logs = _Logs([_event("create", 10)], [_fetch(1, 5)])
        logs.read_error = DatabaseError("relation does not exist")
        result = logs()

        assert _listed(result) == ["create"]
        assert result.count == 40


class _FetchSecrets:
    def __init__(self, has_key=True, can_read_logs=True, event="event"):
        self.has_key, self.can_read_logs, self.event = has_key, can_read_logs, event

    def __call__(self, log_id):
        with ExitStack() as stack:
            enter = lambda name, **kw: stack.enter_context(patch(f"{_M}.{name}", **kw))
            enter("user_can_access_app", return_value=True)
            self.apps = enter("App")
            self.members = enter("OrganisationMember")
            keys = enter("EnvironmentKey")
            keys.objects.filter.return_value.exists.return_value = self.has_key
            self.keys = keys
            enter("user_has_permission", return_value=self.can_read_logs)
            self.read_events = enter("SecretReadEvent")
            self.read_events.objects.filter.return_value.first.return_value = self.event
            self.load = enter("read_event_secrets", return_value=["a secret"])
            return Query.resolve_secret_read_event_secrets(
                None, MagicMock(), app_id="app-1", environment_id="env-1", log_id=log_id
            )


class TestSecretsOfOneFetch:
    ref = "re-1796985000123456-42"

    def test_the_event_is_found_through_its_primary_key(self):
        fetch = _FetchSecrets()

        assert fetch(self.ref) == ["a secret"]
        lookup = fetch.read_events.objects.filter.call_args.kwargs
        assert lookup["environment_id"] == "env-1"
        assert lookup["id"] == 42
        assert lookup["timestamp"].microsecond == 123456

    def test_the_viewer_needs_a_key_to_that_environment(self):
        fetch = _FetchSecrets(has_key=False)

        assert fetch(self.ref) == []
        fetch.read_events.objects.filter.assert_not_called()
        scope = fetch.keys.objects.filter.call_args.kwargs
        assert scope["environment_id"] == "env-1"
        assert scope["deleted_at"] is None
        # The viewer's own key, to an environment of the app they were checked for
        assert scope["user"] is fetch.members.objects.get.return_value
        assert scope["environment__app"] is fetch.apps.objects.get.return_value
        assert scope["environment__deleted_at"] is None

    def test_the_viewer_needs_the_logs_permission(self):
        fetch = _FetchSecrets(can_read_logs=False)

        assert fetch(self.ref) == []
        fetch.read_events.objects.filter.assert_not_called()

    @pytest.mark.parametrize("log_id", ["9d934018-2fe2-4c6d-9e56-0f7a0d1a2b3c", "nope"])
    def test_an_id_that_is_not_a_fetch_finds_nothing(self, log_id):
        fetch = _FetchSecrets()

        assert fetch(log_id) == []
        fetch.read_events.objects.filter.assert_not_called()

    def test_a_fetch_that_has_expired_finds_nothing(self):
        fetch = _FetchSecrets(event=None)

        assert fetch(self.ref) == []
        fetch.load.assert_not_called()
