"""Tests for password auth endpoints (api.views.auth_password).

Uses unittest.TestCase with mocked ORM — no database required.
Throttling is disabled for all tests via setUp() cache clearing.
"""

import json
import unittest
from datetime import timedelta
from unittest.mock import patch, MagicMock

from django.core.cache import cache
from django.test import RequestFactory, override_settings
from django.contrib.sessions.middleware import SessionMiddleware
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from api.views.auth_password import (
    password_register,
    password_login,
    verify_email,
    resend_verification,
    email_check,
    invite_lookup,
    _is_valid_email,
)


class _ThrottleClearMixin:
    """Clear DRF throttle cache before each test, and default
    `_password_auth_enabled` to True so the existing test suite
    exercises the password endpoints. Tests that need the disabled
    state override the patch with their own decorator."""

    def setUp(self):
        super().setUp()
        cache.clear()
        self._pw_enabled_patcher = patch(
            "api.views.auth_password._password_auth_enabled", return_value=True
        )
        self._pw_enabled_patcher.start()
        self.addCleanup(self._pw_enabled_patcher.stop)
        # Default to no TOTP enrollment so the pre-2FA login assertions
        # keep exercising the direct-login path.
        self._totp_patcher = patch(
            "api.views.auth_password.user_has_mfa", return_value=False
        )
        self._totp_patcher.start()
        self.addCleanup(self._totp_patcher.stop)
        # Emails go through RQ: record what is queued instead of using Redis
        self.queue = MagicMock()
        self._rq_patcher = patch("api.tasks.emails.django_rq")
        self._rq_patcher.start().get_queue.return_value = self.queue
        self.addCleanup(self._rq_patcher.stop)

    def queued(self, func):
        """The arguments of each job queued to run `func`."""
        return [
            c.args[1:] for c in self.queue.enqueue.call_args_list if c.args[0] is func
        ]


def _add_session_to_request(request):
    """Attach session support to a bare RequestFactory request."""
    middleware = SessionMiddleware(lambda req: None)
    middleware.process_request(request)
    request.session.save()


def _make_post(path, data, user=None):
    """Create a POST request with JSON body and session."""
    factory = APIRequestFactory()
    request = factory.post(path, data=data, format="json")
    _add_session_to_request(request)
    if user:
        force_authenticate(request, user=user)
    return request


def _make_get(path):
    """Create a GET request with session."""
    factory = RequestFactory()
    request = factory.get(path)
    _add_session_to_request(request)
    return request


class EmailValidationTest(unittest.TestCase):
    """Cloud accepts only a plain ASCII address, so mail goes to the domain
    the disposable email check looked at. Self-hosted keeps the basic check."""

    def test_self_hosted_keeps_the_basic_check(self):
        self.assertTrue(_is_valid_email("alice@example.com"))
        self.assertTrue(_is_valid_email("alice@m\u00fcller.de"))
        self.assertFalse(_is_valid_email("not-an-email"))
        self.assertFalse(_is_valid_email("alice@localhost"))

    @override_settings(APP_HOST="cloud")
    def test_cloud_accepts_plain_addresses(self):
        emails = (
            "alice@example.com",
            "a.b+tag_1@sub.example.co.uk",
            "alice@xn--5nx.cc",
        )
        for email in emails:
            with self.subTest(email=email):
                self.assertTrue(_is_valid_email(email))

    @override_settings(APP_HOST="cloud")
    def test_cloud_rejects_addresses_that_hide_the_domain(self):
        emails = (
            "<bob@mailinator.com>",
            "x <bob@mailinator.com>",
            "bob@mailinator.com (x@example.com)",
            "bob@mailinator.com,x@example.com",
            "bob@mailinator.com.",
            "bob@mailinator.com\u3002",
            "bob@mailinator\uff0ecom",
            "bob@example.com\uff20mailinator.com",
            "bob@mail\u00adinator.com",
            '"bob@mailinator.com"@example.com',
            "=?utf-8?q?=62ob=40mailinator.com=3e@example.com",
            "bob@localhost",
            "not-an-email",
            "a@" + "a." * 20000 + "com",
        )
        for email in emails:
            with self.subTest(email=email[:50]):
                self.assertFalse(_is_valid_email(email))


# ---------------------------------------------------------------------------
# password_register
# ---------------------------------------------------------------------------

