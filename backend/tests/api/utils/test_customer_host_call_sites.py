"""Every feature that calls a host a customer supplies, run on Phase Cloud.

Each one goes through `api.utils.safe_requests`, so it can't be pointed at an
address that isn't public: not directly, not by a redirect, and not by a name
that changes its address between the check and the request. What it reports
about a failure doesn't repeat what the host answered.

These run each feature's own code over a fake network: see tests/fake_network.py.
"""

import base64
import itertools
import json
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from django.test import RequestFactory

from api.utils.network import HOST_NOT_ALLOWED
from tests.fake_network import fake_network

PUBLIC = "93.184.216.34"
PRIVATE = "10.0.0.5"
INTERNAL_URL = "http://10.0.0.9:8000/internal"

# What an internal service would answer. It must never be shown to the user.
INTERNAL_ANSWER = "details of an internal service"
ANSWER_BODY = json.dumps(
    {
        "message": INTERNAL_ANSWER,
        "error": INTERNAL_ANSWER,
        "errors": [INTERNAL_ANSWER],
        "detail": INTERNAL_ANSWER,
    }
).encode()

OK = (200, {"Content-Type": "application/json"}, b"{}")
TO_INTERNAL = (302, {"Location": INTERNAL_URL}, b"")
SECRETS = [("API_KEY", "value", "")]


@pytest.fixture
def cloud(settings):
    settings.APP_HOST = "cloud"


def flips_after(lookups):
    """A DNS answer that is public for the first `lookups` lookups and private
    from then on: a name that changes its address after it was checked."""
    count = itertools.count()
    return lambda: PUBLIC if next(count) < lookups else PRIVATE


# ──────────────────────────────────────────────────────────────────────
# The features. Each takes the customer's URL and returns everything the
# user would be shown.
# ──────────────────────────────────────────────────────────────────────


def github_actions_sync(url):
    from api.utils.syncing.github.actions import sync_github_secrets

    return sync_github_secrets(SECRETS, "token", "repo", "owner", api_host=url)


def github_dependabot_sync(url):
    from api.utils.syncing.github.dependabot import sync_github_dependabot_secrets

    return sync_github_dependabot_secrets(SECRETS, "token", "repo", "owner", api_host=url)


def _with_credentials(module, credentials):
    return patch(f"{module}.get_credentials", return_value=credentials)


def _resolver_info():
    """Resolvers check the credential first; that isn't what is tested here."""
    return patch("backend.graphene.queries.syncing.get_readable_credential")


def nomad_sync(url):
    from api.utils.syncing.nomad.main import sync_nomad_secrets

    credentials = {"nomad_addr": url, "nomad_token_secret": "token"}
    with _with_credentials("api.utils.syncing.nomad.main", credentials):
        return sync_nomad_secrets(SECRETS, "credential-id", "app/prod")


def nomad_credential_test(url):
    from backend.graphene.queries.syncing import resolve_test_nomad_creds

    credentials = {"nomad_addr": url, "nomad_token_secret": "token"}
    with _with_credentials("api.utils.syncing.nomad.main", credentials), _resolver_info():
        return resolve_test_nomad_creds(None, MagicMock(), "credential-id")


VAULT_CREDENTIALS = {"vault_role_id": "role", "vault_secret_id": "secret"}


def vault_sync(url):
    from api.utils.syncing.vault.main import sync_vault_secrets

    credentials = {"vault_addr": url, **VAULT_CREDENTIALS}
    with _with_credentials("api.utils.syncing.vault.main", credentials):
        return sync_vault_secrets(SECRETS, "credential-id", "kv", "app")


def vault_credential_test(url):
    from backend.graphene.queries.syncing import resolve_test_vault_creds

    credentials = {"vault_addr": url, **VAULT_CREDENTIALS}
    with _with_credentials("api.utils.syncing.vault.main", credentials), _resolver_info():
        return resolve_test_vault_creds(None, MagicMock(), "credential-id")


