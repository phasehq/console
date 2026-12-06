import requests
import os
import secrets as pysecrets
from urllib.parse import urlparse, urlencode
from django.apps import apps
from django.core.exceptions import ValidationError
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from django.middleware.csrf import get_token
from api.utils.syncing.auth import store_oauth_token
from api.utils.access.permissions import user_has_permission
from api.utils import human_check

from backend.utils.secrets import get_secret
from api.serializers import (
    ServiceAccountTokenSerializer,
    UserTokenSerializer,
)
from api.auth import PhaseTokenAuthentication
from api.utils.access.middleware import IsIPAllowed
from django.conf import settings
from django.contrib.auth import logout
from django.http import JsonResponse
from rest_framework.decorators import api_view, permission_classes
from api.throttling import PlanBasedRateThrottle
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework import status
from rest_framework.views import APIView

# First configured origin — ALLOWED_ORIGINS may hold a comma-separated list.
FRONTEND_URL = os.getenv("ALLOWED_ORIGINS", "").split(",")[0].strip()

GITHUB_INTEGRATION_SCOPE = "user,repo,admin:repo_hook,admin:org"


@require_POST
def logout_view(request):
    logout(request)
    return JsonResponse({"message": "Logged out"})


@api_view(["GET"])
@permission_classes([AllowAny])
def health_check(request):
    return JsonResponse({"status": "alive", "version": settings.VERSION})


@require_GET
@never_cache
def csrf_token(request):
    """Return the CSRF token in the body — the bundled nginx marks cookies
    HttpOnly, so the SPA can't read it from document.cookie. get_token()
    also sets the cookie the submitted token is validated against."""
    return JsonResponse({"csrfToken": get_token(request)})


@require_GET
@never_cache
def auth_config(request):
    """Public settings the sign-in pages need before anyone is signed in:
    whether the human check is on and, if so, how to render it."""
    return JsonResponse({"humanCheck": human_check.public_config(request)})


def csrf_failure(request, reason=""):
    """Give clients a stable error code, matching the MFA verification endpoint."""
    return JsonResponse(
        {"error": "CSRF verification failed.", "code": "csrf_failed"},
        status=403,
    )


@permission_classes([AllowAny])
def root_endpoint(request):
    return JsonResponse(
        {
            "message": "API is alive. Please see https://docs.phase.dev/public-api for documentation on available endpoints.",
            "status": "ok",
        },
    )


class SecretsTokensView(APIView):
    authentication_classes = [PhaseTokenAuthentication]
    permission_classes = [IsAuthenticated, IsIPAllowed]
    throttle_classes = [PlanBasedRateThrottle]
    renderer_classes = [JSONRenderer]

    # SDKs bootstrap their token-wide key material before selecting an
    # environment. PhaseTokenAuthentication honors this only for this view.
    allow_contextless_token_bootstrap = True

    def get(self, request):
        token_type = request.auth["auth_type"]

        if token_type == "User":
            token = request.auth["user_token"]
            serializer = UserTokenSerializer(token)
        else:
            token = request.auth["service_account_token"]
            serializer = ServiceAccountTokenSerializer(token)

        return Response(serializer.data, status=status.HTTP_200_OK)


def _github_callback_redirect_uri():
    """redirect_uri registered with the GitHub app — must match at authorize and token exchange."""
    return f"{FRONTEND_URL}/service/oauth/github/callback"


def _github_hosts(is_enterprise):
    """(host_url, api_url) for the OAuth flow, or (None, None) if GHE isn't set up.

    Always from config, never the request or session: the callback sends the
    client secret to host_url. GITHUB_ENTERPRISE_INTEGRATION_HOST_URL is the
    GHE web URL (e.g. https://github.yourdomain.com); its API is at /api/v3.
    """
    if not is_enterprise:
        return "https://github.com", "https://api.github.com"
    parsed = urlparse(os.getenv("GITHUB_ENTERPRISE_INTEGRATION_HOST_URL", "").strip())
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        return None, None
    host_url = f"{parsed.scheme}://{parsed.netloc}"
    return host_url, f"{host_url}/api/v3"


def _safe_return_url(candidate):
    """Only allow same-origin root-relative redirect targets (open-redirect guard)."""
    if (
        isinstance(candidate, str)
        and candidate.startswith("/")
        and url_has_allowed_host_and_scheme(candidate, allowed_hosts=None)
    ):
        return candidate
    return "/"


def _github_param(request, *names):
    """Read a POST param under any spelling — CamelCaseMiddleWare may snake_case it."""
    for name in names:
        value = request.POST.get(name)
        if value is not None:
            return value
    return None


