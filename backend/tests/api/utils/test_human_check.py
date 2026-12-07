"""The optional human check (api.utils.human_check), with siteverify mocked."""

import json
import logging
import os
import time
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory, override_settings

from api.utils import human_check
from api.utils.human_check import turnstile

ENABLED_ENV = {"TURNSTILE_SITE_KEY": "site-key", "TURNSTILE_SECRET_KEY": "secret-key"}
TOKEN = "token-from-the-widget"


@pytest.fixture(autouse=True)
def frontend_origins():
    with override_settings(
        CORS_ALLOWED_ORIGINS=["https://console.example.com", "http://localhost:3000"]
    ):
        yield


@pytest.fixture
def enabled():
    env = {k: v for k, v in os.environ.items() if not k.startswith("TURNSTILE_")}
    env.update(ENABLED_ENV)
    with patch.dict(os.environ, env, clear=True):
        yield


@pytest.fixture
def disabled():
    env = {k: v for k, v in os.environ.items() if not k.startswith("TURNSTILE_")}
    with patch.dict(os.environ, env, clear=True):
        yield


def _request(**meta):
    request = RequestFactory().post("/auth/email/check/", **meta)
    SessionMiddleware(lambda r: None).process_request(request)
    return request


def _give_pass(request, group="sign_in", age_seconds=0, ip="127.0.0.1"):
    """A pass in the session, as a token for an action in `group` leaves it.
    RequestFactory requests come from 127.0.0.1."""
    passes = request.session.get(human_check.SESSION_KEY) or {}
    passes[group] = {"at": int(time.time()) - age_seconds, "ip": ip}
    request.session[human_check.SESSION_KEY] = passes


def _answer(**fields):
    body = {
        "success": True,
        "error-codes": [],
        "hostname": "console.example.com",
        "action": human_check.EMAIL_CHECK,
        "challenge_ts": "2026-01-01T00:00:00Z",
    }
    body.update(fields)
    response = MagicMock()
    response.json.return_value = body
    response.status_code = 200
    return response


def _siteverify(answer=None, side_effect=None):
    return patch.object(
        turnstile.requests,
        "post",
        return_value=answer if answer is not None else _answer(),
        side_effect=side_effect,
    )


def _failure_logs(caplog):
    return [
        json.loads(r.getMessage())
        for r in caplog.records
        if r.getMessage().startswith('{"event": "human_check_failed"')
    ]


# --- Configuration ---


class TestConfig:
    def test_off_without_keys(self, disabled):
        assert human_check.get_config() is None
        assert not human_check.is_enabled()

    @pytest.mark.parametrize("missing", ["TURNSTILE_SITE_KEY", "TURNSTILE_SECRET_KEY"])
    def test_off_unless_both_keys_are_set(self, enabled, missing):
        with patch.dict(os.environ, {missing: ""}):
            assert human_check.get_config() is None

    def test_whitespace_only_keys_count_as_unset(self, enabled):
        with patch.dict(os.environ, {"TURNSTILE_SECRET_KEY": "   "}):
            assert human_check.get_config() is None

    def test_secret_key_can_come_from_a_file(self, disabled, tmp_path):
        secret_file = tmp_path / "turnstile_secret"
        secret_file.write_text("secret-from-file\n")
        with patch.dict(
            os.environ,
            {
                "TURNSTILE_SITE_KEY": "site-key",
                "TURNSTILE_SECRET_KEY_FILE": str(secret_file),
            },
        ):
            config = human_check.get_config()
        assert config.secret_key == "secret-from-file"

    def test_public_config_when_off(self, disabled):
        assert human_check.public_config(_request()) == {"enabled": False}

    def test_public_config_never_includes_the_secret(self, enabled):
        config = human_check.public_config(_request())
        assert config == {
            "enabled": True,
            "provider": "turnstile",
            "siteKey": "site-key",
            "passedActions": [],
        }
        assert "secret-key" not in json.dumps(config)

    def test_public_config_lists_the_actions_a_recent_pass_covers(self, enabled):
        request = _request()
        _give_pass(request, "sign_in")
        assert human_check.public_config(request)["passedActions"] == [
            human_check.CREATE_ORGANISATION,
            human_check.EMAIL_CHECK,
            human_check.LOGIN,
        ]
        # Registration never takes a pass, so it isn't listed
        _give_pass(request, "sign_up")
        assert human_check.REGISTER not in human_check.public_config(request)[
            "passedActions"
        ]
        assert human_check.RESEND_VERIFICATION in human_check.public_config(request)[
            "passedActions"
        ]