def gitlab_sync(url):
    from api.utils.syncing.gitlab.main import sync_gitlab_secrets

    credentials = {"gitlab_host": url, "gitlab_token": "glpat-test"}
    with _with_credentials("api.utils.syncing.gitlab.main", credentials):
        return sync_gitlab_secrets(SECRETS, "credential-id", "group/project")


def gitlab_project_list(url):
    from backend.graphene.queries.syncing import resolve_gitlab_projects

    credentials = {"gitlab_host": url, "gitlab_token": "glpat-test"}
    with _with_credentials("api.utils.syncing.gitlab.main", credentials), _resolver_info():
        return resolve_gitlab_projects(None, MagicMock(), "credential-id")


def coolify_sync(url):
    from api.utils.syncing.coolify.main import sync_coolify_secrets

    credentials = {"coolify_url": url, "api_token": "token"}
    with _with_credentials("api.utils.syncing.coolify.main", credentials):
        return sync_coolify_secrets(SECRETS, "credential-id", "abc123")


def coolify_application_list(url):
    from backend.graphene.queries.syncing import resolve_coolify_applications

    credentials = {"coolify_url": url, "api_token": "token"}
    with _with_credentials("api.utils.syncing.coolify.main", credentials), _resolver_info():
        return resolve_coolify_applications(None, MagicMock(), "credential-id")


def litellm_credential_test(url):
    from ee.integrations.secrets.providers.litellm import LiteLLMProvider

    return LiteLLMProvider.validate_root_credentials({"gateway_url": url, "api_key": "sk-test"})


def rotation_credential_validation(url):
    """The check the Console runs before it saves a provider's credentials."""
    from ee.integrations.secrets.rotation.graphene import mutations

    values = {"gateway_url": url, "api_key": "sk-test"}
    with patch.object(mutations, "user_is_org_member", return_value=True), patch.object(
        mutations, "user_has_permission", return_value=True
    ), patch.object(mutations, "Organisation"), patch.object(
        mutations, "get_server_keypair", return_value=(b"\x01" * 32, b"\x02" * 32)
    ), patch.object(
        mutations, "decrypt_asymmetric", side_effect=lambda value, *keys: values[value]
    ):
        result = mutations.ValidateRotationCredentialsMutation.mutate(
            None, MagicMock(), "org-id", "litellm", {field: field for field in values}
        )
    return [result.valid, result.error]


def _rotation_failure(error):
    """What is stored with a failed rotation and shown with it. The exception's
    own text only goes to the server's log."""
    return [error.user_message, error.raw]


def litellm_mint(url):
    from ee.integrations.secrets.providers.exceptions import ProviderError
    from ee.integrations.secrets.providers.litellm import LiteLLMProvider

    try:
        return LiteLLMProvider.mint(
            {"gateway_url": url, "api_key": "sk-test"}, {}, caller_id="caller"
        )
    except ProviderError as error:
        return _rotation_failure(error)


def litellm_template_import(url):
    from ee.integrations.secrets.providers.exceptions import ProviderError
    from ee.integrations.secrets.providers.litellm import LiteLLMProvider

    try:
        return LiteLLMProvider.import_config_from_template(
            {"gateway_url": url, "api_key": "sk-test"}, "sk-template"
        )
    except ProviderError as error:
        return _rotation_failure(error)


def oidc_discovery(url):
    from api.views import sso

    sso._oidc_cache.clear()
    return sso._get_oidc_endpoints(url)


def oidc_token_exchange(url):
    from api.views.sso import _exchange_code_for_token

    return _sign_in(
        lambda: _exchange_code_for_token(
            f"{url}/token", {"code": "code"}, "client_secret_basic", "client", "secret"
        )
    )


def _generic_oidc_adapter(url):
    from api.authentication.adapters.generic.views import GenericOpenIDConnectAdapter

    class Adapter(GenericOpenIDConnectAdapter):
        provider_id = "test-oidc"
        oidc_config_url = f"{url}/.well-known/openid-configuration"
        default_config = {
            "access_token_url": f"{url}/token",
            "authorize_url": f"{url}/authorize",
            "profile_url": f"{url}/userinfo",
            "jwks_url": f"{url}/keys",
            "issuer": url,
        }

    return Adapter(MagicMock())


