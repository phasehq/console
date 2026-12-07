"""
Unit tests for Lockbox disclosure / consumption.

These mock the ORM (no database required) but assert the security-relevant SHAPE
of the view, so they fail if the enforcement is weakened:

  - GET returns metadata only and NEVER consumes a view or touches the counter
    (so link unfurlers / scanners / refreshes can't burn a one-time box).
  - POST (reveal) is the only path that discloses the payload and the only one
    that consumes a view, and it does so atomically: row-locked inside a
    transaction, incrementing via an F() expression (not a read-modify-write).
"""

from unittest.mock import MagicMock, patch

from django.db.models.expressions import CombinedExpression
from django.test import RequestFactory

from api.models import Lockbox as RealLockbox
from api.views.lockbox import LockboxView

factory = RequestFactory()


def _mock_box(views=0, allowed_views=1):
    box = MagicMock()
    box.id = "box-123"
    box.views = views  # real ints so the limit comparison is real
    box.allowed_views = allowed_views
    return box


class TestGetIsMetadataOnly:
    @patch("api.views.lockbox.LockboxMetadataSerializer")
    @patch("api.views.lockbox.LockboxSerializer")
    @patch("api.views.lockbox.Lockbox")
    def test_get_uses_metadata_serializer_not_payload(self, MockLockbox, MockPayload, MockMeta):
        MockLockbox.DoesNotExist = RealLockbox.DoesNotExist
        MockLockbox.objects.get.return_value = _mock_box(views=0, allowed_views=1)
        MockMeta.return_value = MagicMock(data={"id": "box-123"})

        response = LockboxView().get(factory.get("/lockbox/box-123"), "box-123")

        assert response.status_code == 200
        MockMeta.assert_called_once()  # metadata is rendered
        MockPayload.assert_not_called()  # the ciphertext serializer is NOT used on GET

    @patch("api.views.lockbox.LockboxMetadataSerializer")
    @patch("api.views.lockbox.Lockbox")
    def test_get_never_consumes_a_view(self, MockLockbox, MockMeta):
        MockLockbox.DoesNotExist = RealLockbox.DoesNotExist
        MockLockbox.objects.get.return_value = _mock_box(views=0, allowed_views=1)

        LockboxView().get(factory.get("/lockbox/box-123"), "box-123")

        # No write path on GET: the counter is never locked or updated.
        MockLockbox.objects.filter.assert_not_called()
        MockLockbox.objects.select_for_update.assert_not_called()

    @patch("api.views.lockbox.Lockbox")
    def test_get_403_when_limit_reached(self, MockLockbox):
        MockLockbox.DoesNotExist = RealLockbox.DoesNotExist
        MockLockbox.objects.get.return_value = _mock_box(views=1, allowed_views=1)
        response = LockboxView().get(factory.get("/lockbox/box-123"), "box-123")
        assert response.status_code == 403

    @patch("api.views.lockbox.Lockbox")
    def test_get_404_when_missing(self, MockLockbox):
        MockLockbox.DoesNotExist = RealLockbox.DoesNotExist
        MockLockbox.objects.get.side_effect = RealLockbox.DoesNotExist
        response = LockboxView().get(factory.get("/lockbox/missing"), "missing")
        assert response.status_code == 404