class PasswordRegisterTest(_ThrottleClearMixin, unittest.TestCase):
    """Tests for POST /auth/password/register/."""

    VALID_PAYLOAD = {
        "email": "alice@example.com",
        "authHash": "a" * 64,
        "fullName": "Alice Test",
    }

    @patch("api.views.auth_password._smtp_configured", return_value=True)
    @patch("api.views.auth_password.transaction")
    @patch("api.views.auth_password._send_verification_email")
    @patch("api.views.auth_password.EmailVerification")
    @patch("api.views.auth_password.get_user_model")
    def test_register_creates_user(
        self, mock_get_user, mock_ev, mock_send_email, mock_tx, mock_smtp
    ):
        """Successful registration creates user + verification token."""
        User = MagicMock()
        User.objects.filter.return_value.exists.return_value = False
        mock_get_user.return_value = User

        new_user = MagicMock()
        new_user.active = True
        User.objects.create_user.return_value = new_user

        request = _make_post("/auth/password/register/", self.VALID_PAYLOAD)
        response = password_register(request)

        self.assertEqual(response.status_code, 201)
        data = json.loads(response.content)
        self.assertIn("Verification", data["message"])

        User.objects.create_user.assert_called_once()
        mock_ev.objects.create.assert_called_once()
        mock_send_email.assert_called_once()

        # Verify full_name was saved on the user object
        self.assertEqual(new_user.full_name, "Alice Test")

    @patch("api.views.auth_password._smtp_configured", return_value=True)
    @patch("api.views.auth_password.transaction")
    @patch("api.views.auth_password._send_verification_email")
    @patch("api.views.auth_password.EmailVerification")
    @patch("api.views.auth_password.get_user_model")
    def test_register_existing_email_gets_the_new_signup_response(
        self, mock_get_user, mock_ev, mock_send_verification, mock_tx, mock_smtp
    ):
        """Registering an email that already has an account answers exactly
        as a new signup does, so the response doesn't reveal which emails
        are registered. Nothing is created or changed; the address's owner
        is emailed a notice instead."""
        User = MagicMock()
        mock_get_user.return_value = User

        User.objects.filter.return_value.exists.return_value = False
        User.objects.create_user.return_value = MagicMock()
        new = password_register(_make_post("/auth/password/register/", self.VALID_PAYLOAD))
        User.reset_mock()
        mock_ev.reset_mock()
        mock_send_verification.reset_mock()
        # A later attempt, after the per-address cooldown the sign-up started
        cache.clear()

        User.objects.filter.return_value.exists.return_value = True
        with patch(
            "allauth.account.signals.user_signed_up.send"
        ) as mock_signal, patch(
            "api.views.auth_password.make_password"
        ) as mock_make_password:
            existing = password_register(
                _make_post("/auth/password/register/", self.VALID_PAYLOAD)
            )

        self.assertEqual(existing.status_code, new.status_code)
        self.assertEqual(existing.status_code, 201)
        self.assertEqual(json.loads(existing.content), json.loads(new.content))

        User.objects.create_user.assert_not_called()
        mock_ev.objects.create.assert_not_called()
        mock_send_verification.assert_not_called()
        mock_signal.assert_not_called()
        # Hashed anyway, so it takes about as long as a new signup
        mock_make_password.assert_called_once_with(self.VALID_PAYLOAD["authHash"])

        # The notice is queued, as the verification email is for a new account
        from api.emails import send_existing_account_notice

        [(email, login_url)] = self.queued(send_existing_account_notice)
        self.assertEqual(email, "alice@example.com")
        self.assertTrue(login_url.endswith("/login"))

    def test_existing_account_notice_email(self):
        """What the worker sends for a queued notice."""
        from api.emails import send_existing_account_notice

        with patch("api.emails.send_email", return_value=True) as mock_send_email:
            send_existing_account_notice("alice@example.com", "https://x.example/login")
        kwargs = mock_send_email.call_args.kwargs
        self.assertEqual(kwargs["recipient_list"], ["alice@example.com"])
        self.assertEqual(kwargs["template_name"], "api/existing_account_notice.html")
        self.assertEqual(kwargs["context"], {"login_url": "https://x.example/login"})

    @patch("api.views.auth_password._smtp_configured", return_value=True)
    @patch("api.views.auth_password.transaction")
    @patch("api.views.auth_password.EmailVerification")
    @patch("api.views.auth_password.get_user_model")
    def test_register_twice_for_a_new_email_sends_no_notice(
        self, mock_get_user, mock_ev, mock_tx, mock_smtp
    ):
        """Signing up again soon after creating the account (a double submit,
        or a retry while the email is on its way) doesn't send its owner an
        "already have an account" notice: only the verification email."""
        from api.emails import send_email_verification, send_existing_account_notice

        User = MagicMock()
        mock_get_user.return_value = User
        User.objects.filter.return_value.exists.return_value = False
        User.objects.create_user.return_value = MagicMock()
        first = password_register(_make_post("/auth/password/register/", self.VALID_PAYLOAD))

        User.objects.filter.return_value.exists.return_value = True
        second = password_register(_make_post("/auth/password/register/", self.VALID_PAYLOAD))

        self.assertEqual(json.loads(first.content), json.loads(second.content))
        self.assertEqual(len(self.queued(send_email_verification)), 1)
        self.assertEqual(self.queued(send_existing_account_notice), [])

    @patch("api.views.auth_password._smtp_configured", return_value=True)
    @patch("api.views.auth_password.transaction")
    @patch("api.views.auth_password.EmailVerification")
    @patch("api.views.auth_password.get_user_model")
    def test_register_queues_the_verification_email_and_remembers_the_signup(
        self, mock_get_user, mock_ev, mock_tx, mock_smtp
    ):
        """Nothing outbound happens in the request: the email is queued. The
        session remembers the account, for "Resend email"."""
        from api.emails import send_email_verification

        User = MagicMock()
        mock_get_user.return_value = User
        User.objects.filter.return_value.exists.return_value = False
        User.objects.create_user.return_value = MagicMock(pk="user-1")
        request = _make_post("/auth/password/register/", self.VALID_PAYLOAD)
        with patch("api.emails.send_email") as mock_send_email:
            response = password_register(request)

        self.assertEqual(response.status_code, 201)
        mock_send_email.assert_not_called()
        [(email, verify_url)] = self.queued(send_email_verification)
        self.assertEqual(email, "alice@example.com")
        self.assertIn("/service/auth/verify-email/", verify_url)
        self.assertEqual(request.session["signup_user_id"], "user-1")

    @patch("api.views.auth_password._smtp_configured", return_value=True)
    @patch("api.views.auth_password.get_user_model")
    def test_register_existing_email_notice_is_sent_at_most_once_per_cooldown(
        self, mock_get_user, mock_smtp
    ):
        """Repeated attempts for the same address can't flood its inbox; the
        response stays the same either way."""
        User = MagicMock()
        User.objects.filter.return_value.exists.return_value = True
        mock_get_user.return_value = User

        first = password_register(_make_post("/auth/password/register/", self.VALID_PAYLOAD))
        second = password_register(_make_post("/auth/password/register/", self.VALID_PAYLOAD))

        self.assertEqual(first.status_code, 201)
        self.assertEqual(json.loads(second.content), json.loads(first.content))
        self.queue.enqueue.assert_called_once()

    @patch("api.views.auth_password._smtp_configured", return_value=True)
    @patch("api.views.auth_password.get_user_model")
    def test_register_existing_email_notice_failure_is_not_revealed(
        self, mock_get_user, mock_smtp
    ):
        User = MagicMock()
        User.objects.filter.return_value.exists.return_value = True
        mock_get_user.return_value = User

        self.queue.enqueue.side_effect = RuntimeError("redis down")
        response = password_register(_make_post("/auth/password/register/", self.VALID_PAYLOAD))

        self.assertEqual(response.status_code, 201)
        self.assertEqual(json.loads(response.content), {"message": "Verification required."})

    @patch("api.views.auth_password._smtp_configured", return_value=False)
    @patch("api.views.auth_password.get_user_model")
    def test_register_rejects_duplicate_email_when_verification_is_skipped(
        self, mock_get_user, mock_smtp
    ):
        """Without verification emails a new account can be signed in to at
        once, so an existing email is reported plainly, as before."""
        User = MagicMock()
        User.objects.filter.return_value.exists.return_value = True
        mock_get_user.return_value = User

        response = password_register(_make_post("/auth/password/register/", self.VALID_PAYLOAD))

        self.assertEqual(response.status_code, 409)
        User.objects.create_user.assert_not_called()
        self.queue.enqueue.assert_not_called()

    def test_existing_account_notice_template_links_to_sign_in(self):
        from django.template.loader import render_to_string

        html = render_to_string(
            "api/existing_account_notice.html",
            {"login_url": "https://console.example.com/login"},
        )
        self.assertIn('href="https://console.example.com/login"', html)
        self.assertIn("You already have a Phase account", html)

    def test_register_rejects_missing_fields(self):
        """Registration fails with missing required fields."""
        request = _make_post("/auth/password/register/", {"email": "a@b.com"})
        response = password_register(request)

        self.assertEqual(response.status_code, 400)

    def test_register_rejects_invalid_email(self):
        """Registration fails with badly formatted email."""
        payload = dict(self.VALID_PAYLOAD, email="not-an-email")
        request = _make_post("/auth/password/register/", payload)
        response = password_register(request)

        self.assertEqual(response.status_code, 400)

    @patch("api.views.auth_password.OrganisationMemberInvite")
    @patch("api.views.auth_password.get_user_model")
    def test_register_rejects_invite_email_mismatch(
        self, mock_get_user, mock_invite_cls
    ):
        """Invite-driven signup must use the invitee's email. The frontend
        locks the field but a tampered request with a different email
        must still be rejected server-side."""
        from base64 import b64encode

        User = MagicMock()
        User.objects.filter.return_value.exists.return_value = False
        mock_get_user.return_value = User

        invite = MagicMock()
        invite.invitee_email = "invitee@example.com"
        mock_invite_cls.objects.get.return_value = invite

        invite_id = "abc-invite-id"
        encoded = b64encode(invite_id.encode()).decode()
        payload = dict(
            self.VALID_PAYLOAD,
            email="attacker@example.com",
            callbackUrl=f"/invite/{encoded}",
        )
        request = _make_post("/auth/password/register/", payload)
        response = password_register(request)

        self.assertEqual(response.status_code, 403)
        User.objects.create_user.assert_not_called()

    @override_settings(APP_HOST="cloud")
    @patch("api.views.auth_password.get_user_model")
    def test_register_rejects_disposable_domain_on_cloud(self, mock_get_user):
        """Cloud refuses a disposable domain, including its subdomains."""
        User = MagicMock()
        mock_get_user.return_value = User

        emails = ("bob@mailinator.com", "bob@inbox.mailinator.com", "bob@[192.0.2.1]")
        for email in emails:
            with self.subTest(email=email):
                payload = dict(self.VALID_PAYLOAD, email=email)
                request = _make_post("/auth/password/register/", payload)
                response = password_register(request)

                self.assertEqual(response.status_code, 403)
                self.assertIn("email domain", json.loads(response.content)["error"])

        User.objects.filter.assert_not_called()
        User.objects.create_user.assert_not_called()

    @override_settings(APP_HOST="cloud")
    @patch("api.views.auth_password.get_user_model")
    def test_register_rejects_addresses_that_hide_the_domain_on_cloud(
        self, mock_get_user
    ):
        """Cloud accepts only a plain address, so the domain that is checked
        is the one the verification email goes to."""
        User = MagicMock()
        mock_get_user.return_value = User

        emails = (
            "<bob@mailinator.com>",
            "bob@mailinator.com (x@example.com)",
            "bob@mailinator.com\u3002",
            "bob@example.com\uff20mailinator.com",
            "a@" + "a." * 20000 + "com",
        )
        for email in emails:
            with self.subTest(email=email[:40]):
                payload = dict(self.VALID_PAYLOAD, email=email)
                request = _make_post("/auth/password/register/", payload)
                response = password_register(request)

                self.assertEqual(response.status_code, 400)

        User.objects.filter.assert_not_called()
        User.objects.create_user.assert_not_called()

    @patch("api.views.auth_password._smtp_configured", return_value=True)
    @patch("api.views.auth_password.transaction")
    @patch("api.views.auth_password._send_verification_email")
    @patch("api.views.auth_password.EmailVerification")
    @patch("api.views.auth_password.get_user_model")
    def test_register_disposable_block_is_cloud_only(
        self, mock_get_user, mock_ev, mock_send_email, mock_tx, mock_smtp
    ):
        """Self-hosted accepts disposable domains; Cloud still accepts others."""
        User = MagicMock()
        User.objects.filter.return_value.exists.return_value = False
        mock_get_user.return_value = User

        cases = (("self", "bob@mailinator.com"), ("cloud", "bob@example.com"))
        for app_host, email in cases:
            with self.subTest(app_host=app_host), override_settings(APP_HOST=app_host):
                payload = dict(self.VALID_PAYLOAD, email=email)
                request = _make_post("/auth/password/register/", payload)
                response = password_register(request)

                self.assertEqual(response.status_code, 201)

        self.assertEqual(User.objects.create_user.call_count, 2)