def _sign_in(step):
    """The sign-in callback reports any failure of the adapter with one code."""
    try:
        step()
    except Exception:
        return "authentication_failed"
    return "signed in"


def generic_oidc_userinfo(url):
    token = MagicMock(token="access-token")
    return _sign_in(lambda: _generic_oidc_adapter(url)._fetch_user_info(token))


def generic_oidc_id_token(url):
    import jwt

    token = jwt.encode({"sub": "user"}, "k" * 32, algorithm="HS256", headers={"kid": "key-1"})
    app = MagicMock(client_id="client")
    return _sign_in(lambda: _generic_oidc_adapter(url)._process_id_token(token, app))


def aws_iam_identity_login(url, headers=None):
    from api.views.identities.aws.iam import aws_iam_auth

    def encode(value):
        return base64.b64encode(value.encode()).decode()

    signed_at = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    payload = {
        "account": {"type": "service", "id": "12345678-1234-1234-1234-123456789abc"},
        "awsIam": {
            "httpRequestMethod": "POST",
            "httpRequestUrl": encode(url),
            "httpRequestHeaders": encode(
                json.dumps({"X-Amz-Date": signed_at, **(headers or {})})
            ),
            "httpRequestBody": encode("Action=GetCallerIdentity&Version=2011-06-15"),
        },
    }
    identity = MagicMock()
    identity.config = {"signatureTtlSeconds": 300, "stsEndpoint": url}
    account = MagicMock(server_wrapped_keyring="keyring")
    account.identities.filter.return_value = [identity]

    request = RequestFactory().post(
        "/identities/aws/iam", data=payload, content_type="application/json"
    )
    with patch("api.views.identities.aws.iam.resolve_service_account", return_value=account):
        return aws_iam_auth(request).content.decode()


FEATURES = [
    github_actions_sync,
    github_dependabot_sync,
    nomad_sync,
    nomad_credential_test,
    vault_sync,
    vault_credential_test,
    gitlab_sync,
    gitlab_project_list,
    coolify_sync,
    coolify_application_list,
    litellm_credential_test,
    rotation_credential_validation,
    litellm_mint,
    litellm_template_import,
    oidc_discovery,
    oidc_token_exchange,
    generic_oidc_userinfo,
    generic_oidc_id_token,
    aws_iam_identity_login,
]

every_feature = pytest.mark.parametrize("feature", FEATURES, ids=lambda f: f.__name__)


def shown_to_the_user(feature, url):
    """Run a feature, and return what it returned or raised, as text."""
    try:
        return repr(feature(url))
    except Exception as error:
        return f"{error!r} {error}"


def addresses(network):
    return {address for address, _ in network.dialled}


# ──────────────────────────────────────────────────────────────────────
# On Phase Cloud
# ──────────────────────────────────────────────────────────────────────


@every_feature
def test_reaches_a_public_host_at_the_address_that_was_checked(cloud, feature):
    with fake_network({"customer.example": PUBLIC}, {"customer.example": OK}) as network:
        shown_to_the_user(feature, "http://customer.example")

    assert network.requests, "the request didn't go through safe_requests"
    assert addresses(network) == {PUBLIC}
    assert set(network.hosts()) == {"customer.example"}


@every_feature
@pytest.mark.parametrize(
    "answer",
    [
        PRIVATE,
        "127.0.0.1",
        "169.254.169.254",
        [PUBLIC, PRIVATE],  # one private address among public ones
        [PUBLIC, "fd00::5"],  # public over IPv4, private over IPv6
        "::ffff:10.0.0.5",
    ],
    ids=str,
)
def test_never_connects_to_a_host_that_is_not_public(cloud, feature, answer):
    with fake_network({"customer.example": answer}, {"customer.example": OK}) as network:
        shown = shown_to_the_user(feature, "http://customer.example")

    assert network.dialled == []
    assert network.requests == []
    for address in [answer] if isinstance(answer, str) else answer:
        assert address not in shown


