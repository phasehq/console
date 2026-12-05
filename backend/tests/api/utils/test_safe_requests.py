"""On Phase Cloud, a request to a customer-supplied host resolves the name once,
checks every address, and connects to an address it checked. Redirects get the
same treatment on every hop.

These run the real client, redirect handling and TLS over a fake network: see
tests/fake_network.py.
"""

import json
import socket

import hvac
import jwt
import pytest
import requests
from django.core.exceptions import ValidationError

from api.utils import safe_requests
from api.utils.network import HOST_NOT_ALLOWED, validate_url_is_safe
from api.utils.safe_requests import (
    SafePyJWKClient,
    SafeSession,
    UnsafeURLError,
    describe_error,
    describe_response,
)
from tests.fake_network import fake_network

PUBLIC = "93.184.216.34"
OTHER_PUBLIC = "93.184.216.35"
PUBLIC_V6 = "2606:2800:220:1:248:1893:25c8:1946"
PRIVATE = "10.0.0.5"
METADATA = "http://169.254.170.2/v2/metadata"

OK = (200, {"Content-Type": "application/json"}, b"{}")
TO_METADATA = (302, {"Location": METADATA}, b"")


def changing(*answers):
    """A DNS answer that is different on every lookup."""
    answers = iter(answers)
    return lambda: next(answers)


@pytest.fixture
def cloud(settings):
    settings.APP_HOST = "cloud"


# ──────────────────────────────────────────────────────────────────────
# The address that is checked is the address that is used
# ──────────────────────────────────────────────────────────────────────


def test_connects_to_the_address_it_checked(cloud):
    with fake_network({"ghe.example": PUBLIC}, {"ghe.example": OK}) as network:
        response = safe_requests.get("http://ghe.example/api/v3/user")

    assert response.status_code == 200
    assert network.lookups == ["ghe.example"]
    assert network.dialled == [(PUBLIC, 80)]


def test_a_name_that_changes_its_address_after_the_lookup_is_never_followed(cloud):
    """DNS rebinding: public on the first lookup, private on every later one.
    There is no later one: the connection goes to the address that was checked."""
    dns = {"rebind.example": changing(PUBLIC, PRIVATE, PRIVATE, PRIVATE)}
    with fake_network(dns, {"rebind.example": OK}) as network:
        response = safe_requests.get("http://rebind.example/")

    assert response.status_code == 200
    assert network.lookups == ["rebind.example"]
    assert network.dialled == [(PUBLIC, 80)]


def test_a_name_that_changes_its_address_after_an_earlier_check_is_refused(cloud):
    """A URL is often validated first, e.g. when it is saved, and requested
    later. The request does its own check, so passing the first isn't enough."""
    dns = {"rebind.example": changing(PUBLIC, PRIVATE)}
    with fake_network(dns, {"rebind.example": OK}) as network:
        validate_url_is_safe("http://rebind.example/")
        with pytest.raises(UnsafeURLError):
            safe_requests.get("http://rebind.example/")

    assert network.dialled == []
    assert network.requests == []


@pytest.mark.parametrize(
    "answer",
    [
        [PUBLIC, PRIVATE],
        [PRIVATE, PUBLIC],
        [PUBLIC, "fd00:ec2::254"],  # public A record, private AAAA record
        [PUBLIC_V6, "127.0.0.1"],
        [PUBLIC, "::ffff:169.254.170.2"],
        [PUBLIC, "64:ff9b::a9fe:aa02"],  # NAT64 form of 169.254.170.2
        [PUBLIC, "2002:a9fe:aa02::"],  # 6to4 form of 169.254.170.2
    ],
)
def test_a_name_with_any_restricted_address_is_refused(cloud, answer):
    with fake_network({"sneaky.example": answer}, {"sneaky.example": OK}) as network:
        with pytest.raises(UnsafeURLError) as error:
            safe_requests.get("http://sneaky.example/")

    assert str(error.value) == HOST_NOT_ALLOWED
    assert network.lookups == ["sneaky.example"]
    assert network.dialled == []


