"""Which network addresses a host supplied by a customer may resolve to.

`resolve_public_addresses` is the one place a hostname is turned into addresses
and checked. `api.utils.safe_requests` connects to exactly the addresses it
returns, so the address that was checked is the address that is used.
"""

import ipaddress
import socket
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from urllib3.util import parse_url

HOST_NOT_ALLOWED = "This host isn't allowed."

# Everything that is not a public unicast address. `is_global` already covers
# most of these, but what it covers has changed between Python versions.
RESTRICTED_NETWORKS = [
    ipaddress.ip_network(network)
    for network in (
        "0.0.0.0/8",  # "This" network
        "10.0.0.0/8",  # Private
        "100.64.0.0/10",  # Carrier-grade NAT
        "127.0.0.0/8",  # Loopback
        "169.254.0.0/16",  # Link-local
        "172.16.0.0/12",  # Private
        "192.0.0.0/24",  # IETF protocol assignments
        "192.0.2.0/24",  # Documentation
        "192.88.99.0/24",  # 6to4 relay anycast (deprecated)
        "192.168.0.0/16",  # Private
        "198.18.0.0/15",  # Benchmarking
        "198.51.100.0/24",  # Documentation
        "203.0.113.0/24",  # Documentation
        "224.0.0.0/4",  # Multicast
        "240.0.0.0/4",  # Reserved, and the broadcast address
        "::/128",  # Unspecified
        "::1/128",  # Loopback
        "::/96",  # IPv4-compatible (deprecated)
        "::ffff:0:0:0/96",  # IPv4-translated
        "64:ff9b:1::/48",  # NAT64, local use
        "100::/64",  # Discard only
        "2001::/32",  # Teredo
        "2001:2::/48",  # Benchmarking
        "2001:10::/28",  # ORCHID (deprecated)
        "2001:20::/28",  # ORCHIDv2
        "2001:db8::/32",  # Documentation
        "2002::/16",  # 6to4
        "3fff::/20",  # Documentation
        "5f00::/16",  # Segment routing
        "fc00::/7",  # Unique local
        "fe80::/10",  # Link-local
        "fec0::/10",  # Site-local (deprecated)
        "ff00::/8",  # Multicast
    )
]

# An address in one of these is translated to the IPv4 address in its last 32
# bits, so that IPv4 address decides.
NAT64_WELL_KNOWN_PREFIX = ipaddress.ip_network("64:ff9b::/96")


class HostNotAllowed(Exception):
    """The host is, or resolves to, an address that isn't public."""

    def __init__(self):
        super().__init__(HOST_NOT_ALLOWED)


def is_restricted_ip(value):
    """Whether an address is anything other than a public unicast address.
    Anything that isn't an address at all counts as restricted."""
    try:
        ip = ipaddress.ip_address(str(value).split("%", 1)[0])
    except ValueError:
        return True

    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in NAT64_WELL_KNOWN_PREFIX:
            ip = ipaddress.ip_address(int(ip) & 0xFFFFFFFF)

    if any(ip.version == network.version and ip in network for network in RESTRICTED_NETWORKS):
        return True
    return (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def resolve_public_addresses(host, port=None):
    """Resolve a host once, for a TCP connection, and return what to connect to,
    as `socket.getaddrinfo` does: its IPv4 and its IPv6 addresses.

    Raises HostNotAllowed if any address it resolves to is restricted: a name
    that points at both a public and a private address is refused. Raises
    socket.gaierror if it doesn't resolve. An IP address written in any form the
    resolver accepts (127.1, 0x7f000001, [::1]) is checked like any other.
    """
    host = (host or "").strip("[]")
    if not host:
        raise HostNotAllowed()

    try:
        # A legacy IPv4 form (127.1, 0x7f.1, 017700000001), on any resolver
        literal = ipaddress.ip_address(socket.inet_aton(host))
    except (OSError, UnicodeError, ValueError):
        literal = None
    if literal is not None and is_restricted_ip(literal):
        raise HostNotAllowed()

    try:
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except UnicodeError:
        raise HostNotAllowed() from None
    if not addresses:
        raise socket.gaierror(socket.EAI_NONAME, "Name does not resolve")

    for family, _, _, _, sockaddr in addresses:
        if family not in (socket.AF_INET, socket.AF_INET6):
            raise HostNotAllowed()
        # A scoped address (fe80::1%eth0) only means something on this machine
        if family == socket.AF_INET6 and sockaddr[3]:
            raise HostNotAllowed()
        if is_restricted_ip(sockaddr[0]):
            raise HostNotAllowed()

    return addresses


def connection_host(url):
    """The host an HTTP client connects to for a URL, or None if that isn't
    clear. requests parses URLs with urllib3, which can disagree with
    urllib.parse, e.g. on backslashes, so both must agree."""
    if "\\" in url:
        return None
    try:
        host = (parse_url(url).host or "").strip("[]").lower()
        hostname = urlsplit(url).hostname or ""
        # urllib3 encodes international domain names, urllib.parse doesn't
        hostname = hostname.encode("idna").decode("ascii").lower()
    except (ValueError, UnicodeError):
        return None

    if not host or host.rstrip(".") != hostname.rstrip("."):
        return None
    return host


def validate_url_is_safe(url):
    """
    Check that a URL, or a bare hostname, doesn't point at a restricted address.

    This checks the address the host has right now, which is the right check
    when a URL is saved. It can't vouch for a later request, so requests must
    also be made with api.utils.safe_requests, which checks the address it
    connects to.
    """
    if not url:
        return

    # Add scheme if missing to allow the URL parsers to work correctly
    target = url if "://" in url else f"https://{url}"

    host = connection_host(target)
    if host is None:
        raise ValidationError("Invalid URL or hostname")

    try:
        resolve_public_addresses(host)
    except HostNotAllowed:
        raise ValidationError(HOST_NOT_ALLOWED) from None
    except OSError:
        raise ValidationError(f"Could not resolve hostname: {host}") from None