@every_feature
@pytest.mark.parametrize(
    "url",
    [
        "http://10.0.0.5",
        "http://127.0.0.1:8000",
        "http://2130706433",  # 127.0.0.1 as one number
        "http://0x7f.1",
        "http://[::1]",
        "http://[::ffff:10.0.0.5]",
        "http://[64:ff9b::a00:5]",  # NAT64 form of 10.0.0.5
    ],
)
def test_never_connects_to_an_address_that_is_not_public(cloud, feature, url):
    with fake_network() as network:
        shown_to_the_user(feature, url)

    assert network.dialled == []
    assert network.requests == []


@every_feature
@pytest.mark.parametrize("lookups", range(5))
def test_a_name_that_changes_its_address_is_never_followed(cloud, feature, lookups):
    """Whichever lookup the address changes at, including the one made right
    after the feature's own check, no connection goes to the new address."""
    dns = {"customer.example": flips_after(lookups)}
    with fake_network(dns, {"customer.example": OK}) as network:
        shown_to_the_user(feature, "http://customer.example")

    assert addresses(network) <= {PUBLIC}
    # Each connection came from one lookup, and that lookup's answer was public
    assert len(network.dialled) <= lookups


@every_feature
def test_a_redirect_to_an_internal_address_is_not_followed(cloud, feature):
    routes = {
        "customer.example": TO_INTERNAL,
        "10.0.0.9": (200, {"Content-Type": "application/json"}, ANSWER_BODY),
    }
    with fake_network({"customer.example": PUBLIC}, routes) as network:
        shown = shown_to_the_user(feature, "http://customer.example")

    assert addresses(network) == {PUBLIC}
    assert set(network.hosts()) == {"customer.example"}
    assert INTERNAL_ANSWER not in shown


@every_feature
@pytest.mark.parametrize("status", [400, 401, 403, 404, 500, 503])
def test_an_error_response_is_not_repeated_to_the_user(cloud, feature, status):
    routes = {"customer.example": (status, {"Content-Type": "application/json"}, ANSWER_BODY)}
    with fake_network({"customer.example": PUBLIC}, routes) as network:
        shown = shown_to_the_user(feature, "http://customer.example")

    assert network.requests
    assert INTERNAL_ANSWER not in shown


@every_feature
def test_an_unexpected_response_is_not_repeated_to_the_user(cloud, feature):
    """A 200 that isn't what the feature expects, e.g. from some other service."""
    routes = {"customer.example": (200, {"Content-Type": "text/plain"}, INTERNAL_ANSWER.encode())}
    with fake_network({"customer.example": PUBLIC}, routes) as network:
        shown = shown_to_the_user(feature, "http://customer.example")

    assert network.requests
    assert INTERNAL_ANSWER not in shown


@every_feature
def test_a_failed_connection_is_described_in_general_terms(cloud, feature):
    """Not with the address it resolved to, or how the connection failed."""
    with fake_network({"customer.example": PUBLIC}) as network:

        def refuse(family, socktype, proto, sockaddr, *args):
            network.dialled.append(sockaddr[:2])
            raise ConnectionRefusedError(111, "Connection refused")

        with patch("api.utils.safe_requests._dial", side_effect=refuse):
            shown = shown_to_the_user(feature, "http://customer.example:8200")

    assert network.dialled
    for detail in (PUBLIC, "Connection refused", "Errno", "ConnectionPool"):
        assert detail not in shown


# ──────────────────────────────────────────────────────────────────────
# What the user is told
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "feature",
    [
        github_actions_sync,
        github_dependabot_sync,
        nomad_sync,
        nomad_credential_test,
        vault_sync,
        vault_credential_test,
        gitlab_sync,
        gitlab_project_list,
        coolify_sync,
        coolify_application_list,
    ],
    ids=lambda f: f.__name__,
)
def test_a_refused_host_is_named_as_not_allowed(cloud, feature):
    """The same message whether the name is refused when the feature checks
    it or when the connection is made."""
    for lookups in (0, 1, 2, 3):
        dns = {"customer.example": flips_after(lookups)}
        with fake_network(dns, {"customer.example": OK}) as network:
            shown = shown_to_the_user(feature, "http://customer.example")

        if not network.requests:
            assert HOST_NOT_ALLOWED in shown.replace("\\'", "'")
            assert PRIVATE not in shown