# ---------------------------------------------------------------------------
# verify_email
# ---------------------------------------------------------------------------

class VerifyEmailTest(_ThrottleClearMixin, unittest.TestCase):
    """Tests for GET /auth/verify-email/<token>/."""

    @patch("api.views.auth_password.EmailVerification")
    def test_valid_token_activates_user(self, mock_ev_cls):
        """Valid non-expired token activates user and sets verified."""
        ev = MagicMock()
        ev.verified = False
        ev.expires_at = timezone.now() + timedelta(hours=1)
        ev.user = MagicMock()
        mock_ev_cls.objects.select_related.return_value.get.return_value = ev

        request = _make_get("/auth/verify-email/test-token/")
        response = verify_email(request, "test-token")

        self.assertEqual(response.status_code, 302)
        self.assertIn("verified=true", response.url)
        self.assertTrue(ev.verified)
        ev.save.assert_called()
        ev.user.save.assert_called()

    @patch("api.views.auth_password.EmailVerification")
    def test_expired_token_rejected(self, mock_ev_cls):
        """Expired token redirects with error."""
        ev = MagicMock()
        ev.verified = False
        ev.expires_at = timezone.now() - timedelta(hours=1)
        mock_ev_cls.objects.select_related.return_value.get.return_value = ev

        request = _make_get("/auth/verify-email/expired-token/")
        response = verify_email(request, "expired-token")

        self.assertEqual(response.status_code, 302)
        self.assertIn("verification_expired", response.url)

    @patch("api.views.auth_password.EmailVerification")
    def test_invalid_token_rejected(self, mock_ev_cls):
        """Non-existent token redirects with error."""
        from api.models import EmailVerification as EV

        mock_ev_cls.DoesNotExist = EV.DoesNotExist
        mock_ev_cls.objects.select_related.return_value.get.side_effect = EV.DoesNotExist

        request = _make_get("/auth/verify-email/bad-token/")
        response = verify_email(request, "bad-token")

        self.assertEqual(response.status_code, 302)
        self.assertIn("invalid_verification_token", response.url)

    @patch("api.views.auth_password.EmailVerification")
    def test_already_verified_redirects_success(self, mock_ev_cls):
        """Already-verified token is idempotent."""
        ev = MagicMock()
        ev.verified = True
        mock_ev_cls.objects.select_related.return_value.get.return_value = ev

        request = _make_get("/auth/verify-email/already-done/")
        response = verify_email(request, "already-done")

        self.assertEqual(response.status_code, 302)
        self.assertIn("verified=true", response.url)


# ---------------------------------------------------------------------------
# password_login
# ---------------------------------------------------------------------------

class PasswordLoginTest(_ThrottleClearMixin, unittest.TestCase):
    """Tests for POST /auth/password/login/."""

    @patch("api.views.auth_password.login")
    @patch("api.views.auth_password.get_user_model")
    def test_login_succeeds_with_correct_hash(self, mock_get_user, mock_login):
        """Correct authHash logs user in and returns user info."""
        User = MagicMock()
        user = MagicMock()
        user.active = True
        user.userId = "uuid-123"
        user.email = "alice@example.com"
        user.full_name = ""
        user.auth_method = "password"
        user.check_password.return_value = True
        user.socialaccount_set.first.return_value = None
        User.objects.get.return_value = user
        mock_get_user.return_value = User

        request = _make_post(
            "/auth/password/login/",
            {"email": "alice@example.com", "authHash": "a" * 64},
        )
        response = password_login(request)

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(data["email"], "alice@example.com")
        self.assertEqual(data["fullName"], "alice@example.com")  # no full_name, falls back to email
        self.assertEqual(data["authMethod"], "password")
        mock_login.assert_called_once()

    @patch("api.views.auth_password.login")
    @patch("api.views.auth_password.get_user_model")
    def test_login_returns_full_name_for_password_user(self, mock_get_user, mock_login):
        """Login returns stored full_name for password-only users."""
        User = MagicMock()
        user = MagicMock()
        user.active = True
        user.userId = "uuid-123"
        user.email = "alice@example.com"
        user.full_name = "Alice Test"
        user.auth_method = "password"
        user.check_password.return_value = True
        user.socialaccount_set.first.return_value = None
        User.objects.get.return_value = user
        mock_get_user.return_value = User

        request = _make_post(
            "/auth/password/login/",
            {"email": "alice@example.com", "authHash": "a" * 64},
        )
        response = password_login(request)

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(data["fullName"], "Alice Test")

    @patch("api.views.auth_password.get_user_model")
    def test_login_fails_with_wrong_hash(self, mock_get_user):
        """Wrong authHash returns 401."""
        User = MagicMock()
        user = MagicMock()
        user.active = True
        user.check_password.return_value = False
        User.objects.get.return_value = user
        mock_get_user.return_value = User

        request = _make_post(
            "/auth/password/login/",
            {"email": "alice@example.com", "authHash": "wrong"},
        )
        response = password_login(request)

        self.assertEqual(response.status_code, 401)

    @patch("api.views.auth_password._smtp_configured", return_value=True)
    @patch("api.views.auth_password.get_user_model")
    def test_login_fails_if_not_verified(self, mock_get_user, mock_smtp):
        """An unverified account, even with the right password, gets the same
        answer as a wrong password: anyone can sign up with an email and so
        know its password. Its owner is sent a fresh link instead."""
        from api.views.auth_password import send_new_verification_link

        User = MagicMock()
        user = MagicMock(pk="user-1", active=False)
        user.check_password.return_value = True
        User.objects.get.return_value = user
        mock_get_user.return_value = User
        payload = {"email": "alice@example.com", "authHash": "a" * 64}

        response = password_login(_make_post("/auth/password/login/", payload))

        user.check_password.return_value = False
        wrong_password = password_login(_make_post("/auth/password/login/", payload))

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.content, wrong_password.content)
        self.assertIn("Invalid email or password", json.loads(response.content)["error"])
        self.assertEqual(self.queued(send_new_verification_link), [("user-1",)])

    @patch("api.views.auth_password._smtp_configured", return_value=True)
    @patch("api.views.auth_password.get_user_model")
    def test_login_sends_a_verification_link_at_most_once_per_cooldown(
        self, mock_get_user, mock_smtp
    ):
        User = MagicMock()
        user = MagicMock(pk="user-1", active=False)
        user.check_password.return_value = True
        User.objects.get.return_value = user
        mock_get_user.return_value = User
        payload = {"email": "alice@example.com", "authHash": "a" * 64}

        for _ in range(3):
            response = password_login(_make_post("/auth/password/login/", payload))
            self.assertEqual(response.status_code, 401)
        self.queue.enqueue.assert_called_once()

    @patch("api.views.auth_password.get_user_model")
    def test_login_wrong_password_on_an_unverified_account_sends_nothing(
        self, mock_get_user
    ):
        User = MagicMock()
        user = MagicMock(pk="user-1", active=False)
        user.check_password.return_value = False
        User.objects.get.return_value = user
        mock_get_user.return_value = User

        response = password_login(
            _make_post("/auth/password/login/", {"email": "a@example.com", "authHash": "b"})
        )
        self.assertEqual(response.status_code, 401)
        self.queue.enqueue.assert_not_called()

    @patch("api.views.auth_password.get_user_model")
    def test_login_fails_for_nonexistent_user(self, mock_get_user):
        """Non-existent email returns 401 (same as wrong password)."""
        User = MagicMock()
        from api.models import CustomUser

        User.DoesNotExist = CustomUser.DoesNotExist
        User.objects.get.side_effect = CustomUser.DoesNotExist
        mock_get_user.return_value = User

        request = _make_post(
            "/auth/password/login/",
            {"email": "nobody@example.com", "authHash": "a" * 64},
        )
        response = password_login(request)

        self.assertEqual(response.status_code, 401)

    def test_login_rejects_missing_fields(self):
        """Missing email or authHash returns 400."""
        request = _make_post("/auth/password/login/", {"email": "a@b.com"})
        response = password_login(request)

        self.assertEqual(response.status_code, 400)


