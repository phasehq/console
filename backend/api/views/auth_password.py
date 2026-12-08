import hashlib
import json
import logging
import os
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import login, get_user_model
from django.contrib.auth.hashers import make_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import redirect
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
    throttle_classes,
)
from rest_framework.permissions import AllowAny
from rest_framework.throttling import AnonRateThrottle

from api.views.sso import _check_email_domain_allowed
from api.utils import human_check
from api.utils.disposable_email import is_disposable_email
from api.utils.mfa import user_has_mfa
from api.utils.reauth import stamp_auth_time


from django.db.models import Q

from api.models import (
    EmailVerification,
    OrganisationMember,  # noqa: F401 — kept for backward compat with test patches
    OrganisationMemberInvite,
    OrganisationSSOProvider,
)

logger = logging.getLogger(__name__)

FRONTEND_URL = os.getenv("ALLOWED_ORIGINS", "").split(",")[0].strip()


# --- Rate Limiting ---


class PasswordRegisterThrottle(AnonRateThrottle):
    rate = "5/min"


class AuthLoginThrottle(AnonRateThrottle):
    rate = "10/min"


class EmailCheckThrottle(AnonRateThrottle):
    rate = "20/min"


class ResendVerificationThrottle(AnonRateThrottle):
    rate = "3/min"


# --- Helpers ---


def username_for_email(email: str) -> str:
    """Produce a username fitting CustomUser.username (varchar 64). Emails
    ≤64 chars pass through verbatim; longer ones get a hash-derived
    synthetic. Email column (varchar 100) always stores the full address."""
    import hashlib

    if len(email) <= 64:
        return email
    digest = hashlib.sha256(email.encode("utf-8")).hexdigest()[:32]
    return f"u_{digest}"


def _skip_email_verification():
    """Check if email verification is disabled (for quick self-hosted setup)."""
    return os.getenv("SKIP_EMAIL_VERIFICATION", "").lower() in ("true", "1", "yes")


def _password_auth_enabled():
    """Password auth is opt-in. Operators must set ENABLE_PASSWORD_AUTH=true
    to allow registration, login, change-password, and password-based
    recovery. Default is SSO-only; SSO endpoints are unaffected."""
    return os.getenv("ENABLE_PASSWORD_AUTH", "").lower() in ("true", "1", "yes")


_PASSWORD_DISABLED_MSG = "Password authentication is disabled on this instance."


def _smtp_configured():
    """Check if SMTP email sending is configured."""
    return bool(getattr(settings, "EMAIL_HOST", ""))


def _is_valid_email(email):
    """Basic format check. Cloud also requires a plain ASCII address, so that
    mail goes to the domain the disposable email check looked at."""
    if "@" not in email or "." not in email.split("@")[-1]:
        return False
    if settings.APP_HOST != "cloud":
        return True
    # On sending, Unicode forms of "." and "@" become the real characters, and
    # a quoted or MIME-encoded local part can swallow the domain.
    if not email.isascii() or '"' in email or "=?" in email:
        return False
    try:
        validate_email(email)
    except ValidationError:
        return False
    return True


_INVITE_PATH_RE = re.compile(r"^/invite/[A-Za-z0-9+/=_-]+/?$")


def _safe_internal_path(value):
    """Return value if it's a safe same-origin invite path (e.g.
    '/invite/<base64-token>'), else None.

    Strictly allowlisted to the invite acceptance flow — that's the only
    legitimate destination we forward through email verification today.
    Allowing arbitrary internal paths would let a crafted verification
    URL redirect through any internal route (e.g. '/login?error=...'
    with injected query params)."""
    if not isinstance(value, str) or not value:
        return None
    if not _INVITE_PATH_RE.match(value):
        return None
    return value


def _send_verification_email(email, verify_url):
    """Queue the verification email if SMTP is configured. Always log."""
    logger.info(
        json.dumps(
            {
                "event": "email_verification",
                "email": email,
                "url": verify_url,
            }
        )
    )

    if _smtp_configured():
        from api.tasks.emails import send_email_verification_job

        send_email_verification_job(email, verify_url)