def test_github_sync_keeps_the_status_and_a_hint(cloud):
    routes = {
        "customer.example": lambda handler: (
            (200, {}, b"{}")
            if handler.path.endswith("/rate_limit")
            else (403, {"Content-Type": "application/json"}, ANSWER_BODY)
        )
    }
    with fake_network({"customer.example": PUBLIC}, routes):
        ok, result = github_actions_sync("http://customer.example")

    assert ok is False
    assert result["response_code"] == 403
    assert result["message"] == (
        "Failed to fetch repository public key: HTTP 403: access was denied. "
        "Check the token and its permissions."
    )


def test_nomad_sync_keeps_the_status_and_a_hint(cloud):
    routes = {"customer.example": (403, {}, ANSWER_BODY)}
    with fake_network({"customer.example": PUBLIC}, routes):
        ok, result = nomad_sync("http://customer.example")

    assert ok is False
    assert result["error"] == (
        "An error occurred: HTTP 403: access was denied. Check the token and its "
        "permissions."
    )


def test_vault_sync_keeps_the_status_and_a_hint(cloud):
    routes = {"customer.example": (403, {"Content-Type": "application/json"}, ANSWER_BODY)}
    with fake_network({"customer.example": PUBLIC}, routes):
        ok, result = vault_sync("http://customer.example")

    assert ok is False
    assert result["error"] == (
        "An error occurred: HTTP 403: access was denied. Check the token and its "
        "permissions."
    )


def test_gitlab_sync_keeps_the_status_and_a_hint(cloud):
    routes = {"customer.example": (401, {"Content-Type": "application/json"}, ANSWER_BODY)}
    with fake_network({"customer.example": PUBLIC}, routes):
        ok, result = gitlab_sync("http://customer.example")

    assert ok is False
    assert result["error"] == (
        "An error occurred: Error fetching existing secrets: HTTP 401: the "
        "credentials were rejected. Check the token."
    )


def test_coolify_keeps_its_own_messages(cloud):
    routes = {"customer.example": (401, {"Content-Type": "application/json"}, ANSWER_BODY)}
    with fake_network({"customer.example": PUBLIC}, routes):
        ok, result = coolify_sync("http://customer.example")

    assert ok is False
    assert result["message"] == (
        "Error fetching Coolify environment variables: Coolify rejected the API "
        "token. Check that it is valid."
    )


def test_coolify_still_recognizes_a_disabled_api(cloud):
    body = json.dumps({"message": "API is disabled."}).encode()
    routes = {"customer.example": (403, {"Content-Type": "application/json"}, body)}
    with fake_network({"customer.example": PUBLIC}, routes):
        ok, result = coolify_sync("http://customer.example")

    assert ok is False
    assert "The Coolify API is disabled" in result["message"]


def test_litellm_failure_keeps_the_status_but_not_the_body(cloud):
    from ee.integrations.secrets.providers.exceptions import ProviderAuthError
    from ee.integrations.secrets.providers.litellm import LiteLLMProvider

    routes = {"customer.example": (401, {"Content-Type": "application/json"}, ANSWER_BODY)}
    with fake_network({"customer.example": PUBLIC}, routes):
        with pytest.raises(ProviderAuthError) as error:
            LiteLLMProvider.mint(
                {"gateway_url": "http://customer.example", "api_key": "sk-test"},
                {},
                caller_id="caller",
            )

    assert error.value.raw["status"] == 401
    assert "body" not in error.value.raw
    assert error.value.user_message == (
        "Provider authentication failed. Update the root credentials and resume rotation."
    )