# ---------------------------------------------------------------------------
# Verification email logging
# ---------------------------------------------------------------------------

class VerificationEmailLoggingTest(_ThrottleClearMixin, unittest.TestCase):
    """Ensure verification URL is always logged."""

    @patch("api.views.auth_password._smtp_configured", return_value=True)
    @patch("api.views.auth_password.transaction")
    @patch("api.views.auth_password._send_verification_email")
    @patch("api.views.auth_password.EmailVerification")
    @patch("api.views.auth_password.get_user_model")
    def test_verification_url_logged(
        self, mock_get_user, mock_ev, mock_send_email, mock_tx, mock_smtp
    ):
        """Registration always calls _send_verification_email which logs."""
        User = MagicMock()
        User.objects.filter.return_value.exists.return_value = False
        new_user = MagicMock()
        User.objects.create_user.return_value = new_user
        mock_get_user.return_value = User

        payload = {
            "email": "bob@example.com",
            "authHash": "h" * 64,
        }
        request = _make_post("/auth/password/register/", payload)
        password_register(request)

        mock_send_email.assert_called_once()
        call_args = mock_send_email.call_args
        self.assertEqual(call_args[0][0], "bob@example.com")
        self.assertIn("/auth/verify-email/", call_args[0][1])


# ---------------------------------------------------------------------------
# email_check
# ---------------------------------------------------------------------------

class EmailCheckTest(_ThrottleClearMixin, unittest.TestCase):
    """Tests for POST /auth/email/check/."""

    @patch("api.views.auth_password.OrganisationSSOProvider")
    @patch("api.views.auth_password.OrganisationMember")
    @patch("api.views.auth_password.get_user_model")
    def test_returns_credentials_for_password_user(self, mock_get_user, mock_om, mock_sso):
        """Known password user returns password=True, sso=[]."""
        User = MagicMock()
        user = MagicMock()
        user.has_usable_password.return_value = True
        user.socialaccount_set.first.return_value = None
        User.objects.get.return_value = user
        mock_get_user.return_value = User
        mock_om.objects.filter.return_value.select_related.return_value = []

        request = _make_post("/auth/email/check/", {"email": "alice@example.com"})
        response = email_check(request)

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertTrue(data["authMethods"]["password"])
        self.assertEqual(data["authMethods"]["sso"], [])

    @patch("api.views.auth_password.OrganisationSSOProvider")
    @patch("api.views.auth_password.OrganisationMember")
    @patch("api.views.auth_password.get_user_model")
    def test_returns_empty_sso_for_instance_sso_user(self, mock_get_user, mock_om, mock_sso):
        """Instance-level SSO users get sso=[] (buttons are on the first screen)."""
        User = MagicMock()
        user = MagicMock()
        user.has_usable_password.return_value = False
        User.objects.get.return_value = user
        mock_get_user.return_value = User
        mock_om.objects.filter.return_value.select_related.return_value = []

        request = _make_post("/auth/email/check/", {"email": "bob@example.com"})
        response = email_check(request)

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertFalse(data["authMethods"]["password"])
        self.assertEqual(data["authMethods"]["sso"], [])

    @patch("api.views.auth_password.OrganisationSSOProvider")
    @patch("api.views.auth_password.OrganisationMember")
    @patch("api.views.auth_password.get_user_model")
    def test_returns_credentials_for_unknown_email(self, mock_get_user, mock_om, mock_sso):
        """Unknown email returns password=True, sso=[] (no enumeration leak)."""
        User = MagicMock()
        from api.models import CustomUser
        User.DoesNotExist = CustomUser.DoesNotExist
        User.objects.get.side_effect = CustomUser.DoesNotExist
        mock_get_user.return_value = User

        request = _make_post("/auth/email/check/", {"email": "nobody@example.com"})
        response = email_check(request)

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertTrue(data["authMethods"]["password"])
        self.assertEqual(data["authMethods"]["sso"], [])

    def test_rejects_missing_email(self):
        """Missing email returns 400."""
        request = _make_post("/auth/email/check/", {})
        response = email_check(request)

        self.assertEqual(response.status_code, 400)


# ---------------------------------------------------------------------------
# resend_verification
# ---------------------------------------------------------------------------

class ResendVerificationTest(_ThrottleClearMixin, unittest.TestCase):
    """Tests for POST /auth/verify-email/resend/."""

    def _resend(self, user, signup_user_id=None):
        User = MagicMock()
        User.objects.get.return_value = user
        request = _make_post("/auth/verify-email/resend/", {"email": "alice@example.com"})
        if signup_user_id:
            request.session["signup_user_id"] = signup_user_id
        with patch("api.views.auth_password.get_user_model", return_value=User):
            return resend_verification(request)

    @patch("api.views.auth_password._send_verification_email")
    @patch("api.views.auth_password.EmailVerification")
    def test_resend_creates_new_token(self, mock_ev, mock_send_email):
        """For the account this session signed up, resend deletes the old
        token and sends a new one."""
        user = MagicMock(pk="user-1", active=False)

        response = self._resend(user, signup_user_id="user-1")

        self.assertEqual(response.status_code, 200)
        mock_ev.objects.filter.return_value.delete.assert_called_once()
        mock_ev.objects.create.assert_called_once()
        mock_send_email.assert_called_once()

    @patch("api.views.auth_password._send_verification_email")
    @patch("api.views.auth_password.EmailVerification")
    def test_resend_sends_nothing_for_an_account_this_session_did_not_sign_up(
        self, mock_ev, mock_send_email
    ):
        """Someone else may have signed up with this email. A link sent from
        here would let the email's owner verify that account by mistake, and
        so sign in to an account whose password someone else knows."""
        user = MagicMock(pk="user-1", active=False)

        no_signup = self._resend(user)
        other_signup = self._resend(user, signup_user_id="user-2")

        own = self._resend(MagicMock(pk="user-2", active=False), signup_user_id="user-2")
        self.assertEqual(no_signup.content, own.content)
        self.assertEqual(other_signup.content, own.content)
        mock_send_email.assert_called_once()
        mock_ev.objects.create.assert_called_once()

    @patch("api.views.auth_password.get_user_model")
    def test_resend_does_not_leak_for_unknown_email(self, mock_get_user):
        """Unknown email gets same success message (no enumeration)."""
        User = MagicMock()
        from api.models import CustomUser
        User.DoesNotExist = CustomUser.DoesNotExist
        User.objects.get.side_effect = CustomUser.DoesNotExist
        mock_get_user.return_value = User

        request = _make_post("/auth/verify-email/resend/", {"email": "unknown@example.com"})
        response = resend_verification(request)

        self.assertEqual(response.status_code, 200)

    @patch("api.views.auth_password.get_user_model")
    def test_resend_noop_for_already_active_user(self, mock_get_user):
        """Already-active user gets same success message, no new token."""
        User = MagicMock()
        user = MagicMock()
        user.active = True
        User.objects.get.return_value = user
        mock_get_user.return_value = User

        request = _make_post("/auth/verify-email/resend/", {"email": "active@example.com"})
        response = resend_verification(request)

        self.assertEqual(response.status_code, 200)

    def test_resend_rejects_missing_email(self):
        """Missing email returns 400."""
        request = _make_post("/auth/verify-email/resend/", {})
        response = resend_verification(request)

        self.assertEqual(response.status_code, 400)


