"""An optional, instance-wide check that a browser request comes from a person.

It is off unless TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY (or
TURNSTILE_SECRET_KEY_FILE) are both set. While it is off, nothing here contacts
a provider, `verify_human` passes every request and the frontend shows nothing.

A request passes with a fresh token from the frontend widget or, where the
endpoint allows it, with a pass this session earned in the last 30 minutes. A
pass only covers the endpoints in the group it was earned in (see
`_PASS_GROUPS`), from the same client IP. Callers use only the names in this
module, so the provider (Turnstile today) can be replaced without changing
them.
"""

import json
import logging
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from django.conf import settings
from django.http import JsonResponse

from api.utils.access.ip import get_client_ip
from api.utils.human_check import turnstile
from backend.utils.secrets import get_secret

logger = logging.getLogger(__name__)

# {group: {"at": unix time, "ip": client IP}}, one pass per group
SESSION_KEY = "human_check_passes"
PASS_LIFETIME_SECONDS = 30 * 60

# The field gated endpoints read the token from
TOKEN_FIELD = "humanCheckToken"

# The action names the frontend widget is rendered with, one per gated endpoint.
# A token is only accepted by the endpoint whose action it was issued for.
EMAIL_CHECK = "email_check"
REGISTER = "register"
LOGIN = "login"
RESEND_VERIFICATION = "resend_verification"
CREATE_ORGANISATION = "create_organisation"
LOCKBOX_OPEN = "lockbox_open"

# A pass earned at one endpoint covers the endpoints in its group: signing in
# solves one check for the email check, login and creating the first
# organisation, and signing up one for sign-up and resending its email.
# Registration itself always needs a fresh token.
_PASS_GROUPS = {
    EMAIL_CHECK: "sign_in",
    LOGIN: "sign_in",
    CREATE_ORGANISATION: "sign_in",
    REGISTER: "sign_up",
    RESEND_VERIFICATION: "sign_up",
    LOCKBOX_OPEN: "lockbox",
}

# Error codes returned to the frontend
REQUIRED = "human_check_required"
FAILED = "human_check_failed"

_MESSAGES = {
    REQUIRED: "Please complete the security check to continue.",
    FAILED: "The security check couldn't be completed. Please try again.",
}


@dataclass(frozen=True)
class Config:
    site_key: str
    secret_key: str


@dataclass(frozen=True)
class Result:
    passed: bool
    code: str | None = None

    def __bool__(self):
        return self.passed

    @property
    def message(self):
        return _MESSAGES.get(self.code, "")


PASSED = Result(True)


def get_config():
    """The provider's keys, or None when the check is off."""
    site_key = (get_secret("TURNSTILE_SITE_KEY") or "").strip()
    secret_key = (get_secret("TURNSTILE_SECRET_KEY") or "").strip()
    if not site_key or not secret_key:
        return None
    return Config(site_key=site_key, secret_key=secret_key)


def is_enabled():
    return get_config() is not None


def _passes(request):
    session = getattr(request, "session", None)
    if session is None:
        return None, {}
    passes = session.get(SESSION_KEY)
    return session, passes if isinstance(passes, dict) else {}


def has_recent_pass(request, action):
    """Whether this session passed the check for `action`'s group in the last
    30 minutes, from the client IP it has now."""
    _, passes = _passes(request)
    entry = passes.get(_PASS_GROUPS.get(action))
    if not isinstance(entry, dict):
        return False
    try:
        age = time.time() - float(entry.get("at"))
    except (TypeError, ValueError):
        return False
    if not 0 <= age < PASS_LIFETIME_SECONDS:
        return False
    return entry.get("ip") == get_client_ip(request)


def _store_pass(request, action):
    session, passes = _passes(request)
    group = _PASS_GROUPS.get(action)
    if session is None or group is None:
        return
    passes[group] = {"at": int(time.time()), "ip": get_client_ip(request)}
    session[SESSION_KEY] = passes