@require_POST
def github_integration_authorize(request):
    """Begin the GitHub secret-sync OAuth flow (POST-only, session-bound,
    CSRF token via form field)."""
    if not request.user.is_authenticated:
        return redirect(f"{FRONTEND_URL}/login?error=login_required")

    org_id = _github_param(request, "org_id", "orgId")
    name = _github_param(request, "name") or "GitHub OAuth credentials"
    return_url = _safe_return_url(_github_param(request, "return_url", "returnUrl"))

    if not org_id:
        return redirect(f"{FRONTEND_URL}{return_url}?error=missing_org")

    Organisation = apps.get_model("api", "Organisation")
    try:
        # Orgs pending deletion are locked.
        org = Organisation.objects.get(id=org_id, deleted_at__isnull=True)
    except (Organisation.DoesNotExist, ValidationError, ValueError):
        return redirect(f"{FRONTEND_URL}{return_url}?error=org_not_found")

    if not user_has_permission(
        request.user, "create", "IntegrationCredentials", org
    ):
        return redirect(f"{FRONTEND_URL}{return_url}?error=permission_denied")

    # Cloud pins github.com; self-hosted GHE uses the operator's configured host.
    is_cloud = settings.APP_HOST == "cloud"
    is_enterprise = (
        False
        if is_cloud
        else str(_github_param(request, "is_enterprise", "isEnterprise") or "").lower()
        in ("true", "1")
    )

    host_url, _ = _github_hosts(is_enterprise)
    client_id = (
        os.getenv("GITHUB_ENTERPRISE_INTEGRATION_CLIENT_ID")
        if is_enterprise
        else os.getenv("GITHUB_INTEGRATION_CLIENT_ID")
    )
    if not host_url or not client_id:
        return redirect(
            f"{FRONTEND_URL}{return_url}?error=integration_not_configured"
        )

    state = pysecrets.token_urlsafe(32)
    request.session["gh_int_state"] = state
    request.session["gh_int_org_id"] = str(org.id)
    request.session["gh_int_is_enterprise"] = is_enterprise
    request.session["gh_int_name"] = name
    request.session["gh_int_return_url"] = return_url
    request.session.save()

    params = {
        "client_id": client_id,
        "redirect_uri": _github_callback_redirect_uri(),
        "scope": GITHUB_INTEGRATION_SCOPE,
        "state": state,
        "prompt": "consent",
    }
    authorize_url = f"{host_url}/login/oauth/authorize"
    return redirect(f"{authorize_url}?{urlencode(params)}")


def github_integration_callback(request):
    """Complete the OAuth flow — trusted params come from the session set in
    authorize (gated by the state nonce), never from the request."""
    state = request.GET.get("state")
    expected_state = request.session.get("gh_int_state")

    # Reject anything not tied to a session we started (blocks unauth callers).
    if not state or not expected_state or state != expected_state:
        return redirect(f"{FRONTEND_URL}/?error=invalid_state")

    # One-time use: consume the flow state regardless of outcome.
    org_id = request.session.get("gh_int_org_id")
    is_enterprise = request.session.get("gh_int_is_enterprise", False)
    name = request.session.get("gh_int_name")
    return_url = _safe_return_url(request.session.get("gh_int_return_url", "/"))
    for key in (
        "gh_int_state",
        "gh_int_org_id",
        "gh_int_host_url",  # older versions only; hosts now come from config
        "gh_int_api_url",  # older versions only
        "gh_int_is_enterprise",
        "gh_int_name",
        "gh_int_return_url",
    ):
        request.session.pop(key, None)

    # Re-verify the caller still holds the permission the flow was started with.
    if not request.user.is_authenticated:
        return redirect(f"{FRONTEND_URL}/login?error=login_required")

    Organisation = apps.get_model("api", "Organisation")
    try:
        # Orgs pending deletion are locked.
        org = Organisation.objects.get(id=org_id, deleted_at__isnull=True)
    except (Organisation.DoesNotExist, ValidationError, ValueError):
        return redirect(f"{FRONTEND_URL}{return_url}?error=org_not_found")

    if not user_has_permission(
        request.user, "create", "IntegrationCredentials", org
    ):
        return redirect(f"{FRONTEND_URL}{return_url}?error=permission_denied")

    if request.GET.get("error"):
        # User denied the OAuth consent
        return redirect(f"{FRONTEND_URL}{return_url}?error=access_denied")

    code = request.GET.get("code")
    if not code:
        return redirect(f"{FRONTEND_URL}{return_url}?error=missing_code")

    # From config, never the session: the client secret is sent to this host,
    # and an older version stored a caller-chosen host in the session.
    host_url, api_url = _github_hosts(is_enterprise)
    if not host_url:
        return redirect(f"{FRONTEND_URL}{return_url}?error=integration_not_configured")

    client_id = (
        os.getenv("GITHUB_ENTERPRISE_INTEGRATION_CLIENT_ID")
        if is_enterprise
        else os.getenv("GITHUB_INTEGRATION_CLIENT_ID")
    )
    client_secret = (
        get_secret("GITHUB_ENTERPRISE_INTEGRATION_CLIENT_SECRET")
        if is_enterprise
        else get_secret("GITHUB_INTEGRATION_CLIENT_SECRET")
    )

    # Exchange code for token; allow_redirects=False stops the host bouncing the secret onward.
    response = requests.post(
        f"{host_url}/login/oauth/access_token",
        headers={"Accept": "application/json"},
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "redirect_uri": _github_callback_redirect_uri(),
        },
        allow_redirects=False,
    )

    access_token = response.json().get("access_token")
    if not access_token:
        return redirect(f"{FRONTEND_URL}{return_url}?error=token_exchange_failed")

    store_oauth_token("github", name, access_token, host_url, api_url, str(org.id))

    # Redirect back to Next.js app
    return redirect(f"{FRONTEND_URL}{return_url}")