def _new_verification_link(user, next_url=None):
    """Replace the user's verification token and return the link to verify
    with. `next_url` must already be a safe internal path."""
    EmailVerification.objects.filter(user=user).delete()
    token = secrets.token_urlsafe(32)
    EmailVerification.objects.create(
        user=user,
        token=token,
        expires_at=timezone.now() + timedelta(hours=24),
    )
    verify_url = f"{FRONTEND_URL}/service/auth/verify-email/{token}/"
    if next_url:
        from urllib.parse import urlencode

        verify_url = f"{verify_url}?{urlencode({'next': next_url})}"
    return verify_url


def send_new_verification_link(user_id):
    """RQ job: email a fresh verification link to a user who is still
    unverified. Runs in the worker so the request that asked for it takes no
    longer than one that didn't."""
    User = get_user_model()
    try:
        user = User.objects.get(pk=user_id)
    except User.DoesNotExist:
        return
    if user.active:
        return
    _send_verification_email(user.email, _new_verification_link(user))


def _email_digest(email):
    return hashlib.sha256(email.encode("utf-8")).hexdigest()


# At most one sign-up email (a verification link or an "already have an
# account" notice) per address in this time
SIGNUP_EMAIL_COOLDOWN_SECONDS = 15 * 60


def _start_signup_email_cooldown(email):
    """Starts the per-address cooldown. Returns False if it was already
    running. A new account starts it too, so that signing up twice for a new
    address doesn't send its owner an "already have an account" notice."""
    return cache.add(
        f"signup_email:{_email_digest(email)}",
        1,
        timeout=SIGNUP_EMAIL_COOLDOWN_SECONDS,
    )


def _send_existing_account_notice(email, auth_hash):
    """Sign-up was attempted with an email that already has an account. Tell
    the address's owner instead of the requester, and change nothing.

    The password is hashed anyway, and the email is queued as for a new
    account, so that this takes about as long as creating an account does."""
    make_password(auth_hash)

    if not _smtp_configured():
        return

    if not _start_signup_email_cooldown(email):
        return

    try:
        from api.tasks.emails import send_existing_account_notice_job

        send_existing_account_notice_job(email, f"{FRONTEND_URL}/login")
    except Exception:
        logger.exception("Failed to queue an existing account notice")


# At most one verification link per address in this time from failed logins
LOGIN_VERIFICATION_COOLDOWN_SECONDS = 15 * 60

# Session key: the account this browser session signed up, the only one its
# "Resend email" sends a link for
SIGNUP_SESSION_KEY = "signup_user_id"

# Login answers the same for an unknown email, a wrong password and an account
# that isn't verified yet, so it doesn't say which emails are registered.
_INVALID_LOGIN_MSG = (
    "Invalid email or password. If you've just signed up, check your inbox "
    "for a link to verify your email."
)


def _human_check(request, action, accept_pass=True):
    """Run the optional human check for a password endpoint. Returns the
    response to send when it fails, else None."""
    result = human_check.verify_human(
        request,
        action,
        request.data.get(human_check.TOKEN_FIELD),
        accept_pass=accept_pass,
    )
    return None if result else human_check.failure_response(result)


# --- Endpoints ---


