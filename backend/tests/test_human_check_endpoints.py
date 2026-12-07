"""The endpoints behind the optional human check.

With the check off each endpoint must behave as before. With it on, an endpoint
refuses a request without a valid token, accepts one with a valid token and,
except for registration, accepts a session pass from the last 30 minutes.
siteverify is mocked; the ORM is mocked as in test_auth_password.py.
"""

import json
import os
import time
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.sessions.middleware import SessionMiddleware
from django.core.cache import cache
from django.test import RequestFactory, override_settings
from graphql import GraphQLError
from rest_framework.test import APIRequestFactory

from api.utils import human_check
from api.utils.human_check import turnstile
from api.views.auth import auth_config
from api.views.auth_password import (
    email_check,
    password_login,
    password_register,
    resend_verification,
)
from backend.graphene.mutations.organisation import CreateOrganisationMutation

TOKEN = "token-from-the-widget"
SESSION_COOKIE = "sessionid"


# --- Fixtures and helpers ---


@pytest.fixture(autouse=True)
def isolated():
    cache.clear()
    env = {k: v for k, v in os.environ.items() if not k.startswith("TURNSTILE_")}
    with (
        patch.dict(os.environ, env, clear=True),
        override_settings(CORS_ALLOWED_ORIGINS=["https://console.example.com"]),
        patch("api.views.auth_password._password_auth_enabled", return_value=True),
        patch("api.views.auth_password.user_has_mfa", return_value=False),
        # Nothing reaches Redis: emails are queued to a mock
        patch("api.tasks.emails.django_rq"),
    ):
        yield
    cache.clear()


@pytest.fixture
def enabled():
    with patch.dict(
        os.environ,
        {"TURNSTILE_SITE_KEY": "site-key", "TURNSTILE_SECRET_KEY": "secret-key"},
    ):
        yield


def _siteverify(action, success=True, error_codes=()):
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {
        "success": success,
        "error-codes": list(error_codes),
        "hostname": "console.example.com",
        "action": action,
    }
    return patch.object(turnstile.requests, "post", return_value=response)


def _with_session(request, session_key=None):
    if session_key:
        request.COOKIES[SESSION_COOKIE] = session_key
    SessionMiddleware(lambda r: None).process_request(request)
    return request


def _post(view, path, data, session_key=None):
    """POST to a view and save its session, as the middleware would. Returns
    the response and the session key, to send with a later request."""
    request = _with_session(
        APIRequestFactory().post(path, data=data, format="json"), session_key
    )
    response = view(request)
    request.session.save()
    return response, request.session.session_key


def _session_with_pass(age_seconds=0, groups=("sign_in", "sign_up", "lockbox")):
    """A saved session holding a pass for each of `groups`, earned from
    RequestFactory's client IP."""
    request = _with_session(RequestFactory().get("/"))
    at = int(time.time()) - age_seconds
    request.session[human_check.SESSION_KEY] = {
        group: {"at": at, "ip": "127.0.0.1"} for group in groups
    }
    request.session.save()
    return request.session.session_key


def _session_earned_at(action):
    """A saved session that passed the check with a token for `action`."""
    request = _with_session(RequestFactory().post("/"))
    with _siteverify(action):
        assert human_check.verify_human(request, action, TOKEN)
    request.session.save()
    return request.session.session_key


def _body(response):
    return json.loads(response.content)


def _no_such_user():
    User = MagicMock()
    User.DoesNotExist = type("DoesNotExist", (Exception,), {})
    User.objects.get.side_effect = User.DoesNotExist
    User.objects.filter.return_value.exists.return_value = False
    return patch("api.views.auth_password.get_user_model", return_value=User)


# Endpoints that accept a token or a recent pass: (view, path, action,
# payload, status once the check has passed with no such user)
TOKEN_OR_PASS = [
    pytest.param(
        email_check,
        "/auth/email/check/",
        human_check.EMAIL_CHECK,
        {"email": "alice@example.com"},
        200,
        id="email_check",
    ),
    pytest.param(
        password_login,
        "/auth/password/login/",
        human_check.LOGIN,
        {"email": "alice@example.com", "authHash": "a" * 64},
        401,
        id="login",
    ),
    pytest.param(
        resend_verification,
        "/auth/verify-email/resend/",
        human_check.RESEND_VERIFICATION,
        {"email": "alice@example.com"},
        200,
        id="resend_verification",
    ),
]


# --- GET auth/config/ ---