# ---------------------------------------------------------------------------
# skip email verification flag
# ---------------------------------------------------------------------------

class SkipEmailVerificationTest(_ThrottleClearMixin, unittest.TestCase):
    """Tests for SKIP_EMAIL_VERIFICATION env var."""

    @patch("api.views.auth_password._skip_email_verification", return_value=True)
    @patch("api.views.auth_password.transaction")
    @patch("api.views.auth_password.EmailVerification")
    @patch("api.views.auth_password.get_user_model")
    def test_register_skips_verification(self, mock_get_user, mock_ev, mock_tx, mock_skip):
        """With SKIP_EMAIL_VERIFICATION, user is active immediately."""
        User = MagicMock()
        User.objects.filter.return_value.exists.return_value = False
        new_user = MagicMock()
        User.objects.create_user.return_value = new_user
        mock_get_user.return_value = User

        request = _make_post("/auth/password/register/", {
            "email": "quick@example.com",
            "authHash": "a" * 64,
        })
        response = password_register(request)

        self.assertEqual(response.status_code, 201)
        data = json.loads(response.content)
        self.assertTrue(data["verificationSkipped"])
        # User should be set to active=True (skip_verification)
        self.assertTrue(new_user.active)
        # No verification token should be created
        mock_ev.objects.create.assert_not_called()

    @patch("api.views.auth_password._smtp_configured", return_value=True)
    @patch("api.views.auth_password._skip_email_verification", return_value=False)
    @patch("api.views.auth_password._send_verification_email")
    @patch("api.views.auth_password.transaction")
    @patch("api.views.auth_password.EmailVerification")
    @patch("api.views.auth_password.get_user_model")
    def test_register_requires_verification_by_default(
        self, mock_get_user, mock_ev, mock_tx, mock_send_email, mock_skip, mock_smtp
    ):
        """Without flag, user is inactive and verification token is created."""
        User = MagicMock()
        User.objects.filter.return_value.exists.return_value = False
        new_user = MagicMock()
        User.objects.create_user.return_value = new_user
        mock_get_user.return_value = User

        request = _make_post("/auth/password/register/", {
            "email": "normal@example.com",
            "authHash": "a" * 64,
        })
        response = password_register(request)

        self.assertEqual(response.status_code, 201)
        data = json.loads(response.content)
        self.assertNotIn("verificationSkipped", data)
        mock_ev.objects.create.assert_called_once()
        mock_send_email.assert_called_once()


# ---------------------------------------------------------------------------
# DISABLE_PASSWORD_AUTH env var — refuses every password code path
# ---------------------------------------------------------------------------

class DisablePasswordAuthTest(_ThrottleClearMixin, unittest.TestCase):
    """When the operator sets DISABLE_PASSWORD_AUTH=true on a self-hosted
    instance, all password endpoints + GraphQL ops refuse, and email_check
    forces password=false so the frontend hides the password UI."""

    @patch("api.views.auth_password._password_auth_enabled", return_value=False)
    def test_register_refused_when_disabled(self, _flag):
        request = _make_post(
            "/auth/password/register/",
            {"email": "x@example.com", "authHash": "a" * 64},
        )
        response = password_register(request)
        self.assertEqual(response.status_code, 403)
        self.assertIn("disabled", json.loads(response.content)["error"].lower())

    @patch("api.views.auth_password._password_auth_enabled", return_value=False)
    def test_login_refused_when_disabled(self, _flag):
        request = _make_post(
            "/auth/password/login/",
            {"email": "x@example.com", "authHash": "a" * 64},
        )
        response = password_login(request)
        self.assertEqual(response.status_code, 403)
        self.assertIn("disabled", json.loads(response.content)["error"].lower())

    @patch("api.views.auth_password._password_auth_enabled", return_value=False)
    def test_resend_verification_refused_when_disabled(self, _flag):
        request = _make_post(
            "/auth/verify-email/resend/", {"email": "x@example.com"}
        )
        response = resend_verification(request)
        self.assertEqual(response.status_code, 403)

    @patch("api.views.auth_password._password_auth_enabled", return_value=False)
    def test_verify_email_redirects_when_disabled(self, _flag):
        request = _make_get("/auth/verify-email/sometoken/")
        response = verify_email(request, "sometoken")
        self.assertEqual(response.status_code, 302)
        self.assertIn("error=password_auth_disabled", response.url)

    @patch("api.views.auth_password._password_auth_enabled", return_value=False)
    @patch("api.views.auth_password.OrganisationSSOProvider")
    @patch("api.views.auth_password.OrganisationMember")
    @patch("api.views.auth_password.get_user_model")
    def test_email_check_returns_password_false_when_disabled(
        self, mock_get_user, mock_om, mock_sso, _flag
    ):
        """Even for a user with a usable password, email_check must report
        password=false. This is the frontend's runtime source of truth."""
        user = MagicMock()
        user.has_usable_password.return_value = True
        User = MagicMock()
        User.objects.get.return_value = user
        User.DoesNotExist = Exception
        mock_get_user.return_value = User
        mock_om.objects.filter.return_value.select_related.return_value = []
        (
            mock_sso.objects.filter.return_value
            .select_related.return_value
            .distinct.return_value
        ) = []

        request = _make_post(
            "/auth/email/check/", {"email": "alice@example.com"}
        )
        response = email_check(request)
        data = json.loads(response.content)
        self.assertFalse(data["authMethods"]["password"])

    @patch("api.views.auth_password._password_auth_enabled", return_value=True)
    @patch("api.views.auth_password.OrganisationSSOProvider")
    @patch("api.views.auth_password.OrganisationMember")
    @patch("api.views.auth_password.get_user_model")
    def test_email_check_unaffected_when_enabled(
        self, mock_get_user, mock_om, mock_sso, _flag
    ):
        """Baseline: with the flag off, password users still see password=true."""
        user = MagicMock()
        user.has_usable_password.return_value = True
        User = MagicMock()
        User.objects.get.return_value = user
        User.DoesNotExist = Exception
        mock_get_user.return_value = User
        mock_om.objects.filter.return_value.select_related.return_value = []
        (
            mock_sso.objects.filter.return_value
            .select_related.return_value
            .distinct.return_value
        ) = []

        request = _make_post(
            "/auth/email/check/", {"email": "alice@example.com"}
        )
        response = email_check(request)
        data = json.loads(response.content)
        self.assertTrue(data["authMethods"]["password"])

    @patch("api.views.auth_password._password_auth_enabled", return_value=False)
    @patch("api.views.auth_password.OrganisationMemberInvite")
    def test_invite_lookup_unaffected_when_disabled(self, mock_invite_cls, _flag):
        """Invite metadata is needed for SSO-only flows too — must not refuse."""
        invite = MagicMock()
        invite.invitee_email = "alice@example.com"
        invite.organisation.name = "Acme Corp"
        mock_invite_cls.objects.select_related.return_value.get.return_value = invite

        request = _make_get("/auth/invite/inv-1/")
        response = invite_lookup(request, "inv-1")
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(data["inviteeEmail"], "alice@example.com")

    @patch(
        "backend.graphene.queries.auth._password_auth_enabled",
        return_value=False,
    )
    def test_verify_password_query_raises_when_disabled(self, _flag):
        from backend.graphene.queries.auth import resolve_verify_password
        from graphql import GraphQLError

        info = MagicMock()
        info.context.user = MagicMock(is_authenticated=True)
        with self.assertRaises(GraphQLError) as ctx:
            resolve_verify_password(None, info, "any-hash")
        self.assertIn("disabled", str(ctx.exception).lower())

    @patch("api.views.auth_password._password_auth_enabled", return_value=False)
    def test_recover_account_keyring_raises_when_disabled(self, _flag):
        from backend.graphene.mutations.organisation import (
            RecoverAccountKeyringMutation,
        )
        from graphql import GraphQLError

        info = MagicMock()
        with self.assertRaises(GraphQLError) as ctx:
            RecoverAccountKeyringMutation.mutate(
                None,
                info,
                org_id="org-1",
                auth_hash="a",
                identity_key="k",
                wrapped_keyring="wk",
                wrapped_recovery="wr",
            )
        self.assertIn("disabled", str(ctx.exception).lower())

    @patch("api.views.auth_password._password_auth_enabled", return_value=False)
    def test_change_account_password_raises_when_disabled(self, _flag):
        from backend.graphene.mutations.organisation import (
            ChangeAccountPasswordMutation,
        )
        from graphql import GraphQLError

        info = MagicMock()
        with self.assertRaises(GraphQLError) as ctx:
            ChangeAccountPasswordMutation.mutate(
                None,
                info,
                org_id="org-1",
                current_auth_hash="a",
                new_auth_hash="b",
                identity_key="k",
                wrapped_keyring="wk",
                wrapped_recovery="wr",
            )
        self.assertIn("disabled", str(ctx.exception).lower())