class TestRevealConsumesAtomically:
    @staticmethod
    def _wire(MockLockbox, mock_transaction, box):
        MockLockbox.DoesNotExist = RealLockbox.DoesNotExist
        mock_transaction.atomic.return_value.__enter__ = MagicMock()
        mock_transaction.atomic.return_value.__exit__ = MagicMock(return_value=False)
        MockLockbox.objects.select_for_update.return_value.get.return_value = box

    @patch("api.views.lockbox.LockboxSerializer")
    @patch("api.views.lockbox.transaction")
    @patch("api.views.lockbox.Lockbox")
    def test_reveal_locks_increments_with_F_and_discloses(
        self, MockLockbox, mock_transaction, MockPayload
    ):
        box = _mock_box(views=0, allowed_views=1)
        self._wire(MockLockbox, mock_transaction, box)
        MockPayload.return_value = MagicMock(data={"data": "ciphertext"})

        response = LockboxView().post(factory.post("/lockbox/box-123"), "box-123")

        assert response.status_code == 200
        # Locked inside a transaction.
        mock_transaction.atomic.assert_called_once()
        MockLockbox.objects.select_for_update.assert_called_once()
        # Consumed atomically via an F() expression, scoped to this box...
        MockLockbox.objects.filter.assert_called_once_with(id="box-123")
        update_kwargs = MockLockbox.objects.filter.return_value.update.call_args.kwargs
        assert isinstance(update_kwargs["views"], CombinedExpression)  # F("views") + 1, not a literal
        # ...NOT the racy read-modify-write that this fix replaced.
        box.save.assert_not_called()
        # Response reflects the post-increment count (finding #3) and returns the payload.
        box.refresh_from_db.assert_called_once()
        MockPayload.assert_called_once_with(box)

    @patch("api.views.lockbox.LockboxSerializer")
    @patch("api.views.lockbox.transaction")
    @patch("api.views.lockbox.Lockbox")
    def test_reveal_403_when_limit_reached_consumes_and_discloses_nothing(
        self, MockLockbox, mock_transaction, MockPayload
    ):
        box = _mock_box(views=1, allowed_views=1)
        self._wire(MockLockbox, mock_transaction, box)

        response = LockboxView().post(factory.post("/lockbox/box-123"), "box-123")

        assert response.status_code == 403
        MockLockbox.objects.filter.assert_not_called()  # refused reveal consumes nothing
        MockPayload.assert_not_called()  # and discloses nothing

    @patch("api.views.lockbox.transaction")
    @patch("api.views.lockbox.Lockbox")
    def test_reveal_404_when_missing(self, MockLockbox, mock_transaction):
        self._wire(MockLockbox, mock_transaction, _mock_box())
        MockLockbox.objects.select_for_update.return_value.get.side_effect = (
            RealLockbox.DoesNotExist
        )
        response = LockboxView().post(factory.post("/lockbox/missing"), "missing")
        assert response.status_code == 404


class TestNoLegacyPutEndpoint:
    def test_put_method_removed(self):
        # The old client-fired PUT increment endpoint must not exist.
        assert not hasattr(LockboxView, "put")


# --- The optional human check and rate limits, through the full view ---

import json
import os
import time

import pytest
from django.contrib.sessions.middleware import SessionMiddleware
from django.core.cache import cache
from rest_framework.test import APIRequestFactory

from api.utils import human_check
from api.utils.human_check import turnstile

api_factory = APIRequestFactory()
lockbox_view = LockboxView.as_view()


@pytest.fixture
def clean_env():
    cache.clear()
    env = {k: v for k, v in os.environ.items() if not k.startswith("TURNSTILE_")}
    with patch.dict(os.environ, env, clear=True):
        yield
    cache.clear()


@pytest.fixture
def check_on(clean_env, settings):
    settings.CORS_ALLOWED_ORIGINS = ["https://console.example.com"]
    with patch.dict(
        os.environ,
        {"TURNSTILE_SITE_KEY": "site-key", "TURNSTILE_SECRET_KEY": "secret-key"},
    ):
        yield


@pytest.fixture
def box_store():
    """A one-view box, mocked as in TestRevealConsumesAtomically."""
    with (
        patch("api.views.lockbox.Lockbox") as MockLockbox,
        patch("api.views.lockbox.transaction") as mock_transaction,
        patch("api.views.lockbox.LockboxSerializer") as MockPayload,
        patch("api.views.lockbox.LockboxMetadataSerializer") as MockMeta,
    ):
        TestRevealConsumesAtomically._wire(MockLockbox, mock_transaction, _mock_box())
        MockLockbox.objects.get.return_value = _mock_box()
        MockPayload.return_value = MagicMock(data={"data": "ciphertext"})
        MockMeta.return_value = MagicMock(data={"id": "box-123"})
        yield MockLockbox


def _siteverify(success=True, action=human_check.LOCKBOX_OPEN):
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {
        "success": success,
        "error-codes": [] if success else ["invalid-input-response"],
        "hostname": "console.example.com",
        "action": action,
    }
    return patch.object(turnstile.requests, "post", return_value=response)


def _pass(age_seconds, group="lockbox", ip="203.0.113.10"):
    return {group: {"at": int(time.time()) - age_seconds, "ip": ip}}


def _call(method, data=None, passes=None, signed_in=False, **meta):
    meta.setdefault("REMOTE_ADDR", "203.0.113.10")
    if method == "post":
        request = api_factory.post("/lockbox/box-123", data=data or {}, format="json", **meta)
    else:
        request = api_factory.get("/lockbox/box-123", **meta)
    SessionMiddleware(lambda r: None).process_request(request)
    if passes is not None:
        request.session[human_check.SESSION_KEY] = passes
    if signed_in:
        request.session["_auth_user_id"] = "1"
    return lockbox_view(request, box_id="box-123")


def _consumed(MockLockbox):
    return MockLockbox.objects.filter.return_value.update.called