class TestAuthConfig:
    def test_off(self):
        response = auth_config(_with_session(RequestFactory().get("/auth/config/")))
        assert response.status_code == 200
        assert _body(response) == {"humanCheck": {"enabled": False}}
        assert "no-cache" in response["Cache-Control"]

    def test_on(self, enabled):
        response = auth_config(_with_session(RequestFactory().get("/auth/config/")))
        assert _body(response) == {
            "humanCheck": {
                "enabled": True,
                "provider": "turnstile",
                "siteKey": "site-key",
                "passedActions": [],
            }
        }
        assert b"secret-key" not in response.content

    def test_on_with_a_recent_pass(self, enabled):
        request = _with_session(
            RequestFactory().get("/auth/config/"), _session_with_pass(groups=["sign_in"])
        )
        assert _body(auth_config(request))["humanCheck"]["passedActions"] == [
            human_check.CREATE_ORGANISATION,
            human_check.EMAIL_CHECK,
            human_check.LOGIN,
        ]

    def test_is_routed(self):
        from django.urls import resolve

        assert resolve("/auth/config/").func is auth_config


# --- Token or pass: email check, login, resend ---


@pytest.mark.parametrize("view,path,action,payload,passed_status", TOKEN_OR_PASS)
class TestTokenOrPassEndpoints:
    def test_off_behaves_as_before(self, view, path, action, payload, passed_status):
        with _no_such_user(), _siteverify(action) as post:
            response, _ = _post(view, path, payload)
        assert response.status_code == passed_status
        post.assert_not_called()

    def test_on_refuses_a_missing_token(self, enabled, view, path, action, payload, passed_status):
        with _no_such_user() as get_user_model, _siteverify(action) as post:
            response, _ = _post(view, path, payload)
        assert response.status_code == 403
        assert _body(response)["code"] == human_check.REQUIRED
        post.assert_not_called()
        get_user_model.assert_not_called()

    def test_on_refuses_an_invalid_token(self, enabled, view, path, action, payload, passed_status):
        with _no_such_user() as get_user_model, _siteverify(
            action, success=False, error_codes=["invalid-input-response"]
        ):
            response, _ = _post(view, path, {**payload, "humanCheckToken": TOKEN})
        assert response.status_code == 403
        assert _body(response)["code"] == human_check.FAILED
        get_user_model.assert_not_called()

    def test_on_refuses_a_token_for_another_action(
        self, enabled, view, path, action, payload, passed_status
    ):
        with _no_such_user(), _siteverify("some_other_action"):
            response, _ = _post(view, path, {**payload, "humanCheckToken": TOKEN})
        assert response.status_code == 403

    def test_on_accepts_a_valid_token(self, enabled, view, path, action, payload, passed_status):
        with _no_such_user(), _siteverify(action) as post:
            response, _ = _post(view, path, {**payload, "humanCheckToken": TOKEN})
        assert response.status_code == passed_status
        assert post.call_args.kwargs["data"]["response"] == TOKEN

    def test_on_honours_a_pass_from_an_earlier_request(
        self, enabled, view, path, action, payload, passed_status
    ):
        # Sign-in endpoints share the pass from the email check, a resend the
        # one from signing up
        earned_at = {
            human_check.EMAIL_CHECK: human_check.EMAIL_CHECK,
            human_check.LOGIN: human_check.EMAIL_CHECK,
            human_check.RESEND_VERIFICATION: human_check.REGISTER,
        }[action]
        session_key = _session_earned_at(earned_at)
        with _no_such_user(), _siteverify(action) as post:
            response, _ = _post(view, path, payload, session_key)
        assert response.status_code == passed_status
        post.assert_not_called()

    def test_on_honours_a_pass_within_30_minutes(
        self, enabled, view, path, action, payload, passed_status
    ):
        with _no_such_user(), _siteverify(action) as post:
            response, _ = _post(view, path, payload, _session_with_pass(29 * 60))
        assert response.status_code == passed_status
        post.assert_not_called()

    def test_on_refuses_a_pass_from_another_group(
        self, enabled, view, path, action, payload, passed_status
    ):
        with _no_such_user(), _siteverify(action) as post:
            response, _ = _post(view, path, payload, _session_with_pass(groups=["lockbox"]))
        assert response.status_code == 403
        assert _body(response)["code"] == human_check.REQUIRED
        post.assert_not_called()

    def test_on_refuses_a_pass_from_another_ip(
        self, enabled, view, path, action, payload, passed_status
    ):
        request = _with_session(
            APIRequestFactory().post(path, data=payload, format="json", REMOTE_ADDR="198.51.100.7"),
            _session_with_pass(),
        )
        with _no_such_user(), _siteverify(action) as post:
            response = view(request)
        assert response.status_code == 403
        assert _body(response)["code"] == human_check.REQUIRED
        post.assert_not_called()

    def test_on_refuses_a_pass_after_30_minutes(
        self, enabled, view, path, action, payload, passed_status
    ):
        with _no_such_user(), _siteverify(action) as post:
            response, _ = _post(view, path, payload, _session_with_pass(31 * 60))
        assert response.status_code == 403
        assert _body(response)["code"] == human_check.REQUIRED
        post.assert_not_called()