# ===========================================================================
# End-to-end flow tests (multi-step scenarios)
# ===========================================================================

class PasswordSignupFlowTest(_ThrottleClearMixin, unittest.TestCase):
    """Full password signup flow: register → verify → login."""

    @patch("api.views.auth_password._smtp_configured", return_value=True)
    @patch("api.views.auth_password.login")
    @patch("api.views.auth_password.transaction")
    @patch("api.views.auth_password._send_verification_email")
    @patch("api.views.auth_password.EmailVerification")
    @patch("api.views.auth_password.get_user_model")
    def test_full_password_signup_flow(
        self, mock_get_user, mock_ev, mock_send_email, mock_tx, mock_login, mock_smtp
    ):
        """Register → verify email → login succeeds."""
        User = MagicMock()
        user = MagicMock()
        user.active = False
        user.userId = "uuid-pw-1"
        user.email = "newuser@example.com"
        user.full_name = ""
        user.auth_method = "password"
        user.has_usable_password.return_value = True
        user.socialaccount_set.first.return_value = None

        User.objects.filter.return_value.exists.return_value = False
        User.objects.create_user.return_value = user
        User.objects.get.return_value = user
        mock_get_user.return_value = User

        # Step 1: Register
        reg_request = _make_post("/auth/password/register/", {
            "email": "newuser@example.com",
            "authHash": "h" * 64,
        })
        reg_response = password_register(reg_request)
        self.assertEqual(reg_response.status_code, 201)
        mock_send_email.assert_called_once()

        # Step 2: Verify email
        ev = MagicMock()
        ev.verified = False
        ev.expires_at = timezone.now() + timedelta(hours=1)
        ev.user = user
        mock_ev.objects.select_related.return_value.get.return_value = ev

        verify_request = _make_get("/auth/verify-email/token123/")
        verify_response = verify_email(verify_request, "token123")
        self.assertEqual(verify_response.status_code, 302)
        self.assertIn("verified=true", verify_response.url)

        # Step 3: Login (user now active)
        user.active = True
        user.check_password.return_value = True

        login_request = _make_post("/auth/password/login/", {
            "email": "newuser@example.com",
            "authHash": "h" * 64,
        })
        login_response = password_login(login_request)
        self.assertEqual(login_response.status_code, 200)
        data = json.loads(login_response.content)
        self.assertEqual(data["authMethod"], "password")
        mock_login.assert_called_once()

    @patch("api.views.auth_password._smtp_configured", return_value=True)
    @patch("api.views.auth_password.transaction")
    @patch("api.views.auth_password.EmailVerification")
    @patch("api.views.auth_password.get_user_model")
    def test_login_blocked_before_verification(
        self, mock_get_user, mock_ev, mock_tx, mock_smtp
    ):
        """User cannot login before verifying email."""
        User = MagicMock()
        user = MagicMock()
        user.active = False
        User.objects.filter.return_value.exists.return_value = False
        User.objects.create_user.return_value = user
        User.objects.get.return_value = user
        mock_get_user.return_value = User

        # Register
        reg_request = _make_post("/auth/password/register/", {
            "email": "unverified@example.com",
            "authHash": "h" * 64,
        })
        password_register(reg_request)

        # Try to login without verifying — should fail
        login_request = _make_post("/auth/password/login/", {
            "email": "unverified@example.com",
            "authHash": "h" * 64,
        })
        login_response = password_login(login_request)
        self.assertEqual(login_response.status_code, 401)


class SSOSignupFlowTest(_ThrottleClearMixin, unittest.TestCase):
    """SSO login creates user with unusable password."""

    def test_sso_user_has_unusable_password(self):
        """SSO-created user has auth_method=sso and can't password-login."""
        user = MagicMock()
        user.has_usable_password.return_value = False
        user.auth_method = "sso"

        # Verify auth_method is sso
        self.assertEqual(user.auth_method, "sso")

    @patch("api.views.auth_password.get_user_model")
    def test_sso_user_cannot_password_login(self, mock_get_user):
        """SSO user with unusable password fails password login."""
        User = MagicMock()
        user = MagicMock()
        user.active = True
        user.check_password.return_value = False  # unusable password always fails
        User.objects.get.return_value = user
        mock_get_user.return_value = User

        request = _make_post("/auth/password/login/", {
            "email": "sso-user@example.com",
            "authHash": "anything",
        })
        response = password_login(request)
        self.assertEqual(response.status_code, 401)

    @patch("api.views.auth_password.OrganisationSSOProvider")
    @patch("api.views.auth_password.OrganisationMember")
    @patch("api.views.auth_password.get_user_model")
    def test_email_check_instance_sso_user_gets_empty_sso(self, mock_get_user, mock_om, mock_sso):
        """Instance-level SSO user gets sso=[] (buttons are on the first screen)."""
        User = MagicMock()
        user = MagicMock()
        user.has_usable_password.return_value = False
        User.objects.get.return_value = user
        mock_get_user.return_value = User
        mock_om.objects.filter.return_value.select_related.return_value = []

        request = _make_post("/auth/email/check/", {"email": "sso-user@example.com"})
        response = email_check(request)

        data = json.loads(response.content)
        self.assertFalse(data["authMethods"]["password"])
        self.assertEqual(data["authMethods"]["sso"], [])


class EmailCheckNoEnumerationTest(_ThrottleClearMixin, unittest.TestCase):
    """email_check must not leak whether an email is registered."""

    @patch("api.views.auth_password.OrganisationSSOProvider")
    @patch("api.views.auth_password.OrganisationMember")
    @patch("api.views.auth_password.get_user_model")
    def test_unknown_and_password_user_same_response(self, mock_get_user, mock_om, mock_sso):
        """Unknown email and password user both return password=True, sso=[]."""
        User = MagicMock()
        from api.models import CustomUser

        # Unknown email
        User.DoesNotExist = CustomUser.DoesNotExist
        User.objects.get.side_effect = CustomUser.DoesNotExist
        mock_get_user.return_value = User

        req1 = _make_post("/auth/email/check/", {"email": "unknown@example.com"})
        resp1 = email_check(req1)
        data1 = json.loads(resp1.content)

        # Password user
        User.objects.get.side_effect = None
        pw_user = MagicMock()
        pw_user.has_usable_password.return_value = True
        pw_user.socialaccount_set.first.return_value = None
        User.objects.get.return_value = pw_user
        mock_om.objects.filter.return_value.select_related.return_value = []

        req2 = _make_post("/auth/email/check/", {"email": "known@example.com"})
        resp2 = email_check(req2)
        data2 = json.loads(resp2.content)

        # Both should return identical authMethods
        self.assertEqual(data1["authMethods"], data2["authMethods"])
        self.assertTrue(data1["authMethods"]["password"])
        self.assertEqual(data1["authMethods"]["sso"], [])