# --- Off: nothing changes ---


class TestDisabled:
    def test_passes_without_contacting_the_provider(self, disabled):
        request = _request()
        with _siteverify() as post:
            assert human_check.verify_human(request, human_check.EMAIL_CHECK, None)
            assert human_check.verify_human(
                request, human_check.REGISTER, None, accept_pass=False
            )
        post.assert_not_called()
        assert human_check.SESSION_KEY not in request.session


# --- On: tokens ---


class TestTokens:
    def test_valid_token_passes_and_starts_a_pass(self, enabled):
        request = _request()
        with _siteverify() as post:
            result = human_check.verify_human(request, human_check.EMAIL_CHECK, TOKEN)
        assert result
        assert human_check.has_recent_pass(request, human_check.EMAIL_CHECK)
        post.assert_called_once()
        assert post.call_args.args[0] == turnstile.SITEVERIFY_URL
        assert post.call_args.kwargs["timeout"] == 5
        data = post.call_args.kwargs["data"]
        assert data["secret"] == "secret-key"
        assert data["response"] == TOKEN

    def test_sends_the_trusted_client_ip_not_a_forwarded_header(self, enabled):
        # nginx sets X-Real-IP; X-Forwarded-For's first entry is the client's own
        request = _request(
            HTTP_X_REAL_IP="198.51.100.7",
            HTTP_X_FORWARDED_FOR="192.0.2.1, 198.51.100.7",
            REMOTE_ADDR="10.0.0.2",
        )
        with _siteverify() as post:
            human_check.verify_human(request, human_check.EMAIL_CHECK, TOKEN)
        assert post.call_args.kwargs["data"]["remoteip"] == "198.51.100.7"

    @pytest.mark.parametrize("token", [None, "", "   ", 123, ["a"]])
    def test_missing_token_is_required_without_contacting_the_provider(
        self, enabled, token
    ):
        with _siteverify() as post:
            result = human_check.verify_human(_request(), human_check.EMAIL_CHECK, token)
        assert not result
        assert result.code == human_check.REQUIRED
        post.assert_not_called()

    def test_oversized_token_fails_without_contacting_the_provider(self, enabled):
        with _siteverify() as post:
            result = human_check.verify_human(
                _request(), human_check.EMAIL_CHECK, "x" * 2049
            )
        assert result.code == human_check.FAILED
        post.assert_not_called()

    @pytest.mark.parametrize(
        "error_codes",
        [
            ["invalid-input-response"],
            ["timeout-or-duplicate"],
            ["invalid-input-secret"],
            ["internal-error"],
        ],
    )
    def test_rejected_token_fails(self, enabled, error_codes, caplog):
        request = _request()
        with _siteverify(_answer(success=False, **{"error-codes": error_codes})):
            result = human_check.verify_human(request, human_check.EMAIL_CHECK, TOKEN)
        assert not result
        assert result.code == human_check.FAILED
        assert not human_check.has_recent_pass(request, human_check.EMAIL_CHECK)
        [entry] = _failure_logs(caplog)
        assert entry["error_codes"] == error_codes
        assert entry["reason"] == "rejected"

    @pytest.mark.parametrize(
        "side_effect",
        [
            requests.Timeout("timed out"),
            requests.ConnectionError("unreachable"),
        ],
    )
    def test_fails_closed_when_the_provider_is_unreachable(self, enabled, side_effect):
        request = _request()
        with _siteverify(side_effect=side_effect):
            result = human_check.verify_human(request, human_check.EMAIL_CHECK, TOKEN)
        assert result.code == human_check.FAILED
        assert not human_check.has_recent_pass(request, human_check.EMAIL_CHECK)

    def test_fails_closed_on_an_error_status_without_an_answer(self, enabled, caplog):
        answer = MagicMock(status_code=502)
        answer.json.side_effect = ValueError("not json")
        with _siteverify(answer):
            result = human_check.verify_human(_request(), human_check.EMAIL_CHECK, TOKEN)
        assert result.code == human_check.FAILED
        [entry] = _failure_logs(caplog)
        assert entry["reason"] == "provider_unavailable"
        assert entry["error_codes"] == ["HTTP 502"]

    def test_logs_the_error_codes_of_a_refusal_with_an_error_status(self, enabled, caplog):
        # siteverify answers 400 with error codes for a wrong secret key
        answer = _answer(success=False, **{"error-codes": ["invalid-input-secret"]})
        answer.status_code = 400
        with _siteverify(answer):
            result = human_check.verify_human(_request(), human_check.EMAIL_CHECK, TOKEN)
        assert result.code == human_check.FAILED
        [entry] = _failure_logs(caplog)
        assert entry["reason"] == "rejected"
        assert entry["error_codes"] == ["invalid-input-secret"]

    def test_success_with_an_error_status_is_not_trusted(self, enabled):
        answer = _answer()
        answer.status_code = 500
        with _siteverify(answer):
            result = human_check.verify_human(_request(), human_check.EMAIL_CHECK, TOKEN)
        assert result.code == human_check.FAILED

    @pytest.mark.parametrize("body", [ValueError("not json"), ["a list"], {"no": "success"}])
    def test_fails_closed_on_an_unexpected_answer(self, enabled, body):
        answer = MagicMock(status_code=200)
        if isinstance(body, Exception):
            answer.json.side_effect = body
        else:
            answer.json.return_value = body
        with _siteverify(answer):
            result = human_check.verify_human(_request(), human_check.EMAIL_CHECK, TOKEN)
        assert result.code == human_check.FAILED

    @pytest.mark.parametrize("hostname", ["evil.example", "console.example.com.evil", "", None])
    def test_hostname_must_be_this_instances_frontend(self, enabled, hostname, caplog):
        request = _request()
        with _siteverify(_answer(hostname=hostname)):
            result = human_check.verify_human(request, human_check.EMAIL_CHECK, TOKEN)
        assert result.code == human_check.FAILED
        assert not human_check.has_recent_pass(request, human_check.EMAIL_CHECK)
        [entry] = _failure_logs(caplog)
        assert entry["reason"] == "hostname_mismatch"

    @pytest.mark.parametrize("hostname", ["console.example.com", "CONSOLE.example.com", "localhost"])
    def test_any_allowed_origin_hostname_is_accepted(self, enabled, hostname):
        with _siteverify(_answer(hostname=hostname)):
            assert human_check.verify_human(_request(), human_check.EMAIL_CHECK, TOKEN)

    @pytest.mark.parametrize("action", [human_check.LOGIN, "", None])
    def test_action_must_match_the_endpoint(self, enabled, action, caplog):
        request = _request()
        with _siteverify(_answer(action=action)):
            result = human_check.verify_human(request, human_check.EMAIL_CHECK, TOKEN)
        assert result.code == human_check.FAILED
        assert not human_check.has_recent_pass(request, human_check.EMAIL_CHECK)
        [entry] = _failure_logs(caplog)
        assert entry["reason"] == "action_mismatch"

    def test_cloudflare_test_secret_keys_work_for_local_testing(self, enabled, caplog):
        # Cloudflare's test secret keys answer with example.com and no action
        answer = _answer(hostname="example.com", metadata={"result_with_testing_key": True})
        del answer.json.return_value["action"]
        with _siteverify(answer):
            assert human_check.verify_human(_request(), human_check.EMAIL_CHECK, TOKEN)
        assert "test secret key" in caplog.text