@csrf_exempt
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([PasswordRegisterThrottle])
def password_register(request):
    """Register a new user with email/password.

    Creates the user account and sends a verification email.
    Organisation creation happens separately after email verification
    via the onboarding flow (CreateOrganisationMutation).

    When verification emails are sent, an email that already has an account
    gets the same response as a new one, and its owner is emailed a notice
    instead, so the response doesn't say whether the email is registered.
    """
    if not _password_auth_enabled():
        return JsonResponse({"error": _PASSWORD_DISABLED_MSG}, status=403)

    # Always a fresh token: a session pass is not enough to sign up.
    if failed := _human_check(request, human_check.REGISTER, accept_pass=False):
        return failed

    User = get_user_model()

    data = request.data
    email = (data.get("email") or "").lower().strip()
    auth_hash = data.get("authHash", "")
    full_name = (data.get("fullName") or "").strip()

    if not email or not auth_hash:
        return JsonResponse({"error": "Email and password are required."}, status=400)

    if not _is_valid_email(email):
        return JsonResponse({"error": "Invalid email address."}, status=400)

    if not _check_email_domain_allowed(email):
        return JsonResponse(
            {"error": "Registration is not available for this email domain."},
            status=403,
        )

    if settings.APP_HOST == "cloud" and is_disposable_email(email):
        logger.info(
            "Blocked sign-up from disposable email domain %r",
            email.rsplit("@", 1)[-1],
        )
        return JsonResponse(
            {
                "error": "Sign-ups from this email domain are not supported. "
                "Please use a different email address."
            },
            status=403,
        )

    # If signup was triggered from an invite link, the registered email must
    # match the invitee email. The frontend forwards callbackUrl=/invite/<id>
    # for invite-driven signups and locks the email field; this enforces the
    # same constraint server-side so a tampered request can't register an
    # arbitrary email and then fail downstream at invite acceptance.
    callback_url = data.get("callbackUrl") or ""
    if callback_url.startswith("/invite/"):
        from base64 import b64decode

        try:
            encoded_invite = callback_url[len("/invite/") :].split("/")[0].split("?")[0]
            invite_id = b64decode(encoded_invite).decode("utf-8")
            invite = OrganisationMemberInvite.objects.get(
                id=invite_id,
                valid=True,
                expires_at__gt=timezone.now(),
            )
            if invite.invitee_email.lower().strip() != email:
                return JsonResponse(
                    {"error": "This invite is for a different email address."},
                    status=403,
                )
        except (OrganisationMemberInvite.DoesNotExist, ValueError, Exception):
            # Invalid invite reference — ignore and let registration proceed
            # under the user's submitted email. Acceptance will fail later
            # with a clearer error if the invite truly is bad.
            pass

    # Skip verification if explicitly configured OR if SMTP isn't set up
    # (no point creating inactive accounts when emails can't be delivered)
    skip_verification = _skip_email_verification() or not _smtp_configured()

    if User.objects.filter(email=email).exists():
        if skip_verification:
            # Without verification emails there is no inbox to send a notice
            # to, and a new account can be signed in to at once, which would
            # tell the two apart anyway. Say so plainly.
            return JsonResponse(
                {"error": "An account with this email already exists."}, status=409
            )
        _send_existing_account_notice(email, auth_hash)
        return JsonResponse({"message": "Verification required."}, status=201)

    with transaction.atomic():
        user = User.objects.create_user(
            username=username_for_email(email),
            email=email,
            password=auth_hash,
        )
        user.active = skip_verification
        if full_name:
            user.full_name = full_name
        user.save()

        if not skip_verification:
            # Forward the post-login destination (e.g. /invite/<id>) through
            # the verification link so invite-flow signups land back at
            # acceptance after verifying their email.
            verify_url = _new_verification_link(
                user, _safe_internal_path(data.get("callbackUrl"))
            )

    # Fire allauth's signup signal so receivers (e.g. Slack notifier) run
    # for password signups the same way they do for OAuth flows.
    try:
        from allauth.account.signals import user_signed_up

        user_signed_up.send(sender=user.__class__, request=request, user=user)
    except Exception:
        logger.exception("Failed to dispatch user_signed_up signal for %s", email)

    if skip_verification:
        return JsonResponse(
            {"message": "Account created.", "verificationSkipped": True}, status=201
        )

    # Only this browser session may ask for the link again (see
    # resend_verification).
    request.session[SIGNUP_SESSION_KEY] = str(user.pk)

    # Queue the verification email (outside the transaction so the user is
    # persisted). If that fails, the user can still use the resend endpoint.
    _start_signup_email_cooldown(email)
    try:
        _send_verification_email(email, verify_url)
    except Exception:
        logger.exception("Failed to queue verification email to %s", email)

    return JsonResponse({"message": "Verification required."}, status=201)


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def verify_email(request, token):
    """Verify email address and activate user account."""
    from urllib.parse import urlencode

    next_url = _safe_internal_path(request.GET.get("next"))

    def _login_redirect(**params):
        if next_url:
            params["callbackUrl"] = next_url
        qs = urlencode(params)
        return redirect(f"{FRONTEND_URL}/login?{qs}")

    if not _password_auth_enabled():
        return _login_redirect(error="password_auth_disabled")

    try:
        ev = EmailVerification.objects.select_related("user").get(token=token)
    except EmailVerification.DoesNotExist:
        return _login_redirect(error="invalid_verification_token")

    if ev.verified:
        return _login_redirect(verified="true")

    if ev.expires_at < timezone.now():
        return _login_redirect(error="verification_expired")

    ev.verified = True
    ev.save()

    user = ev.user
    user.active = True
    user.save()

    return _login_redirect(verified="true")