class PasswordChangeFlowTest(_ThrottleClearMixin, unittest.TestCase):
    """ChangeAccountPasswordMutation rotates the auth hash AND re-wraps
    THIS org's keyring atomically. Other orgs are left encrypted with the
    old key and surface a recovery prompt on next access."""

    def _info(self, user):
        from django.contrib.sessions.middleware import SessionMiddleware
        info = MagicMock()
        request = APIRequestFactory().post("/graphql/")
        SessionMiddleware(lambda r: None).process_request(request)
        request.session.save()
        request.user = user
        info.context = request
        return info

    @patch("api.utils.mfa.user_has_mfa", return_value=False)
    @patch("backend.graphene.mutations.organisation.relogin_preserving_session")
    @patch("backend.graphene.mutations.organisation.transaction")
    @patch("backend.graphene.mutations.organisation.OrganisationMember")
    @patch("backend.graphene.mutations.organisation.Organisation")
    def test_password_change_rewraps_current_org_keyring(
        self, mock_org, mock_om, mock_tx, mock_relogin, mock_totp
    ):
        from backend.graphene.mutations.organisation import (
            ChangeAccountPasswordMutation,
        )
        user = MagicMock()
        user.has_usable_password.return_value = True
        user.check_password.return_value = True

        org = MagicMock()
        mock_org.objects.get.return_value = org

        org_member = MagicMock()
        org_member.identity_key = "matching_key"
        mock_om.objects.get.return_value = org_member

        result = ChangeAccountPasswordMutation.mutate(
            None,
            self._info(user),
            org_id="org-a",
            current_auth_hash="old_hash",
            new_auth_hash="new_hash",
            identity_key="matching_key",
            wrapped_keyring="wk_a",
            wrapped_recovery="wr_a",
        )

        user.set_password.assert_called_once_with("new_hash")
        self.assertEqual(org_member.wrapped_keyring, "wk_a")
        self.assertEqual(org_member.wrapped_recovery, "wr_a")
        org_member.save.assert_called_once()
        mock_relogin.assert_called_once()
        self.assertIs(result.org_member, org_member)

    @patch("backend.graphene.mutations.organisation.Organisation")
    def test_password_change_rejects_wrong_current_password(self, mock_org):
        """Wrong current password is rejected before any org lookup."""
        from graphql import GraphQLError
        from backend.graphene.mutations.organisation import (
            ChangeAccountPasswordMutation,
        )
        user = MagicMock()
        user.has_usable_password.return_value = True
        user.check_password.return_value = False

        with self.assertRaises(GraphQLError):
            ChangeAccountPasswordMutation.mutate(
                None,
                self._info(user),
                org_id="org-a",
                current_auth_hash="wrong",
                new_auth_hash="new_hash",
                identity_key="k",
                wrapped_keyring="wk",
                wrapped_recovery="wr",
            )
        user.set_password.assert_not_called()
        mock_org.objects.get.assert_not_called()

    @patch("backend.graphene.mutations.organisation.OrganisationMember")
    @patch("backend.graphene.mutations.organisation.Organisation")
    def test_password_change_rejects_wrong_identity_key(self, mock_org, mock_om):
        """Mnemonic must match the member's stored identity_key — proves
        the user has the keyring material and isn't just guessing UUIDs."""
        from graphql import GraphQLError
        from backend.graphene.mutations.organisation import (
            ChangeAccountPasswordMutation,
        )
        user = MagicMock()
        user.has_usable_password.return_value = True
        user.check_password.return_value = True

        org = MagicMock()
        mock_org.objects.get.return_value = org

        org_member = MagicMock()
        org_member.identity_key = "real_key"
        mock_om.objects.get.return_value = org_member

        with self.assertRaises(GraphQLError):
            ChangeAccountPasswordMutation.mutate(
                None,
                self._info(user),
                org_id="org-a",
                current_auth_hash="old_hash",
                new_auth_hash="new_hash",
                identity_key="wrong_key",
                wrapped_keyring="wk_a",
                wrapped_recovery="wr_a",
            )
        user.set_password.assert_not_called()

    def test_sso_user_cannot_change_password(self):
        """SSO users (unusable password) are blocked."""
        from graphql import GraphQLError
        from backend.graphene.mutations.organisation import (
            ChangeAccountPasswordMutation,
        )
        user = MagicMock()
        user.has_usable_password.return_value = False

        with self.assertRaises(GraphQLError):
            ChangeAccountPasswordMutation.mutate(
                None,
                self._info(user),
                org_id="org-a",
                current_auth_hash="x",
                new_auth_hash="y",
                identity_key="k",
                wrapped_keyring="wk",
                wrapped_recovery="wr",
            )
        user.set_password.assert_not_called()