class TestRevealHumanCheck:
    def test_off_reveal_is_unchanged(self, clean_env, box_store):
        with _siteverify() as post:
            response = _call("post")
        assert response.status_code == 200
        assert _consumed(box_store)
        post.assert_not_called()

    def test_on_metadata_stays_ungated(self, check_on, box_store):
        with _siteverify() as post:
            response = _call("get")
        assert response.status_code == 200
        post.assert_not_called()

    def test_on_reveal_without_a_token_or_pass_is_refused(self, check_on, box_store):
        response = _call("post")
        assert response.status_code == 403
        assert json.loads(response.content)["code"] == human_check.REQUIRED
        assert not _consumed(box_store)
        box_store.objects.select_for_update.assert_not_called()

    def test_on_reveal_with_an_invalid_token_is_refused(self, check_on, box_store):
        with _siteverify(success=False):
            response = _call("post", {"humanCheckToken": "token"})
        assert response.status_code == 403
        assert json.loads(response.content)["code"] == human_check.FAILED
        assert not _consumed(box_store)

    def test_on_reveal_with_a_token_for_another_action_is_refused(self, check_on, box_store):
        with _siteverify(action=human_check.LOGIN):
            response = _call("post", {"humanCheckToken": "token"})
        assert response.status_code == 403
        assert not _consumed(box_store)

    def test_on_reveal_with_a_valid_token(self, check_on, box_store):
        with _siteverify() as post:
            response = _call("post", {"humanCheckToken": "token"})
        assert response.status_code == 200
        assert _consumed(box_store)
        assert post.call_args.kwargs["data"]["response"] == "token"

    def test_on_reveal_with_a_pass_within_30_minutes(self, check_on, box_store):
        with _siteverify() as post:
            response = _call("post", passes=_pass(29 * 60))
        assert response.status_code == 200
        post.assert_not_called()

    def test_on_a_sign_in_pass_does_not_open_a_box(self, check_on, box_store):
        response = _call("post", passes=_pass(60, group="sign_in"))
        assert response.status_code == 403
        assert not _consumed(box_store)

    def test_on_a_pass_from_another_ip_does_not_open_a_box(self, check_on, box_store):
        response = _call("post", passes=_pass(60, ip="198.51.100.7"))
        assert response.status_code == 403
        assert not _consumed(box_store)

    def test_on_reveal_with_a_pass_after_30_minutes_is_refused(self, check_on, box_store):
        response = _call("post", passes=_pass(31 * 60))
        assert response.status_code == 403
        assert not _consumed(box_store)

    def test_on_signed_in_visitors_need_it_too(self, check_on, box_store):
        response = _call("post", signed_in=True)
        assert response.status_code == 403
        assert not _consumed(box_store)


class TestRateLimits:
    def test_reveal_is_limited_per_ip(self, clean_env, box_store):
        statuses = [_call("post").status_code for _ in range(10)]
        assert statuses == [200] * 10
        assert _call("post").status_code == 429
        # Another visitor is unaffected
        assert _call("post", REMOTE_ADDR="203.0.113.99").status_code == 200

    def test_metadata_is_limited_per_ip(self, clean_env, box_store):
        statuses = [_call("get").status_code for _ in range(60)]
        assert statuses == [200] * 60
        assert _call("get").status_code == 429
        assert _call("get", REMOTE_ADDR="203.0.113.99").status_code == 200

    def test_reveal_and_metadata_have_separate_limits(self, clean_env, box_store):
        for _ in range(10):
            _call("post")
        assert _call("post").status_code == 429
        assert _call("get").status_code == 200

    def test_limit_follows_the_trusted_client_ip(self, clean_env, box_store):
        # Behind nginx, X-Real-IP is the visitor; a changing X-Forwarded-For
        # (which the visitor controls) doesn't give a fresh allowance.
        for i in range(10):
            _call(
                "post",
                HTTP_X_REAL_IP="198.51.100.7",
                HTTP_X_FORWARDED_FOR=f"192.0.2.{i}, 198.51.100.7",
                REMOTE_ADDR="10.0.0.2",
            )
        response = _call(
            "post",
            HTTP_X_REAL_IP="198.51.100.7",
            HTTP_X_FORWARDED_FOR="192.0.2.200, 198.51.100.7",
            REMOTE_ADDR="10.0.0.2",
        )
        assert response.status_code == 429

    def test_a_refused_human_check_still_counts(self, check_on, box_store):
        for _ in range(10):
            assert _call("post").status_code == 403
        assert _call("post").status_code == 429
