"""SecretEventType.sealedValueChanged: sealed values resolve to "", so a
secret's history marks the writes that replaced a sealed value."""

from datetime import datetime, timedelta
from itertools import count
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from api.models import SecretEvent
from backend.graphene.types import SecretEventType, SecretType
from backend.schema import Query

_T = "backend.graphene.types"
_S = "backend.schema"
_START = datetime(2026, 1, 1)
_clock = count()


def _event(value, event_type=SecretEvent.UPDATE, type="sealed"):
    # Each event a second after the one made before it
    return SimpleNamespace(
        value=value,
        event_type=event_type,
        type=type,
        timestamp=_START + timedelta(seconds=next(_clock)),
    )


def _changed(events):
    return [
        SecretEventType.resolve_sealed_value_changed(event, None) for event in events
    ]


def _history(events):
    """SecretType.history, oldest first"""
    secret = SimpleNamespace(
        id="secret-1",
        environment=SimpleNamespace(app=SimpleNamespace(organisation="org")),
    )
    with patch(f"{_T}.user_has_permission", return_value=False), patch.object(
        SecretEvent, "objects"
    ) as objects:
        objects.filter.return_value.select_related.return_value.order_by.return_value = (
            events
        )
        return SecretType.resolve_history(secret, MagicMock())


def _secret_history(events):
    """The secretHistory query, newest first and with every event type"""
    secret = SimpleNamespace(
        id="secret-1",
        environment=SimpleNamespace(
            id="env-1", app=SimpleNamespace(organisation="org")
        ),
    )
    with patch(f"{_S}.Secret") as Secret, patch(
        f"{_S}.user_can_access_environment", return_value=True
    ), patch(f"{_S}.user_has_permission", return_value=False), patch(
        f"{_S}.attach_keys_when_read"
    ), patch.object(
        SecretEvent, "objects"
    ) as objects:
        Secret.objects.get.return_value = secret
        objects.filter.return_value.select_related.return_value.order_by.return_value = (
            events
        )
        return Query.resolve_secret_history(None, MagicMock(), "secret-1")


def test_a_write_that_replaced_a_sealed_value_is_marked():
    events = [_event("ph:v1:a", SecretEvent.CREATE), _event("ph:v1:b")]

    assert _changed(_history(events)) == [False, True]


def test_an_edit_that_kept_the_sealed_value_is_not_marked():
    # Without an overwrite the stored ciphertext is kept byte for byte
    events = [_event("ph:v1:a", SecretEvent.CREATE), _event("ph:v1:a")]

    assert _changed(_history(events)) == [False, False]


def test_sealing_a_value_is_not_an_overwrite():
    events = [_event("ph:v1:a", SecretEvent.CREATE, type="secret"), _event("ph:v1:b")]

    assert _changed(_history(events)) == [False, False]


def test_each_write_is_compared_with_the_one_before_it():
    events = [
        _event("ph:v1:a", SecretEvent.CREATE),
        _event("ph:v1:b"),
        _event("ph:v1:b"),
        _event("ph:v1:c"),
    ]

    assert _changed(_history(events)) == [False, True, False, True]


def test_the_secret_history_query_marks_an_overwrite_among_reads_and_deletes():
    created = _event("ph:v1:a", SecretEvent.CREATE)
    read = _event("ph:v1:a", SecretEvent.READ)
    overwritten = _event("ph:v1:b")
    deleted = _event("ph:v1:b", SecretEvent.DELETE)

    events = _secret_history([deleted, overwritten, read, created])

    assert _changed(events) == [False, True, False, False]


def test_an_event_outside_a_history_is_not_marked():
    assert (
        SecretEventType.resolve_sealed_value_changed(_event("ph:v1:a"), None) is False
    )