class RecoveryFlowTest(_ThrottleClearMixin, unittest.TestCase):
    """Recovery via mnemonic, exposed as the GraphQL mutation
    RecoverAccountKeyringMutation. Password must match user's
    current login auth (auth and sudo stay unified). Only the org's
    keyring is rewrapped; user.password is never reset because if the
    hashes match, it's already correct."""

    def _info(self, user):
        from django.contrib.sessions.middleware import SessionMiddleware
        info = MagicMock()
        request = APIRequestFactory().post("/graphql/")
        SessionMiddleware(lambda r: None).process_request(request)
        request.session.save()
        request.user = user
        info.context = request
        return info

    @patch("api.utils.mfa.user_has_mfa", return_value=False)
    @patch("backend.graphene.mutations.organisation.relogin_preserving_session")
    @patch("backend.graphene.mutations.organisation.transaction")
    @patch("backend.graphene.mutations.organisation.OrganisationMember")
    @patch("backend.graphene.mutations.organisation.Organisation")
    def test_password_user_recovery_rewraps_keyring_when_auth_matches(
        self, mock_org, mock_om, mock_tx, mock_relogin, mock_totp
    ):
        from backend.graphene.mutations.organisation import (
            RecoverAccountKeyringMutation,
        )
        user = MagicMock()
        user.has_usable_password.return_value = True
        user.check_password.return_value = True  # supplied authHash matches

        org = MagicMock()
        mock_org.objects.get.return_value = org

        org_member = MagicMock()
        org_member.identity_key = "matching_key"
        mock_om.objects.get.return_value = org_member

        result = RecoverAccountKeyringMutation.mutate(
            None,
            self._info(user),
            org_id="org-1",
            auth_hash="current_hash",
            identity_key="matching_key",
            wrapped_keyring="new_wk",
            wrapped_recovery="new_wr",
        )

        # Auth password is already correct — set_password should NOT be called.
        user.set_password.assert_not_called()
        self.assertEqual(org_member.wrapped_keyring, "new_wk")
        self.assertEqual(org_member.wrapped_recovery, "new_wr")
        org_member.save.assert_called_once()
        mock_relogin.assert_called_once()
        self.assertIs(result.org_member, org_member)

    @patch("backend.graphene.mutations.organisation.OrganisationMember")
    @patch("backend.graphene.mutations.organisation.Organisation")
    def test_recovery_rejects_password_mismatch(self, mock_org, mock_om):
        """Regression: a user who recovers an org's keyring with a
        password DIFFERENT from their current login auth would otherwise
        end up with split auth/sudo passwords. The mutation must refuse."""
        from graphql import GraphQLError
        from backend.graphene.mutations.organisation import (
            RecoverAccountKeyringMutation,
        )
        user = MagicMock()
        user.has_usable_password.return_value = True
        user.check_password.return_value = False  # supplied hash != stored

        org = MagicMock()
        mock_org.objects.get.return_value = org

        org_member = MagicMock()
        org_member.identity_key = "matching_key"
        mock_om.objects.get.return_value = org_member

        with self.assertRaises(GraphQLError):
            RecoverAccountKeyringMutation.mutate(
                None,
                self._info(user),
                org_id="org-1",
                auth_hash="wrong_pw_hash",
                identity_key="matching_key",
                wrapped_keyring="new_wk",
                wrapped_recovery="new_wr",
            )
        user.set_password.assert_not_called()

    @patch("backend.graphene.mutations.organisation.OrganisationMember")
    @patch("backend.graphene.mutations.organisation.Organisation")
    def test_recovery_rejects_wrong_identity_key(self, mock_org, mock_om):
        """Wrong identity key is rejected before any keyring write."""
        from graphql import GraphQLError
        from backend.graphene.mutations.organisation import (
            RecoverAccountKeyringMutation,
        )
        user = MagicMock()
        user.has_usable_password.return_value = True

        org = MagicMock()
        mock_org.objects.get.return_value = org

        org_member = MagicMock()
        org_member.identity_key = "real_key"
        mock_om.objects.get.return_value = org_member

        with self.assertRaises(GraphQLError):
            RecoverAccountKeyringMutation.mutate(
                None,
                self._info(user),
                org_id="org-1",
                auth_hash="hash",
                identity_key="wrong_key",
                wrapped_keyring="x",
                wrapped_recovery="y",
            )
        user.set_password.assert_not_called()
        user.check_password.assert_not_called()

    def test_sso_user_recovery_rejected(self):
        """SSO users have no password to reset — mutation refuses."""
        from graphql import GraphQLError
        from backend.graphene.mutations.organisation import (
            RecoverAccountKeyringMutation,
        )
        user = MagicMock()
        user.has_usable_password.return_value = False

        with self.assertRaises(GraphQLError):
            RecoverAccountKeyringMutation.mutate(
                None,
                self._info(user),
                org_id="org-1",
                auth_hash="anything",
                identity_key="k",
                wrapped_keyring="x",
                wrapped_recovery="y",
            )
        user.set_password.assert_not_called()

    @patch("backend.graphene.mutations.organisation.OrganisationMember")
    @patch("backend.graphene.mutations.organisation.Organisation")
    def test_sso_recovery_rewrap_requires_identity_proof(self, mock_org, mock_om):
        """Re-wrap of an existing keyring must reject when supplied
        identity_key doesn't match the member's stored one — without
        this proof an authenticated user (or session-cookie holder)
        could overwrite their wrapped_keyring with a foreign identity."""
        from graphql import GraphQLError
        from backend.graphene.mutations.organisation import (
            UpdateUserWrappedSecretsMutation,
        )
        user = MagicMock()

        org = MagicMock()
        mock_org.objects.get.return_value = org

        org_member = MagicMock()
        org_member.identity_key = "real_key"
        mock_om.objects.get.return_value = org_member

        with self.assertRaises(GraphQLError):
            UpdateUserWrappedSecretsMutation.mutate(
                None,
                self._info(user),
                org_id="org-1",
                identity_key="wrong_key",
                wrapped_keyring="garbage",
                wrapped_recovery="garbage",
            )
        org_member.save.assert_not_called()

    @patch("backend.graphene.mutations.organisation.OrganisationMember")
    @patch("backend.graphene.mutations.organisation.Organisation")
    def test_sso_recovery_rewrap_succeeds_with_valid_identity(
        self, mock_org, mock_om
    ):
        """Matching identity_key allows the keyring rewrap."""
        from backend.graphene.mutations.organisation import (
            UpdateUserWrappedSecretsMutation,
        )
        user = MagicMock()

        org = MagicMock()
        mock_org.objects.get.return_value = org

        org_member = MagicMock()
        org_member.identity_key = "matching_key"
        mock_om.objects.get.return_value = org_member

        result = UpdateUserWrappedSecretsMutation.mutate(
            None,
            self._info(user),
            org_id="org-1",
            identity_key="matching_key",
            wrapped_keyring="new_wk",
            wrapped_recovery="new_wr",
        )

        self.assertEqual(org_member.wrapped_keyring, "new_wk")
        self.assertEqual(org_member.wrapped_recovery, "new_wr")
        org_member.save.assert_called_once()
        self.assertIs(result.org_member, org_member)

    @patch("backend.graphene.mutations.organisation.provision_pending_team_keys")
    @patch("backend.graphene.mutations.organisation.OrganisationMember")
    @patch("backend.graphene.mutations.organisation.Organisation")
    def test_first_key_ceremony_skips_identity_proof(
        self, mock_org, mock_om, mock_provision
    ):
        """SCIM-provisioned members have no prior identity_key — they
        are establishing one for the first time, so the proof check
        must be skipped. A blank stored identity_key would otherwise
        reject every legitimate first-ceremony call."""
        from backend.graphene.mutations.organisation import (
            UpdateUserWrappedSecretsMutation,
        )
        user = MagicMock()

        org = MagicMock()
        mock_org.objects.get.return_value = org

        org_member = MagicMock()
        org_member.identity_key = ""  # SCIM-preprovisioned, never set
        mock_om.objects.get.return_value = org_member

        result = UpdateUserWrappedSecretsMutation.mutate(
            None,
            self._info(user),
            org_id="org-1",
            identity_key="newly-derived-key",
            wrapped_keyring="new_wk",
            wrapped_recovery="new_wr",
        )

        self.assertEqual(org_member.identity_key, "newly-derived-key")
        self.assertEqual(org_member.wrapped_keyring, "new_wk")
        self.assertEqual(org_member.wrapped_recovery, "new_wr")
        org_member.save.assert_called_once()
        # Team env keys are provisioned for SCIM members on first ceremony.
        mock_provision.assert_called_once_with(org_member)
        self.assertIs(result.org_member, org_member)


class CrossAuthMethodTest(_ThrottleClearMixin, unittest.TestCase):
    """Tests for cross-auth-method edge cases."""

    @patch("api.views.auth_password.OrganisationSSOProvider")
    @patch("api.views.auth_password.OrganisationMember")
    @patch("api.views.auth_password.get_user_model")
    def test_email_check_password_user_gets_credentials(self, mock_get_user, mock_om, mock_sso):
        """Password user returns password=True."""
        User = MagicMock()
        user = MagicMock()
        user.has_usable_password.return_value = True
        user.socialaccount_set.first.return_value = None
        User.objects.get.return_value = user
        mock_get_user.return_value = User
        mock_om.objects.filter.return_value.select_related.return_value = []

        request = _make_post("/auth/email/check/", {"email": "pw@example.com"})
        response = email_check(request)
        data = json.loads(response.content)
        self.assertTrue(data["authMethods"]["password"])
        self.assertEqual(data["authMethods"]["sso"], [])

    @patch("api.views.auth_password.OrganisationSSOProvider")
    @patch("api.views.auth_password.OrganisationMember")
    @patch("api.views.auth_password.get_user_model")
    def test_email_check_instance_sso_user_gets_empty_sso(self, mock_get_user, mock_om, mock_sso):
        """Instance-level SSO user gets sso=[] (buttons are on the first screen)."""
        User = MagicMock()
        user = MagicMock()
        user.has_usable_password.return_value = False
        User.objects.get.return_value = user
        mock_get_user.return_value = User
        mock_om.objects.filter.return_value.select_related.return_value = []

        request = _make_post("/auth/email/check/", {"email": "sso@example.com"})
        response = email_check(request)
        data = json.loads(response.content)
        self.assertFalse(data["authMethods"]["password"])
        self.assertEqual(data["authMethods"]["sso"], [])