def clear_pass(request, action):
    """Ends the pass for `action`'s group, e.g. after a failed login, so the
    next attempt needs a fresh token."""
    session, passes = _passes(request)
    if session is None or passes.pop(_PASS_GROUPS.get(action), None) is None:
        return
    session[SESSION_KEY] = passes


def public_config(request):
    """What the frontend needs to render the widget: never the secret key.
    `passedActions` lists the actions this session's passes cover, so the
    frontend can skip the widget for them."""
    config = get_config()
    if config is None:
        return {"enabled": False}
    return {
        "enabled": True,
        "provider": turnstile.NAME,
        "siteKey": config.site_key,
        "passedActions": sorted(
            action
            for action in _PASS_GROUPS
            if action != REGISTER and has_recent_pass(request, action)
        ),
    }


def verify_human(request, action, token, *, accept_pass=True):
    """Check a gated request. Passes everything while the check is off.

    Otherwise the request passes with a recent session pass for `action`'s
    group (when `accept_pass`) or with a token the provider confirms was issued
    on this instance's frontend for `action`. A confirmed token starts a new
    pass for the group.
    Fails closed: if the provider can't be reached, the request fails.
    """
    config = get_config()
    if config is None:
        return PASSED

    if accept_pass and has_recent_pass(request, action):
        return PASSED

    token = token.strip() if isinstance(token, str) else ""
    if not token:
        _log_failure(request, action, "missing_token", [])
        return Result(False, REQUIRED)
    if len(token) > turnstile.MAX_TOKEN_LENGTH:
        _log_failure(request, action, "token_too_long", [])
        return Result(False, FAILED)

    try:
        answer = turnstile.siteverify(
            config.secret_key, token, remote_ip=get_client_ip(request)
        )
    except turnstile.Unavailable as e:
        _log_failure(request, action, "provider_unavailable", [str(e)])
        return Result(False, FAILED)

    error_codes = answer.get("error-codes") or []
    hostname = answer.get("hostname")
    if not answer["success"]:
        _log_failure(request, action, "rejected", error_codes, hostname)
        return Result(False, FAILED)

    metadata = answer.get("metadata")
    if isinstance(metadata, dict) and metadata.get("result_with_testing_key") is True:
        # Cloudflare's test secret keys accept any token and always answer
        # with hostname "example.com" and no action. Only the operator can
        # configure one, so allow it for local testing, and say so.
        logger.warning(
            "Human check is configured with a test secret key: tokens are "
            "not really verified."
        )
    else:
        if not isinstance(hostname, str) or hostname.lower() not in _frontend_hostnames():
            _log_failure(request, action, "hostname_mismatch", error_codes, hostname)
            return Result(False, FAILED)
        if answer.get("action") != action:
            _log_failure(
                request,
                action,
                "action_mismatch",
                error_codes,
                hostname,
                token_action=answer.get("action"),
            )
            return Result(False, FAILED)

    _store_pass(request, action)
    return PASSED


def failure_response(result):
    """The response a gated REST endpoint returns when the check fails."""
    return JsonResponse({"error": result.message, "code": result.code}, status=403)


def _frontend_hostnames():
    """Hostnames of this instance's frontend: those of its allowed origins."""
    hostnames = set()
    for origin in getattr(settings, "CORS_ALLOWED_ORIGINS", None) or []:
        hostname = urlsplit(origin.strip()).hostname
        if hostname:
            hostnames.add(hostname.lower())
    return hostnames


def _log_failure(request, action, reason, error_codes, hostname=None, **extra):
    """One line per failure, to match against frontend analytics. Never
    includes the token or anything the visitor typed, such as an email."""
    entry = {
        "event": "human_check_failed",
        "action": action,
        "reason": reason,
        "error_codes": [str(code) for code in error_codes][:10],
        "path": getattr(request, "path", None),
        "client_ip": get_client_ip(request),
        "hostname": hostname if isinstance(hostname, str) else None,
    }
    entry.update(extra)
    logger.warning(json.dumps(entry))