def test_falls_back_to_the_next_checked_address(cloud):
    with fake_network({"dual.example": [PUBLIC_V6, PUBLIC]}, {"dual.example": OK}) as network:
        real_dial = network.dial

        def dial(family, socktype, proto, sockaddr, *args):
            if family == socket.AF_INET6:
                network.dialled.append((sockaddr[0], sockaddr[1]))
                raise OSError("Network is unreachable")
            return real_dial(family, socktype, proto, sockaddr, *args)

        safe_requests._dial.side_effect = dial
        response = safe_requests.get("http://dual.example/")

    assert response.status_code == 200
    assert network.lookups == ["dual.example"]
    assert network.dialled == [(PUBLIC_V6, 80), (PUBLIC, 80)]


def test_reuses_the_checked_connection_within_a_session(cloud):
    dns = {"nomad.example": changing(PUBLIC, PRIVATE)}
    with fake_network(dns, {"nomad.example": OK}) as network:
        with SafeSession() as session:
            session.get("http://nomad.example/v1/acl/token/self")
            session.put("http://nomad.example/v1/var/app")

    assert network.lookups == ["nomad.example"]
    assert network.dialled == [(PUBLIC, 80)]
    assert [request["method"] for request in network.requests] == ["GET", "PUT"]


def test_dial_opens_a_socket_with_the_timeout_and_options():
    """The one function the fake network replaces."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    try:
        sock = safe_requests._dial(
            socket.AF_INET,
            socket.SOCK_STREAM,
            0,
            server.getsockname(),
            3.5,
            None,
            [(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)],
        )
        try:
            assert sock.getpeername() == server.getsockname()
            assert sock.gettimeout() == 3.5
            assert sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY) != 0
        finally:
            sock.close()
    finally:
        server.close()


# ──────────────────────────────────────────────────────────────────────
# Addresses in every form
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://127.0.0.1:8000/",
        "http://10.0.0.5:9200/",
        "http://172.16.5.4/",
        "http://192.168.1.1/",
        "http://100.64.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://169.254.170.2/v2/metadata",
        "http://0.0.0.0/",
        "http://2130706433/",  # 127.0.0.1 as one number
        "http://0x7f000001/",
        "http://0x7f.1/",
        "http://017700000001/",  # octal
        "http://0177.0.0.1/",
        "http://127.1/",
        "http://0/",
        "http://[::1]/",
        "http://[::]/",
        "http://[fd00:ec2::254]/",
        "http://[fe80::1]/",
        "http://[::ffff:127.0.0.1]/",  # IPv4-mapped
        "http://[::ffff:a9fe:aa02]/",
        "http://[::127.0.0.1]/",  # IPv4-compatible
        "http://[64:ff9b::7f00:1]/",  # NAT64
        "http://[64:ff9b::a9fe:aa02]/",
        "http://[64:ff9b:1::a00:5]/",
        "http://[2002:7f00:1::]/",  # 6to4
        "http://[2002:a9fe:aa02::1]/",
        "http://[2001:0:7f00:1::]/",  # Teredo
        "http://localhost/",
        "http://localhost./",
        "http://LOCALHOST/",
        "http://internal.example/",
        "http://internal.example./",
        "http://public@127.0.0.1/",
        "http://public:password@169.254.170.2/",
        "http://ghe.example@10.0.0.5/",
        "https://127.0.0.1/",
        "https://internal.example:8200/",
    ],
)
def test_cloud_blocks_restricted_addresses_in_any_form(cloud, url):
    dns = {"localhost": "127.0.0.1", "internal.example": PRIVATE, "ghe.example": PUBLIC}
    with fake_network(dns, {"ghe.example": OK}) as network:
        with pytest.raises(UnsafeURLError) as error:
            safe_requests.get(url)

    assert str(error.value) == HOST_NOT_ALLOWED
    assert network.dialled == []
    assert network.requests == []


@pytest.mark.parametrize(
    "url",
    [
        "http://[fe80::1%25eth0]/",  # a zone id
        "http://public＠127.0.0.1/",  # a fullwidth @
        "http://①②⑦.⓪.⓪.①/",  # 127.0.0.1 in circled digits
        "ftp://ghe.example/",
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
    ],
)
def test_cloud_refuses_urls_it_cannot_read_as_http(cloud, url):
    with fake_network({"ghe.example": PUBLIC}, {"ghe.example": OK}) as network:
        with pytest.raises(requests.RequestException):
            safe_requests.get(url)

    assert network.dialled == []
    assert network.requests == []


def test_a_backslash_cannot_point_the_request_somewhere_else(cloud):
    """requests reads the host before the backslash; so does the check."""
    dns = {"ghe.example": PUBLIC}
    with fake_network(dns, {"ghe.example": OK}) as network:
        safe_requests.get("http://ghe.example\\@127.0.0.1/")

    assert network.dialled == [(PUBLIC, 80)]
    assert network.hosts() == ["ghe.example"]


def test_cloud_blocks_url_that_parsers_read_differently(cloud):
    """urllib.parse reads this host as the metadata address, urllib3 as ghe.example."""
    request = requests.Request("GET", "http://ghe.example/").prepare()
    request.url = "http://ghe.example\\@169.254.170.2/"

    with fake_network({"ghe.example": PUBLIC}, {"ghe.example": OK}) as network:
        with pytest.raises(UnsafeURLError):
            SafeSession().send(request)

    assert network.dialled == []


@pytest.mark.parametrize(
    "url, dialled",
    [
        ("http://vault.example:8200/v1/sys/health", (PUBLIC, 8200)),
        ("http://nomad.example:4646/v1/acl/token/self", (PUBLIC, 4646)),
        ("http://coolify.example:8000/api/v1/applications", (PUBLIC, 8000)),
        ("http://ghe.example:9200/", (PUBLIC, 9200)),
        ("http://93.184.216.34:8080/", (PUBLIC, 8080)),
        ("http://v6.example:8443/", (PUBLIC_V6, 8443)),
        ("http://[2606:2800:220:1:248:1893:25c8:1946]:8443/", (PUBLIC_V6, 8443)),
    ],
)
def test_cloud_allows_any_port_on_a_public_host(cloud, url, dialled):
    dns = {
        "vault.example": PUBLIC,
        "nomad.example": PUBLIC,
        "coolify.example": PUBLIC,
        "ghe.example": PUBLIC,
        "v6.example": PUBLIC_V6,
    }
    routes = dict.fromkeys([*dns, PUBLIC, PUBLIC_V6], OK)
    with fake_network(dns, routes) as network:
        response = safe_requests.get(url)

    assert response.status_code == 200
    assert network.dialled == [dialled]


# ──────────────────────────────────────────────────────────────────────
# Redirects
# ──────────────────────────────────────────────────────────────────────

DNS = {
    "ghe.example": PUBLIC,
    "moved.example": OTHER_PUBLIC,
    "internal.example": PRIVATE,
}


def test_cloud_blocks_redirect_to_restricted_address(cloud):
    with fake_network(DNS, {"ghe.example": TO_METADATA}) as network:
        with pytest.raises(UnsafeURLError) as error:
            safe_requests.get("http://ghe.example/api/v3/user/repos")

    assert str(error.value) == HOST_NOT_ALLOWED
    assert network.hosts() == ["ghe.example"]
    assert network.dialled == [(PUBLIC, 80)]


def test_cloud_blocks_redirect_to_host_resolving_to_private_address(cloud):
    routes = {
        "ghe.example": (301, {"Location": "http://internal.example/"}, b""),
        "internal.example": OK,
    }
    with fake_network(DNS, routes) as network:
        with pytest.raises(UnsafeURLError):
            safe_requests.get("http://ghe.example/")

    assert network.hosts() == ["ghe.example"]
    assert network.dialled == [(PUBLIC, 80)]


def test_cloud_blocks_redirect_to_a_name_with_one_private_address(cloud):
    dns = {"ghe.example": PUBLIC, "sneaky.example": [OTHER_PUBLIC, PRIVATE]}
    routes = {
        "ghe.example": (302, {"Location": "http://sneaky.example/"}, b""),
        "sneaky.example": OK,
    }
    with fake_network(dns, routes) as network:
        with pytest.raises(UnsafeURLError):
            safe_requests.get("http://ghe.example/")

    assert network.hosts() == ["ghe.example"]
    assert network.dialled == [(PUBLIC, 80)]


def test_cloud_checks_every_hop_of_a_redirect_chain(cloud):
    routes = {
        "ghe.example": (302, {"Location": "http://moved.example/"}, b""),
        "moved.example": TO_METADATA,
    }
    with fake_network(DNS, routes) as network:
        with pytest.raises(UnsafeURLError):
            safe_requests.get("http://ghe.example/")

    assert network.hosts() == ["ghe.example", "moved.example"]
    assert network.dialled == [(PUBLIC, 80), (OTHER_PUBLIC, 80)]
    assert network.lookups == ["ghe.example", "moved.example"]


@pytest.mark.parametrize("helper", ["post", "put", "delete"])
def test_cloud_blocks_method_preserving_redirects(cloud, helper):
    with fake_network(DNS, {"ghe.example": (307, {"Location": METADATA}, b"")}) as network:
        with pytest.raises(UnsafeURLError):
            getattr(safe_requests, helper)("http://ghe.example/secret")

    assert network.hosts() == ["ghe.example"]


def test_cloud_follows_redirect_to_allowed_address(cloud):
    routes = {
        "ghe.example": (301, {"Location": "http://moved.example/repositories/1"}, b""),
        "moved.example": OK,
    }
    with fake_network(DNS, routes) as network:
        response = safe_requests.get("http://ghe.example/repos/acme/old-name")

    assert response.status_code == 200
    assert response.url == "http://moved.example/repositories/1"
    assert network.hosts() == ["ghe.example", "moved.example"]
    assert network.dialled == [(PUBLIC, 80), (OTHER_PUBLIC, 80)]


def test_cloud_blocks_restricted_first_request(cloud):
    with fake_network(DNS, {"internal.example": OK}) as network:
        with pytest.raises(UnsafeURLError):
            safe_requests.get("http://internal.example/")

    assert network.requests == []


def test_blocked_request_is_a_requests_exception():
    """Providers already handle requests.RequestException."""
    assert issubclass(UnsafeURLError, requests.RequestException)


# ──────────────────────────────────────────────────────────────────────
# The hostname is still what the server sees
# ──────────────────────────────────────────────────────────────────────


def test_host_header_keeps_the_hostname(cloud):
    dns = {"vault.example": PUBLIC}
    with fake_network(dns, {"vault.example": OK}) as network:
        safe_requests.get("http://vault.example:8200/v1/sys/health")
        safe_requests.get("http://vault.example/v1/sys/health")

    assert network.hosts() == ["vault.example:8200", "vault.example"]
    assert network.dialled == [(PUBLIC, 8200), (PUBLIC, 80)]


def test_tls_uses_the_hostname_for_sni_and_verifies_the_certificate_against_it(cloud):
    dns = {"vault.example": PUBLIC}
    with fake_network(dns, {"vault.example": OK}, tls=["vault.example"]) as network:
        response = safe_requests.get(
            "https://vault.example/v1/sys/health", verify=network.ca_bundle
        )

    assert response.status_code == 200
    assert network.dialled == [(PUBLIC, 443)]
    assert network.sni == ["vault.example"]
    assert network.hosts() == ["vault.example"]


def test_tls_rejects_a_certificate_for_another_hostname(cloud):
    dns = {"vault.example": PUBLIC, "other.example": PUBLIC}
    with fake_network(dns, {"other.example": OK}, tls=["vault.example"]) as network:
        with pytest.raises(requests.exceptions.SSLError):
            safe_requests.get("https://other.example/", verify=network.ca_bundle)

    assert network.requests == []


def test_tls_rejects_a_certificate_from_an_unknown_authority(cloud):
    dns = {"vault.example": PUBLIC}
    with fake_network(dns, {"vault.example": OK}, tls=["vault.example"]) as network:
        with pytest.raises(requests.exceptions.SSLError):
            safe_requests.get("https://vault.example/")

    assert network.requests == []


@pytest.mark.parametrize("variable", ["REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"])
def test_tls_still_uses_a_ca_bundle_set_in_the_environment(cloud, monkeypatch, variable):
    dns = {"vault.example": PUBLIC}
    with fake_network(dns, {"vault.example": OK}, tls=["vault.example"]) as network:
        monkeypatch.setenv(variable, network.ca_bundle)
        response = safe_requests.get("https://vault.example/")
        with SafeSession() as session:
            session.get("https://vault.example/", verify=True)

    assert response.status_code == 200
    assert len(network.requests) == 2


def test_tls_verification_can_still_be_turned_off_by_the_caller(cloud):
    dns = {"vault.example": PUBLIC}
    with fake_network(dns, {"vault.example": OK}, tls=["vault.example"]) as network:
        with pytest.warns(Warning):
            response = safe_requests.get("https://vault.example/", verify=False)

    assert response.status_code == 200
    assert network.sni == ["vault.example"]


def test_request_options_are_passed_through(cloud):
    dns = {"ghe.example": PUBLIC}
    with fake_network(dns, {"ghe.example": OK}) as network:
        safe_requests.put(
            "http://ghe.example/repos/acme/app/actions/secrets/KEY",
            headers={"Authorization": "Bearer token", "X-Custom": "1"},
            json={"encrypted_value": "abc"},
            params={"page": 2},
            timeout=(3, 7),
        )

    (request,) = network.requests
    assert request["method"] == "PUT"
    assert request["path"] == "/repos/acme/app/actions/secrets/KEY?page=2"
    assert request["headers"]["Authorization"] == "Bearer token"
    assert request["headers"]["X-Custom"] == "1"
    assert request["body"] == b'{"encrypted_value": "abc"}'
    assert network.dial_timeouts == [3]


# ──────────────────────────────────────────────────────────────────────
# Proxies
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "variable", ["HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"]
)
def test_cloud_ignores_proxy_environment_variables(cloud, monkeypatch, variable):
    """A proxy would resolve the name itself, where the check can't see."""
    monkeypatch.setenv(variable, "http://127.0.0.1:3128")
    with fake_network({"ghe.example": PUBLIC}, {"ghe.example": OK}) as network:
        response = safe_requests.get("http://ghe.example/")

    assert response.status_code == 200
    assert network.dialled == [(PUBLIC, 80)]