def test_litellm_credential_test_fails_for_a_host_that_is_not_public(cloud):
    with fake_network({"customer.example": PRIVATE}, {"customer.example": OK}) as network:
        assert litellm_credential_test("http://customer.example") is False
        assert litellm_credential_test("http://10.0.0.5:9200") is False

    assert network.dialled == []


def test_litellm_credential_test_passes_for_a_public_gateway(cloud):
    with fake_network({"customer.example": PUBLIC}, {"customer.example": OK}) as network:
        assert litellm_credential_test("http://customer.example:4000") is True

    assert network.dialled == [(PUBLIC, 4000)]
    assert network.requests[0]["path"] == "/health/readiness"
    assert network.requests[0]["headers"]["Authorization"] == "Bearer sk-test"


def test_rotation_credential_validation_reports_only_whether_it_passed(cloud):
    routes = {"customer.example": (500, {"Content-Type": "application/json"}, ANSWER_BODY)}
    with fake_network({"customer.example": PUBLIC}, routes):
        valid, error = rotation_credential_validation("http://customer.example")

    assert valid is False
    assert error == (
        "The provider rejected these credentials. Verify the key is correct and "
        "has the required permissions, then try again."
    )


@pytest.mark.parametrize("app_host", ["cloud", "self"])
def test_rotation_credential_validation_does_not_repeat_an_unexpected_error(settings, app_host):
    from ee.integrations.secrets.providers.litellm import LiteLLMProvider

    settings.APP_HOST = app_host
    failure = RuntimeError(INTERNAL_ANSWER)
    with patch.object(LiteLLMProvider, "validate_root_credentials", side_effect=failure):
        valid, error = rotation_credential_validation("http://customer.example")

    assert valid is False
    assert error == "Unexpected error while contacting the provider."


def test_rotation_providers_with_their_own_api_host_still_report_its_answer(cloud):
    """Only a host the customer supplies is treated as untrusted."""
    from ee.integrations.secrets.providers.exceptions import ProviderAuthError
    from ee.integrations.secrets.providers.http import request

    body = json.dumps({"error": {"message": "Incorrect API key provided"}}).encode()
    routes = {"api.provider.example": (401, {"Content-Type": "application/json"}, body)}
    with fake_network({"api.provider.example": PUBLIC}, routes):
        with pytest.raises(ProviderAuthError) as error:
            request("GET", "http://api.provider.example/v1/keys")

    assert error.value.user_message == (
        "Provider authentication failed: Incorrect API key provided"
    )
    assert "Incorrect API key provided" in error.value.raw["body"]


# ──────────────────────────────────────────────────────────────────────
# The Host header
# ──────────────────────────────────────────────────────────────────────


@every_feature
def test_the_host_header_is_always_the_host_that_was_checked(cloud, feature):
    with fake_network({"customer.example": PUBLIC}, {"customer.example": OK}) as network:
        shown_to_the_user(feature, "http://customer.example:8200")

    assert network.requests
    assert set(network.hosts()) == {"customer.example:8200"}


@pytest.mark.parametrize("name", ["Host", "host", "HOST", "hOsT"])
@pytest.mark.parametrize("app_host", ["cloud", "self"])
def test_aws_iam_identity_login_refuses_a_host_header_for_another_host(
    settings, app_host, name
):
    """The signed request's headers come from the caller. Header names are
    case-insensitive, so every spelling of Host has to match the endpoint."""
    settings.APP_HOST = app_host

    with fake_network({"customer.example": PUBLIC}, {"customer.example": OK}) as network:
        shown = aws_iam_identity_login(
            "http://customer.example", headers={name: "internal.example"}
        )

    assert "STS endpoint mismatch" in shown
    assert network.requests == []


def test_aws_iam_identity_login_accepts_a_host_header_for_the_endpoint(cloud):
    with fake_network({"customer.example": PUBLIC}, {"customer.example": OK}) as network:
        aws_iam_identity_login("http://customer.example", headers={"HOST": "customer.example"})

    assert network.hosts() == ["customer.example"]


# ──────────────────────────────────────────────────────────────────────
# GitLab's own redirect rule
# ──────────────────────────────────────────────────────────────────────


