"""Source fetch semantics: the commit-safety watermark.

Events are timestamped inside the writing transaction — a slow transaction
can commit an older-timestamped event after a newer one was fetched and
shipped, landing it permanently behind the cursor. `fetch` therefore only
returns events older than SHIP_WATERMARK_SECONDS.
"""

from unittest.mock import MagicMock, patch

from django.utils import timezone

from ee.integrations.logs.streams import sources as sources_mod


def test_fetch_applies_commit_watermark():
    source = sources_mod.OrgAuditLogSource()
    qs = MagicMock()
    qs.filter.return_value.order_by.return_value.__getitem__.return_value = []

    with patch.object(sources_mod.OrgAuditLogSource, "_queryset", return_value=qs):
        result = source.fetch(
            MagicMock(), {"ts": timezone.now().isoformat(), "id": ""}, 10
        )

    assert result == []
    watermark = qs.filter.call_args.kwargs["timestamp__lt"]
    age = (timezone.now() - watermark).total_seconds()
    assert (
        sources_mod.SHIP_WATERMARK_SECONDS - 5
        <= age
        <= sources_mod.SHIP_WATERMARK_SECONDS + 5
    )


def test_cursor_filter_carries_redundant_sargable_lower_bound():
    """The timestamp__gte bound is semantically redundant with the OR arms
    but load-bearing: Postgres derives no lower scan bound across an OR, so
    dropping it reverts the tail query to an O(org-history) ordered scan.
    Behaviorally invisible by design — pinned structurally instead."""
    q = sources_mod.LogSource()._cursor_filter(
        {"ts": "2026-07-30T12:00:00+00:00", "id": "e-5"}
    )
    assert "timestamp__gte" in str(q)


class TestSecretReadLogSource:
    """Fetches of secrets ship from their own table, whose ids are numbers."""

    source = sources_mod.SecretReadLogSource()

    def test_it_is_registered(self):
        assert sources_mod.get_source("secret_reads") is sources_mod.SOURCES["secret_reads"]
        assert isinstance(sources_mod.SOURCES["secret_reads"], sources_mod.SecretReadLogSource)

    def test_a_stream_that_has_shipped_none_starts_from_zero(self):
        # The stored cursor of a new stream has "" for an id, which a number
        # can't be compared with
        q = self.source._cursor_filter({"ts": "2026-12-11T12:00:00+00:00", "id": ""})

        assert "('id__gt', 0)" in str(q)

    def test_it_resumes_after_the_last_id_shipped(self):
        cursor = self.source.cursor_of(
            MagicMock(id=42, timestamp=timezone.now())
        )
        q = self.source._cursor_filter(cursor)

        assert cursor["id"] == "42"
        assert "('id__gt', 42)" in str(q)
        assert "timestamp__gte" in str(q)

    def test_the_secrets_of_a_chunk_are_loaded_in_one_query(self):
        events = [MagicMock(name="a"), MagicMock(name="b")]
        qs = MagicMock()
        qs.filter.return_value.order_by.return_value.__getitem__.return_value = events
        with patch.object(
            sources_mod.SecretReadLogSource, "_queryset", return_value=qs
        ), patch(
            "api.utils.secret_read_log.read_sets", return_value={"key-a": (["s-1"], [3])}
        ) as read_sets, patch(
            "api.utils.secret_read_log.set_key", side_effect=["key-a", "key-b"]
        ):
            fetched = self.source.fetch(
                MagicMock(), {"ts": timezone.now().isoformat(), "id": ""}, 500
            )

        read_sets.assert_called_once_with(events)
        assert fetched[0].secret_ids == ["s-1"]
        # A set that is gone ships the event with no ids, not no event
        assert fetched[1].secret_ids == []

    def test_a_retry_of_a_range_loads_them_too(self):
        events = [MagicMock()]
        qs = MagicMock()
        qs.filter.return_value.order_by.return_value = events
        with patch.object(
            sources_mod.SecretReadLogSource, "_queryset", return_value=qs
        ), patch("api.utils.secret_read_log.read_sets", return_value={}) as read_sets:
            self.source.fetch_range(MagicMock(), timezone.now(), timezone.now())

        read_sets.assert_called_once_with(events)

    def test_it_reads_only_the_organisations_environments(self):
        model = MagicMock()
        organisation = MagicMock()
        with patch.object(sources_mod.apps, "get_model", return_value=model):
            self.source._queryset(organisation)

        model.objects.filter.assert_called_once_with(
            environment__app__organisation=organisation
        )