@csrf_exempt
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([ResendVerificationThrottle])
def resend_verification(request):
    """Resend the verification email, with a fresh token, for the account this
    browser session signed up. For any other email it answers the same and
    sends nothing: someone else may have signed up with that email, and a link
    from here would let its owner verify their account by mistake. An owner who
    signed up elsewhere gets a new link by signing in."""
    if not _password_auth_enabled():
        return JsonResponse({"error": _PASSWORD_DISABLED_MSG}, status=403)

    if failed := _human_check(request, human_check.RESEND_VERIFICATION):
        return failed

    User = get_user_model()

    email = (request.data.get("email") or "").lower().strip()
    if not email:
        return JsonResponse({"error": "Email is required."}, status=400)

    # The same answer whatever happens, so it doesn't say whether the email
    # is registered
    answer = JsonResponse(
        {
            "message": "If that email is registered, a new verification link has been sent."
        }
    )

    signup_user_id = request.session.get(SIGNUP_SESSION_KEY)
    if not signup_user_id:
        return answer

    try:
        user = User.objects.get(email=email)
    except User.DoesNotExist:
        return answer

    if user.active or str(user.pk) != str(signup_user_id):
        return answer

    _send_verification_email(email, _new_verification_link(user))
    return answer


@csrf_exempt
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([AuthLoginThrottle])
def password_login(request):
    """Authenticate with email + authHash, create a Django session."""
    if not _password_auth_enabled():
        return JsonResponse({"error": _PASSWORD_DISABLED_MSG}, status=403)

    if failed := _human_check(request, human_check.LOGIN):
        return failed

    User = get_user_model()

    data = request.data
    email = (data.get("email") or "").lower().strip()
    auth_hash = data.get("authHash", "")

    if not email or not auth_hash:
        return JsonResponse({"error": "Email and password are required."}, status=400)

    def invalid_login():
        # A failed attempt ends the session's human check pass, so each
        # further attempt needs a fresh check.
        human_check.clear_pass(request, human_check.LOGIN)
        return JsonResponse({"error": _INVALID_LOGIN_MSG}, status=401)

    if not _check_email_domain_allowed(email):
        return invalid_login()

    try:
        user = User.objects.get(email=email)
    except User.DoesNotExist:
        return invalid_login()

    if not user.check_password(auth_hash):
        return invalid_login()

    if not user.active:
        # Not verified yet. Answer as for a wrong password: anyone can sign up
        # with an email and so know its password, and a different answer here
        # would tell them whether that sign-up created the account. The owner
        # gets a fresh link, at most once per cooldown.
        if _smtp_configured() and cache.add(
            f"login_verification:{_email_digest(email)}",
            1,
            timeout=LOGIN_VERIFICATION_COOLDOWN_SECONDS,
        ):
            try:
                from api.tasks.emails import send_new_verification_link_job

                send_new_verification_link_job(str(user.pk))
            except Exception:
                logger.exception("Failed to queue a verification link")
        return invalid_login()

    # Clear any prior SSO org binding so a password login (or its
    # MFA-deferred path) can't inherit it.
    request.session.pop("auth_sso_org_id", None)
    request.session.pop("auth_sso_provider_id", None)

    # 2FA-enrolled users get no session until a second factor verifies.
    # Return no PII: the password alone must not confirm account details.
    if user_has_mfa(user):
        from api.views.auth_mfa import set_mfa_pending

        set_mfa_pending(request.session, user, "password")
        return JsonResponse({"mfaRequired": True})

    login(request, user)
    request.session["auth_method"] = "password"
    stamp_auth_time(request)

    social_acc = user.socialaccount_set.first()
    avatar_url = None
    full_name = ""
    if social_acc:
        extra = social_acc.extra_data or {}
        avatar_url = (
            extra.get("avatar_url")
            or extra.get("picture")
            or extra.get("photo")
            or extra.get("avatar")
        )
        full_name = extra.get("name", "")
    if not full_name and hasattr(user, "full_name") and user.full_name:
        full_name = user.full_name

    try:
        from api.emails import send_login_email

        send_login_email(request, user.email, full_name or user.email, "Password")
    except Exception as email_err:
        logger.error(f"Failed to send password login email: {email_err}")

    return JsonResponse(
        {
            "userId": str(user.userId),
            "email": user.email,
            "fullName": full_name or user.email,
            "avatarUrl": avatar_url,
            "authMethod": user.auth_method,
        }
    )