def test_gitlab_follows_a_redirect_on_the_same_host_through_a_checked_connection(cloud):
    from api.utils.syncing.gitlab.main import gitlab_request

    def route(handler):
        if handler.path == "/api/v4/user":
            return (301, {"Location": "http://gitlab.example/api/v4/user/"}, b"")
        return (200, {"Content-Type": "application/json"}, b'{"id": 1}')

    with fake_network({"gitlab.example": PUBLIC}, {"gitlab.example": route}) as network:
        response = gitlab_request("GET", "http://gitlab.example/api/v4/user")

    assert response.json() == {"id": 1}
    assert addresses(network) == {PUBLIC}


def test_gitlab_does_not_follow_a_redirect_to_another_host(cloud):
    from api.utils.syncing.gitlab.main import gitlab_request

    dns = {"gitlab.example": PUBLIC, "other.example": "93.184.216.35"}
    routes = {
        "gitlab.example": (302, {"Location": "http://other.example/api/v4/user"}, b""),
        "other.example": OK,
    }
    with fake_network(dns, routes) as network:
        with pytest.raises(Exception, match="redirected the request to another address"):
            gitlab_request("GET", "http://gitlab.example/api/v4/user")

    assert network.hosts() == ["gitlab.example"]


def test_gitlab_same_host_redirect_is_refused_if_the_name_changed_its_address(cloud):
    from api.utils.syncing.gitlab.main import gitlab_request

    # Lookups: the first request, the check of the redirect, the second request
    dns = {"gitlab.example": flips_after(2)}
    routes = {"gitlab.example": (301, {"Location": "http://gitlab.example/api/v4/user/"}, b"")}
    with fake_network(dns, routes) as network:
        with pytest.raises(Exception) as error:
            gitlab_request("GET", "http://gitlab.example/api/v4/user")

    assert HOST_NOT_ALLOWED in str(error.value)
    assert network.dialled == [(PUBLIC, 80)]


# ──────────────────────────────────────────────────────────────────────
# Self-hosted: unchanged
# ──────────────────────────────────────────────────────────────────────

# Not aws_iam_identity_login: that endpoint has always refused a private STS
# endpoint, self-hosted or not.
SELF_HOSTED_FEATURES = [f for f in FEATURES if f is not aws_iam_identity_login]


@pytest.mark.parametrize("feature", SELF_HOSTED_FEATURES, ids=lambda f: f.__name__)
@pytest.mark.parametrize("app_host", [None, "self"])
def test_self_hosted_reaches_an_internal_host(settings, feature, app_host):
    settings.APP_HOST = app_host

    with fake_network({"internal.example": "127.0.0.1"}, {"internal.example": OK}) as network:
        shown_to_the_user(feature, f"http://internal.example:{network.port}")

    assert network.requests
    assert set(network.hosts()) == {f"internal.example:{network.port}"}


@pytest.mark.parametrize(
    "feature",
    [github_actions_sync, nomad_sync, gitlab_sync],
    ids=lambda f: f.__name__,
)
def test_self_hosted_still_reports_what_the_host_answered(settings, feature):
    settings.APP_HOST = "self"

    def route(handler):
        if handler.path.endswith("/rate_limit"):
            return (200, {}, b"{}")
        return (403, {"Content-Type": "application/json"}, ANSWER_BODY)

    with fake_network({"internal.example": "127.0.0.1"}, {"internal.example": route}) as network:
        shown = shown_to_the_user(feature, f"http://internal.example:{network.port}")

    # Nomad reports requests' own error, which names the status and the URL
    assert INTERNAL_ANSWER in shown or "403 Client Error" in shown


def test_self_hosted_aws_iam_identity_still_refuses_a_private_sts_endpoint(settings):
    settings.APP_HOST = "self"

    with fake_network({"internal.example": "127.0.0.1"}, {"internal.example": OK}) as network:
        shown = aws_iam_identity_login(f"http://internal.example:{network.port}")

    assert "Invalid STS endpoint configuration" in shown
    assert network.requests == []