def test_cloud_ignores_no_proxy(cloud, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "internal.example,10.0.0.0/8")
    with fake_network(DNS) as network:
        with pytest.raises(UnsafeURLError):
            safe_requests.get("http://internal.example/")

    assert network.dialled == []


def test_cloud_refuses_an_explicit_proxy(cloud):
    with fake_network({"ghe.example": PUBLIC}, {"ghe.example": OK}) as network:
        with pytest.raises(UnsafeURLError):
            safe_requests.get(
                "http://ghe.example/", proxies={"http": "http://127.0.0.1:3128"}
            )

    assert network.dialled == []
    assert network.requests == []


# ──────────────────────────────────────────────────────────────────────
# Failures that aren't about the address
# ──────────────────────────────────────────────────────────────────────


def test_a_name_that_does_not_resolve_is_a_connection_error(cloud):
    with fake_network():
        with pytest.raises(requests.ConnectionError) as error:
            safe_requests.get("http://nonexistent.example/")

    assert not isinstance(error.value, UnsafeURLError)


def test_a_refused_connection_is_a_connection_error(cloud):
    with fake_network({"ghe.example": PUBLIC}):
        safe_requests._dial.side_effect = ConnectionRefusedError(111, "Connection refused")
        with pytest.raises(requests.ConnectionError):
            safe_requests.get("http://ghe.example/")