# --- Login: a failed attempt ends the pass ---


class TestLoginEndsThePassOnFailure:
    LOGIN = {"email": "alice@example.com", "authHash": "a" * 64}

    def test_on_a_failed_login_needs_a_fresh_token_next_time(self, enabled):
        with _no_such_user():
            first, session_key = _post(
                password_login, "/auth/password/login/", self.LOGIN, _session_with_pass()
            )
            assert first.status_code == 401
            second, session_key = _post(
                password_login, "/auth/password/login/", self.LOGIN, session_key
            )
            assert second.status_code == 403
            assert _body(second)["code"] == human_check.REQUIRED
            # The email check shares the pass, so it's gone there too
            check, _ = _post(
                email_check, "/auth/email/check/", {"email": "alice@example.com"}, session_key
            )
            assert check.status_code == 403
        # Other groups keep theirs
        from django.contrib.sessions.backends.cache import SessionStore

        passes = SessionStore(session_key=session_key)[human_check.SESSION_KEY]
        assert set(passes) == {"sign_up", "lockbox"}

    def test_on_a_failed_login_with_a_token_leaves_no_pass(self, enabled):
        with _no_such_user():
            with _siteverify(human_check.LOGIN):
                first, session_key = _post(
                    password_login,
                    "/auth/password/login/",
                    {**self.LOGIN, "humanCheckToken": TOKEN},
                )
            assert first.status_code == 401
            second, _ = _post(password_login, "/auth/password/login/", self.LOGIN, session_key)
        assert second.status_code == 403
        assert _body(second)["code"] == human_check.REQUIRED

    def test_on_a_wrong_password_ends_the_pass(self, enabled):
        User = MagicMock()
        User.objects.get.return_value.check_password.return_value = False
        with patch("api.views.auth_password.get_user_model", return_value=User):
            first, session_key = _post(
                password_login, "/auth/password/login/", self.LOGIN, _session_with_pass()
            )
            second, _ = _post(password_login, "/auth/password/login/", self.LOGIN, session_key)
        assert first.status_code == 401
        assert second.status_code == 403


# --- Register: always a fresh token ---


@pytest.fixture
def new_signup():
    """Mocks for a sign-up of a new email that goes on to send verification."""
    User = MagicMock()
    User.objects.filter.return_value.exists.return_value = False
    with (
        patch("api.views.auth_password.get_user_model", return_value=User),
        patch("api.views.auth_password._smtp_configured", return_value=True),
        patch("api.views.auth_password.transaction"),
        patch("api.views.auth_password.EmailVerification"),
        patch("api.views.auth_password._send_verification_email"),
    ):
        yield User


REGISTER_PAYLOAD = {"email": "alice@example.com", "authHash": "a" * 64, "fullName": "Alice"}