# --- On: the session pass ---


class TestSessionPass:
    def test_recent_pass_is_honoured_without_a_token(self, enabled):
        request = _request()
        _give_pass(request, age_seconds=29 * 60)
        with _siteverify() as post:
            assert human_check.verify_human(request, human_check.LOGIN, None)
        post.assert_not_called()

    def test_pass_expires_after_30_minutes(self, enabled):
        request = _request()
        _give_pass(request, age_seconds=30 * 60 + 1)
        with _siteverify() as post:
            result = human_check.verify_human(request, human_check.LOGIN, None)
        assert result.code == human_check.REQUIRED
        post.assert_not_called()

    def test_a_pass_from_the_future_is_not_honoured(self, enabled):
        request = _request()
        _give_pass(request, age_seconds=-3600)
        assert not human_check.has_recent_pass(request, human_check.LOGIN)

    @pytest.mark.parametrize(
        "value",
        [
            "not a pass",
            None,
            [1],
            int(time.time()),
            {"sign_in": int(time.time())},
            {"sign_in": {"at": "not a time", "ip": "127.0.0.1"}},
            {"sign_in": {"ip": "127.0.0.1"}},
        ],
    )
    def test_a_malformed_pass_is_ignored(self, enabled, value):
        request = _request()
        request.session[human_check.SESSION_KEY] = value
        assert not human_check.has_recent_pass(request, human_check.LOGIN)
        with _siteverify(_answer(action=human_check.LOGIN)):
            assert human_check.verify_human(request, human_check.LOGIN, TOKEN)
        assert human_check.has_recent_pass(request, human_check.LOGIN)

    def test_endpoints_that_need_a_fresh_token_ignore_the_pass(self, enabled):
        request = _request()
        _give_pass(request, "sign_up")
        with _siteverify() as post:
            result = human_check.verify_human(
                request, human_check.REGISTER, None, accept_pass=False
            )
        assert result.code == human_check.REQUIRED
        post.assert_not_called()

    def test_expired_pass_with_a_valid_token_passes_and_renews(self, enabled):
        request = _request()
        _give_pass(request, age_seconds=3600)
        with _siteverify(_answer(action=human_check.LOGIN)):
            assert human_check.verify_human(request, human_check.LOGIN, TOKEN)
        assert human_check.has_recent_pass(request, human_check.LOGIN)

    @pytest.mark.parametrize(
        "earned_at, covers, does_not_cover",
        [
            (
                human_check.EMAIL_CHECK,
                [human_check.EMAIL_CHECK, human_check.LOGIN, human_check.CREATE_ORGANISATION],
                [human_check.RESEND_VERIFICATION, human_check.LOCKBOX_OPEN],
            ),
            (
                human_check.REGISTER,
                [human_check.RESEND_VERIFICATION],
                [human_check.EMAIL_CHECK, human_check.LOGIN, human_check.LOCKBOX_OPEN],
            ),
            (
                human_check.LOCKBOX_OPEN,
                [human_check.LOCKBOX_OPEN],
                [human_check.EMAIL_CHECK, human_check.LOGIN, human_check.CREATE_ORGANISATION],
            ),
        ],
    )
    def test_a_pass_covers_only_its_group(self, enabled, earned_at, covers, does_not_cover):
        request = _request()
        with _siteverify(_answer(action=earned_at)):
            assert human_check.verify_human(request, earned_at, TOKEN)
        with _siteverify() as post:
            for action in covers:
                assert human_check.verify_human(request, action, None), action
            for action in does_not_cover:
                result = human_check.verify_human(request, action, None)
                assert result.code == human_check.REQUIRED, action
        post.assert_not_called()

    def test_passes_in_different_groups_are_kept_apart(self, enabled):
        request = _request()
        with _siteverify(_answer(action=human_check.LOCKBOX_OPEN)):
            assert human_check.verify_human(request, human_check.LOCKBOX_OPEN, TOKEN)
        with _siteverify(_answer(action=human_check.EMAIL_CHECK)):
            assert human_check.verify_human(request, human_check.EMAIL_CHECK, TOKEN)
        assert human_check.has_recent_pass(request, human_check.LOCKBOX_OPEN)
        assert human_check.has_recent_pass(request, human_check.LOGIN)

    def test_a_pass_is_tied_to_the_client_ip_it_was_earned_from(self, enabled):
        earned = _request(REMOTE_ADDR="203.0.113.10")
        with _siteverify(_answer(action=human_check.LOGIN)):
            assert human_check.verify_human(earned, human_check.LOGIN, TOKEN)
        stored = earned.session[human_check.SESSION_KEY]["sign_in"]
        assert stored["ip"] == "203.0.113.10"

        same_session_other_ip = _request(REMOTE_ADDR="198.51.100.7")
        same_session_other_ip.session[human_check.SESSION_KEY] = {"sign_in": stored}
        with _siteverify() as post:
            result = human_check.verify_human(
                same_session_other_ip, human_check.LOGIN, None
            )
        assert result.code == human_check.REQUIRED
        post.assert_not_called()

        same_ip = _request(REMOTE_ADDR="203.0.113.10")
        same_ip.session[human_check.SESSION_KEY] = {"sign_in": stored}
        assert human_check.verify_human(same_ip, human_check.LOGIN, None)

    def test_clear_pass_ends_only_its_groups_pass(self, enabled):
        request = _request()
        _give_pass(request, "sign_in")
        _give_pass(request, "lockbox")
        human_check.clear_pass(request, human_check.LOGIN)
        assert not human_check.has_recent_pass(request, human_check.EMAIL_CHECK)
        assert not human_check.has_recent_pass(request, human_check.LOGIN)
        assert human_check.has_recent_pass(request, human_check.LOCKBOX_OPEN)
        # Nothing to clear is fine
        human_check.clear_pass(request, human_check.LOGIN)
        human_check.clear_pass(_request(), human_check.LOGIN)