def test_a_connect_timeout_is_a_timeout(cloud):
    with fake_network({"ghe.example": PUBLIC}):
        safe_requests._dial.side_effect = socket.timeout("timed out")
        with pytest.raises(requests.exceptions.ConnectTimeout):
            safe_requests.get("http://ghe.example/", timeout=1)


# ──────────────────────────────────────────────────────────────────────
# Self-hosted
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("app_host", [None, "self"])
def test_self_hosted_reaches_private_addresses(settings, app_host):
    """Self-hosted deployments may legitimately point at internal hosts."""
    settings.APP_HOST = app_host

    with fake_network({"internal.example": "127.0.0.1"}, {"internal.example": OK}) as network:
        response = safe_requests.get(f"http://internal.example:{network.port}/")
        with SafeSession() as session:
            session.get(f"http://127.0.0.1:{network.port}/")

    assert response.status_code == 200
    assert len(network.requests) == 2


@pytest.mark.parametrize("app_host", [None, "self"])
def test_self_hosted_follows_redirects_unchecked(settings, app_host):
    settings.APP_HOST = app_host

    with fake_network({"ghe.example": "127.0.0.1"}) as network:
        network.routes = {
            "ghe.example": (302, {"Location": f"http://127.0.0.1:{network.port}/"}, b""),
            "127.0.0.1": OK,
        }
        response = safe_requests.get(f"http://ghe.example:{network.port}/")

    assert response.status_code == 200
    assert [request["host"].split(":")[0] for request in network.requests] == [
        "ghe.example",
        "127.0.0.1",
    ]


