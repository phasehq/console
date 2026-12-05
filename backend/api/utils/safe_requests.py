"""`requests` for hosts a customer supplies, e.g. a self-hosted GitHub, Vault or Nomad.

On Phase Cloud such a host may only be a public address. Checking the address
before the request isn't enough, because the HTTP client would look the name up
again and could be given a different address. So here each new connection
resolves the name once, checks every address it resolved to, and connects to
one of those addresses. The hostname is still used for the Host header, SNI and
certificate verification. Redirects open new connections, so every hop gets the
same treatment.

Self-hosted deployments may legitimately point at internal hosts: there this is
plain `requests`.
"""

import logging
import os
import socket
import sys
import time

import jwt
import requests
from django.conf import settings
from django.core.exceptions import ValidationError
from hvac import exceptions as hvac_exceptions
from jwt.exceptions import PyJWKClientConnectionError, PyJWKClientError
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import (
    ConnectTimeoutError,
    NameResolutionError,
    NewConnectionError,
)
from urllib3.util import parse_url
from urllib3.util.connection import _set_socket_options
from urllib3.util.timeout import _DEFAULT_TIMEOUT

from api.utils.network import (
    HOST_NOT_ALLOWED,
    HostNotAllowed,
    connection_host,
    resolve_public_addresses,
)

logger = logging.getLogger(__name__)


class UnsafeURLError(requests.RequestException):
    """A request, or a redirect it followed, targeted a restricted address."""


class _RestrictedAddress(Exception):
    """Raised while connecting. Deliberately not an OSError, so that urllib3
    neither retries it nor wraps it; SafeSession turns it into UnsafeURLError."""


def _is_cloud():
    return settings.APP_HOST == "cloud"


# ──────────────────────────────────────────────────────────────────────
# Connections that go to the address that was checked
# ──────────────────────────────────────────────────────────────────────


def _dial(family, socktype, proto, sockaddr, timeout, source_address, socket_options):
    """Open a socket to one resolved address, as urllib3's create_connection does."""
    sock = socket.socket(family, socktype, proto)
    try:
        _set_socket_options(sock, socket_options)
        if timeout is not _DEFAULT_TIMEOUT:
            sock.settimeout(timeout)
        if source_address:
            sock.bind(source_address)
        sock.connect(sockaddr)
    except BaseException:
        sock.close()
        raise
    return sock


def _connect_to_checked_address(connection):
    """`HTTPConnection._new_conn`, except that the name is resolved here, once,
    and the socket goes to an address that passed the check."""
    try:
        addresses = resolve_public_addresses(connection._dns_host, connection.port)
    except HostNotAllowed:
        raise _RestrictedAddress() from None
    except socket.gaierror as e:
        raise NameResolutionError(connection.host, connection, e) from e

    error = None
    for family, socktype, proto, _, sockaddr in addresses:
        try:
            sock = _dial(
                family,
                socktype,
                proto,
                sockaddr,
                connection.timeout,
                connection.source_address,
                connection.socket_options,
            )
        except socket.timeout as e:
            error = ConnectTimeoutError(
                connection,
                f"Connection to {connection.host} timed out. "
                f"(connect timeout={connection.timeout})",
            )
            error.__cause__ = e
        except OSError as e:
            error = NewConnectionError(
                connection, f"Failed to establish a new connection: {e}"
            )
            error.__cause__ = e
        else:
            sys.audit("http.client.connect", connection, connection.host, connection.port)
            return sock
    raise error


class _PinnedHTTPConnection(HTTPConnection):
    def _new_conn(self):
        return _connect_to_checked_address(self)


class _PinnedHTTPSConnection(HTTPSConnection):
    def _new_conn(self):
        return _connect_to_checked_address(self)


class _PinnedHTTPConnectionPool(HTTPConnectionPool):
    ConnectionCls = _PinnedHTTPConnection


class _PinnedHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = _PinnedHTTPSConnection


class PinnedHTTPAdapter(HTTPAdapter):
    """Sends requests over connections made by `_connect_to_checked_address`."""

    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {
            "http": _PinnedHTTPConnectionPool,
            "https": _PinnedHTTPSConnectionPool,
        }

    def proxy_manager_for(self, proxy, **proxy_kwargs):
        # A proxy would look the name up itself, somewhere the check can't see
        raise UnsafeURLError("Proxies can't be used for this request.")


def _check_url(url):
    """What can be refused before connecting. The address is checked when the
    connection is made."""
    try:
        scheme = (parse_url(url).scheme or "").lower()
        host = connection_host(url)
    except ValueError:
        scheme = host = None
    if scheme not in ("http", "https") or host is None:
        raise UnsafeURLError("Request blocked: Invalid URL")