@csrf_exempt
@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([EmailCheckThrottle])
def invite_lookup(request, invite_id):
    """Return the invitee email + org name for a valid pending invite.

    Used by the login page to prefill the email field when a user is
    redirected there from an invite link. Invite IDs are UUID4 (122 bits
    of entropy) so enumeration is infeasible; the EmailCheck throttle
    adds an extra layer.
    """
    try:
        invite = OrganisationMemberInvite.objects.select_related("organisation").get(
            id=invite_id,
            valid=True,
            expires_at__gt=timezone.now(),
        )
    except OrganisationMemberInvite.DoesNotExist:
        return JsonResponse({"error": "Invite not found or expired."}, status=404)

    return JsonResponse(
        {
            "inviteeEmail": invite.invitee_email,
            "organisationName": invite.organisation.name,
        }
    )


@csrf_exempt
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([EmailCheckThrottle])
def email_check(request):
    """Return all available auth methods for a given email.

    Response shape:
      {
        "authMethods": {
          "password": true/false,
          "sso": [
            {"id": "config-uuid", "providerType": "oidc", "enforced": false},
            ...
          ]
        }
      }
    """
    if failed := _human_check(request, human_check.EMAIL_CHECK):
        return failed

    User = get_user_model()

    email = (request.data.get("email") or "").lower().strip()
    invite_id = request.data.get("inviteId") or request.data.get("invite_id")
    if not email:
        return JsonResponse({"error": "Email is required."}, status=400)

    # Unknown users default to password=True to minimise enumeration.
    try:
        user = User.objects.get(email=email)
        has_password = user.has_usable_password()
    except User.DoesNotExist:
        user = None
        has_password = True

    # SSO-only mode: force the password column off so the frontend's
    # `passwordAvailable` branching naturally hides the password input.
    if not _password_auth_enabled():
        has_password = False

    # In the invite-acceptance flow the only useful SSO is the invite's
    # org's SSO — authenticating via another org's provider would land
    # the user with an SSO session bound to the wrong org, locking them
    # out of the org they're actually trying to join. Membership-derived
    # SSO is only useful as a FALLBACK when the invite's org has no SSO
    # configured (so existing users without a password can still sign in).
    #
    # Outside the invite flow we always offer membership-derived SSO so
    # returning users can pick whichever org they want to land in.
    invite_org_filter = None
    if invite_id:
        try:
            invite = OrganisationMemberInvite.objects.get(
                id=invite_id,
                valid=True,
                expires_at__gt=timezone.now(),
                invitee_email__iexact=email,
            )
            invite_org_filter = Q(organisation=invite.organisation)
        except OrganisationMemberInvite.DoesNotExist:
            pass

    membership_filter = None
    if user is not None:
        membership_filter = Q(
            organisation__users__user=user,
            organisation__users__deleted_at=None,
        )

    def _query(filter_q):
        return list(
            OrganisationSSOProvider.objects.filter(filter_q, enabled=True)
            .select_related("organisation")
            .distinct()
        )

    org_providers = []
    if invite_org_filter is not None:
        org_providers = _query(invite_org_filter)
        # Fallback: if the invite's org has no SSO, fall back to the user's
        # account-level auth methods so an existing-user invitee with no
        # password set isn't stranded.
        if not org_providers and membership_filter is not None:
            org_providers = _query(membership_filter)
    elif membership_filter is not None:
        org_providers = _query(membership_filter)

    sso_methods = [
        {
            "id": str(provider.id),
            "providerType": "oidc",
            "provider": provider.provider_type,
            "providerName": provider.name,
            "organisationName": provider.organisation.name,
            "enforced": provider.organisation.require_sso,
        }
        for provider in org_providers
    ]

    return JsonResponse(
        {
            "authMethods": {
                "password": has_password,
                "sso": sso_methods,
            }
        }
    )