def test_self_hosted_is_plain_requests(settings, monkeypatch):
    """Including the environment's proxy settings."""
    settings.APP_HOST = "self"

    assert SafeSession().trust_env is True
    assert not isinstance(
        SafeSession().get_adapter("https://vault.example"), safe_requests.PinnedHTTPAdapter
    )


def test_cloud_session_ignores_the_environment(cloud):
    session = SafeSession()

    assert session.trust_env is False
    for scheme in ("http://", "https://"):
        assert isinstance(
            session.get_adapter(f"{scheme}vault.example"), safe_requests.PinnedHTTPAdapter
        )


# ──────────────────────────────────────────────────────────────────────
# Signing keys
# ──────────────────────────────────────────────────────────────────────



def jwks_response():
    """A key set with one RSA signing key, as an identity provider serves it."""
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    body = json.dumps({"keys": [{**jwk, "kid": "key-1", "use": "sig"}]})
    return (200, {"Content-Type": "application/json"}, body.encode())


def test_jwks_are_fetched_from_the_checked_address_on_cloud(cloud):
    dns = {"idp.example": changing(PUBLIC, PRIVATE)}
    with fake_network(dns, {"idp.example": jwks_response()}) as network:
        keys = SafePyJWKClient("http://idp.example/keys").get_signing_keys()

    assert [key.key_id for key in keys] == ["key-1"]
    assert network.lookups == ["idp.example"]
    assert network.dialled == [(PUBLIC, 80)]