class TestRegister:
    def test_off_behaves_as_before(self, new_signup):
        with _siteverify(human_check.REGISTER) as post:
            response, _ = _post(password_register, "/auth/password/register/", REGISTER_PAYLOAD)
        assert response.status_code == 201
        new_signup.objects.create_user.assert_called_once()
        post.assert_not_called()

    def test_on_refuses_a_missing_token(self, enabled, new_signup):
        response, _ = _post(password_register, "/auth/password/register/", REGISTER_PAYLOAD)
        assert response.status_code == 403
        assert _body(response)["code"] == human_check.REQUIRED
        new_signup.objects.create_user.assert_not_called()

    def test_on_refuses_an_invalid_token(self, enabled, new_signup):
        with _siteverify(human_check.REGISTER, success=False, error_codes=["timeout-or-duplicate"]):
            response, _ = _post(
                password_register,
                "/auth/password/register/",
                {**REGISTER_PAYLOAD, "humanCheckToken": TOKEN},
            )
        assert response.status_code == 403
        assert _body(response)["code"] == human_check.FAILED
        new_signup.objects.create_user.assert_not_called()

    def test_on_accepts_a_valid_token(self, enabled, new_signup):
        with _siteverify(human_check.REGISTER):
            response, _ = _post(
                password_register,
                "/auth/password/register/",
                {**REGISTER_PAYLOAD, "humanCheckToken": TOKEN},
            )
        assert response.status_code == 201
        new_signup.objects.create_user.assert_called_once()

    def test_on_a_recent_pass_is_not_enough(self, enabled, new_signup):
        with _siteverify(human_check.REGISTER) as post:
            response, _ = _post(
                password_register,
                "/auth/password/register/",
                REGISTER_PAYLOAD,
                _session_with_pass(60),
            )
        assert response.status_code == 403
        assert _body(response)["code"] == human_check.REQUIRED
        post.assert_not_called()
        new_signup.objects.create_user.assert_not_called()

    def test_on_a_pass_and_a_valid_token_are_accepted(self, enabled, new_signup):
        with _siteverify(human_check.REGISTER) as post:
            response, _ = _post(
                password_register,
                "/auth/password/register/",
                {**REGISTER_PAYLOAD, "humanCheckToken": TOKEN},
                _session_with_pass(60),
            )
        assert response.status_code == 201
        post.assert_called_once()

    def test_on_a_token_for_another_action_is_refused(self, enabled, new_signup):
        with _siteverify(human_check.EMAIL_CHECK):
            response, _ = _post(
                password_register,
                "/auth/password/register/",
                {**REGISTER_PAYLOAD, "humanCheckToken": TOKEN},
            )
        assert response.status_code == 403

    @patch("api.views.auth_password._password_auth_enabled", return_value=False)
    def test_password_auth_off_is_refused_before_the_check(self, _, enabled):
        with _siteverify(human_check.REGISTER) as post:
            response, _ = _post(password_register, "/auth/password/register/", REGISTER_PAYLOAD)
        assert response.status_code == 403
        assert "disabled" in _body(response)["error"]
        post.assert_not_called()


# --- Organisation creation (GraphQL) ---


ORG_ARGS = dict(
    id="0b4d5e0e-1f0a-4c8f-8d57-b0b0f3b5e3a1",
    name="acme",
    identity_key="k",
    wrapped_keyring="w",
    wrapped_recovery="r",
)


@pytest.fixture
def org_name_taken():
    """Stops the mutation at its first step after the check, so a test can
    tell that the check passed without creating anything."""
    with patch("backend.graphene.mutations.organisation.Organisation") as Organisation:
        Organisation.objects.filter.return_value.exists.return_value = True
        yield Organisation


def _create_org(session_key=None, **extra):
    request = _with_session(RequestFactory().post("/graphql/"), session_key)
    info = MagicMock(context=request)
    return CreateOrganisationMutation.mutate(None, info, **ORG_ARGS, **extra)


class TestCreateOrganisation:
    def test_token_argument_is_optional(self):
        from backend.schema import schema

        arg = schema.graphql_schema.mutation_type.fields["createOrganisation"].args[
            "humanCheckToken"
        ]
        assert str(arg.type) == "String"

    def test_off_behaves_as_before(self, org_name_taken):
        with _siteverify(human_check.CREATE_ORGANISATION) as post:
            with pytest.raises(GraphQLError, match="not available"):
                _create_org()
        post.assert_not_called()

    def test_on_refuses_without_a_token_or_pass(self, enabled, org_name_taken):
        with pytest.raises(GraphQLError) as error:
            _create_org()
        assert error.value.extensions == {"code": "HUMAN_CHECK_REQUIRED"}
        org_name_taken.objects.filter.assert_not_called()

    def test_on_refuses_an_invalid_token(self, enabled, org_name_taken):
        with _siteverify(human_check.CREATE_ORGANISATION, success=False):
            with pytest.raises(GraphQLError) as error:
                _create_org(human_check_token=TOKEN)
        assert error.value.extensions == {"code": "HUMAN_CHECK_FAILED"}
        org_name_taken.objects.filter.assert_not_called()

    def test_on_accepts_a_valid_token(self, enabled, org_name_taken):
        with _siteverify(human_check.CREATE_ORGANISATION):
            with pytest.raises(GraphQLError, match="not available"):
                _create_org(human_check_token=TOKEN)

    def test_on_honours_a_pass_within_30_minutes(self, enabled, org_name_taken):
        with _siteverify(human_check.CREATE_ORGANISATION) as post:
            with pytest.raises(GraphQLError, match="not available"):
                _create_org(session_key=_session_with_pass(29 * 60))
        post.assert_not_called()

    def test_on_refuses_a_pass_after_30_minutes(self, enabled, org_name_taken):
        with pytest.raises(GraphQLError) as error:
            _create_org(session_key=_session_with_pass(31 * 60))
        assert error.value.extensions == {"code": "HUMAN_CHECK_REQUIRED"}