# --- Logging ---


class TestFailureLogging:
    def test_logs_action_codes_path_ip_and_hostname_but_no_token(self, enabled, caplog):
        request = _request(HTTP_X_REAL_IP="198.51.100.7")
        caplog.set_level(logging.WARNING)
        with _siteverify(
            _answer(
                success=False,
                hostname="console.example.com",
                **{"error-codes": ["invalid-input-response"]},
            )
        ):
            human_check.verify_human(request, human_check.EMAIL_CHECK, TOKEN)
        [entry] = _failure_logs(caplog)
        assert entry == {
            "event": "human_check_failed",
            "action": "email_check",
            "reason": "rejected",
            "error_codes": ["invalid-input-response"],
            "path": "/auth/email/check/",
            "client_ip": "198.51.100.7",
            "hostname": "console.example.com",
        }
        assert TOKEN not in caplog.text
        assert "secret-key" not in caplog.text

    def test_logs_a_missing_token(self, enabled, caplog):
        human_check.verify_human(_request(), human_check.LOCKBOX_OPEN, None)
        [entry] = _failure_logs(caplog)
        assert entry["action"] == "lockbox_open"
        assert entry["reason"] == "missing_token"

    def test_logs_an_unreachable_provider(self, enabled, caplog):
        with _siteverify(side_effect=requests.Timeout("slow")):
            human_check.verify_human(_request(), human_check.EMAIL_CHECK, TOKEN)
        [entry] = _failure_logs(caplog)
        assert entry["reason"] == "provider_unavailable"
        assert entry["error_codes"] == ["Timeout"]


class TestFailureResponse:
    def test_shape(self):
        response = human_check.failure_response(
            human_check.Result(False, human_check.REQUIRED)
        )
        assert response.status_code == 403
        body = json.loads(response.content)
        assert body["code"] == "human_check_required"
        assert body["error"]