def test_jwks_are_not_fetched_from_a_restricted_address_on_cloud(cloud):
    with fake_network({"idp.example": PRIVATE}, {"idp.example": jwks_response()}) as network:
        with pytest.raises(jwt.PyJWKClientError):
            SafePyJWKClient("http://idp.example/keys").get_signing_keys()

    assert network.dialled == []
    assert network.requests == []


def test_jwks_fetch_does_not_follow_redirects_on_cloud(cloud):
    dns = {"idp.example": PUBLIC, "moved.example": OTHER_PUBLIC}
    routes = {
        "idp.example": (302, {"Location": "http://moved.example/keys"}, b""),
        "moved.example": jwks_response(),
    }
    with fake_network(dns, routes) as network:
        with pytest.raises(jwt.PyJWKClientError):
            SafePyJWKClient("http://idp.example/keys").get_signing_keys()

    assert network.hosts() == ["idp.example"]


def test_jwks_fetch_is_unchanged_when_self_hosted(settings):
    settings.APP_HOST = "self"

    with fake_network({"idp.example": "127.0.0.1"}, {"idp.example": jwks_response()}) as network:
        client = SafePyJWKClient(f"http://idp.example:{network.port}/keys")
        keys = client.get_signing_keys()

    assert [key.key_id for key in keys] == ["key-1"]