class SafeSession(requests.Session):
    """A `requests.Session` that, on Phase Cloud, only connects to public
    addresses: see the module docstring. That holds for every redirect too.

    It also ignores the proxy settings in the environment there, and refuses
    proxies, since a proxy would resolve the name out of sight.
    """

    def __init__(self):
        super().__init__()
        self.pinned = _is_cloud()
        if self.pinned:
            self.trust_env = False
            self.mount("http://", PinnedHTTPAdapter())
            self.mount("https://", PinnedHTTPAdapter())

    def merge_environment_settings(self, url, proxies, stream, verify, cert):
        if self.pinned and (verify is True or verify is None):
            # trust_env is off because of the proxy settings. A CA bundle set
            # for the deployment still applies, as requests would apply it.
            verify = (
                os.environ.get("REQUESTS_CA_BUNDLE")
                or os.environ.get("CURL_CA_BUNDLE")
                or verify
            )
        return super().merge_environment_settings(url, proxies, stream, verify, cert)

    def send(self, request, **kwargs):
        if not self.pinned:
            return super().send(request, **kwargs)

        _check_url(request.url)
        try:
            return super().send(request, **kwargs)
        except _RestrictedAddress:
            logger.warning(
                "Blocked a request to a restricted address: %s",
                parse_url(request.url).host,
            )
            raise UnsafeURLError(HOST_NOT_ALLOWED, request=request) from None


def _send(function, /, *args, **kwargs):
    """`requests.<function>(...)`, through a SafeSession on Phase Cloud."""
    if not _is_cloud():
        return getattr(requests, function)(*args, **kwargs)
    with SafeSession() as session:
        return getattr(session, function)(*args, **kwargs)


def request(*args, **kwargs):
    return _send("request", *args, **kwargs)


def get(*args, **kwargs):
    return _send("get", *args, **kwargs)


def post(*args, **kwargs):
    return _send("post", *args, **kwargs)


def put(*args, **kwargs):
    return _send("put", *args, **kwargs)


def delete(*args, **kwargs):
    return _send("delete", *args, **kwargs)


class SafePyJWKClient(jwt.PyJWKClient):
    """`jwt.PyJWKClient` for a key set URL a customer supplies: on Phase Cloud
    the keys are fetched with `SafeSession`."""

    def fetch_data(self):
        if not _is_cloud():
            return super().fetch_data()

        try:
            response = get(
                self.uri,
                headers=self.headers,
                timeout=self.timeout,
                allow_redirects=False,
            )
            response.raise_for_status()
            jwk_set = response.json()
        except (requests.RequestException, ValueError) as e:
            raise PyJWKClientConnectionError(
                f'Fail to fetch data from the url, err: "{e}"'
            ) from e
        if not isinstance(jwk_set, dict):
            raise PyJWKClientError("The JWKS endpoint did not return a JSON object")

        if self.jwk_set_cache is not None:
            self.jwk_set_cache.put(jwk_set)
        self._last_successful_fetch = time.monotonic()
        return jwk_set


# ──────────────────────────────────────────────────────────────────────
# What to tell a user when a request to their host fails
# ──────────────────────────────────────────────────────────────────────

STATUS_HINTS = {
    401: "the credentials were rejected. Check the token.",
    403: "access was denied. Check the token and its permissions.",
    404: "not found. Check the address, and that the resource exists.",
}

VAULT_ERROR_STATUS = {
    hvac_exceptions.InvalidRequest: 400,
    hvac_exceptions.Unauthorized: 401,
    hvac_exceptions.Forbidden: 403,
    hvac_exceptions.InvalidPath: 404,
    hvac_exceptions.RateLimitExceeded: 429,
    hvac_exceptions.InternalServerError: 500,
    hvac_exceptions.VaultNotInitialized: 501,
    hvac_exceptions.BadGateway: 502,
    hvac_exceptions.VaultDown: 503,
}


def _describe_status(status):
    hint = STATUS_HINTS.get(status)
    return f"HTTP {status}: {hint}" if hint else f"HTTP {status}"


def describe_response(response):
    """What an error message may say about an error response from a host a
    customer supplied. On Phase Cloud that is its status, never its body: the
    body is whatever the host chose to answer, and the message is shown to the
    user. Self-hosted deployments get the body, as before."""
    if not _is_cloud():
        return response.text
    logger.info(
        "Error response from %s: HTTP %s %s",
        parse_url(response.url or "").host,
        response.status_code,
        response.text[:512],
    )
    return _describe_status(response.status_code)


def describe_error(error):
    """The text of an exception, for a message shown to the user. On Phase Cloud
    a failed request to a host a customer supplied is described in general
    terms, and the details are logged: the text of the exception names the
    address and port and says how the connection failed."""
    if isinstance(error, ValidationError):
        return " ".join(error.messages)
    if not _is_cloud() or isinstance(error, UnsafeURLError):
        return str(error)

    if isinstance(error, requests.RequestException):
        logger.info("Request to a customer-supplied host failed: %r", error)
        response = getattr(error, "response", None)
        if isinstance(error, requests.HTTPError) and response is not None:
            return _describe_status(response.status_code)
        if isinstance(error, requests.exceptions.SSLError):
            return (
                "A secure connection couldn't be made: the host's TLS certificate "
                "couldn't be verified."
            )
        if isinstance(error, requests.Timeout):
            return "The host didn't respond in time."
        if isinstance(error, requests.ConnectionError):
            return "Couldn't connect to the host. Check the address."
        if isinstance(error, requests.TooManyRedirects):
            return "The host redirected the request too many times."
        return "The request to the host failed."

    if isinstance(error, hvac_exceptions.VaultError):
        logger.info("Vault returned an error: %r", error)
        status = VAULT_ERROR_STATUS.get(type(error))
        return _describe_status(status) if status else "Vault returned an error."

    return str(error)