# ──────────────────────────────────────────────────────────────────────
# What the user is told
# ──────────────────────────────────────────────────────────────────────

INTERNAL_DETAIL = "details of an internal service at 10.0.0.9"


def error_response(status=500):
    response = requests.Response()
    response.status_code = status
    response.url = "http://ghe.example/api/v3/user"
    response._content = INTERNAL_DETAIL.encode()
    return response


@pytest.mark.parametrize(
    "status, expected",
    [
        (400, "HTTP 400"),
        (401, "HTTP 401: the credentials were rejected. Check the token."),
        (403, "HTTP 403: access was denied. Check the token and its permissions."),
        (404, "HTTP 404: not found. Check the address, and that the resource exists."),
        (500, "HTTP 500"),
        (502, "HTTP 502"),
    ],
)
def test_cloud_describes_an_error_response_by_its_status(cloud, status, expected):
    assert describe_response(error_response(status)) == expected


def test_self_hosted_describes_an_error_response_by_its_body(settings):
    settings.APP_HOST = "self"

    assert describe_response(error_response()) == INTERNAL_DETAIL


def raised_by(call):
    with pytest.raises(Exception) as error:
        call()
    return error.value


def test_cloud_describes_request_failures_in_general_terms(cloud):
    with fake_network({"ghe.example": PUBLIC}, tls=["vault.example"]) as network:
        blocked = raised_by(lambda: safe_requests.get("http://10.0.0.5:9200/"))
        unresolved = raised_by(lambda: safe_requests.get("http://nonexistent.example/"))
        untrusted = raised_by(lambda: safe_requests.get("https://ghe.example/"))

        safe_requests._dial.side_effect = ConnectionRefusedError(111, "Connection refused")
        refused = raised_by(lambda: safe_requests.get("http://ghe.example:9200/"))
        safe_requests._dial.side_effect = socket.timeout("timed out")
        timed_out = raised_by(lambda: safe_requests.get("http://ghe.example:9200/", timeout=1))

    http_error = requests.HTTPError("500 Server Error", response=error_response())

    assert describe_error(blocked) == HOST_NOT_ALLOWED
    assert describe_error(unresolved) == "Couldn't connect to the host. Check the address."
    assert describe_error(refused) == "Couldn't connect to the host. Check the address."
    assert describe_error(timed_out) == "The host didn't respond in time."
    assert describe_error(untrusted) == (
        "A secure connection couldn't be made: the host's TLS certificate couldn't "
        "be verified."
    )
    assert describe_error(http_error) == "HTTP 500"

    for error in (blocked, unresolved, refused, timed_out, untrusted, http_error):
        description = describe_error(error)
        for detail in ("10.0.0.5", PUBLIC, "9200", "refused", "Errno", INTERNAL_DETAIL):
            assert detail not in description


def test_cloud_describes_vault_errors_by_their_status(cloud):
    forbidden = hvac.exceptions.Forbidden(INTERNAL_DETAIL, errors=[INTERNAL_DETAIL])
    unexpected = hvac.exceptions.UnexpectedError(INTERNAL_DETAIL)

    assert describe_error(forbidden) == (
        "HTTP 403: access was denied. Check the token and its permissions."
    )
    assert describe_error(unexpected) == "Vault returned an error."


def test_cloud_leaves_other_errors_as_they_are(cloud):
    assert describe_error(ValueError("Invalid path: a//b")) == "Invalid path: a//b"
    assert describe_error(ValidationError(HOST_NOT_ALLOWED)) == HOST_NOT_ALLOWED


def test_self_hosted_describes_errors_in_full(settings):
    settings.APP_HOST = "self"
    error = requests.ConnectionError("Connection refused by 10.0.0.5:9200")

    assert describe_error(error) == "Connection refused by 10.0.0.5:9200"
    assert INTERNAL_DETAIL in describe_error(
        hvac.exceptions.Forbidden(INTERNAL_DETAIL, errors=[INTERNAL_DETAIL])
    )
