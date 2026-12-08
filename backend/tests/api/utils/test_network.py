"""Which addresses a customer-supplied host may resolve to."""

import socket

import pytest
from django.core.exceptions import ValidationError

from api.utils.network import (
    HOST_NOT_ALLOWED,
    HostNotAllowed,
    is_restricted_ip,
    resolve_public_addresses,
    validate_url_is_safe,
)
from tests.fake_network import fake_network

PUBLIC = "93.184.216.34"
PUBLIC_V6 = "2606:2800:220:1:248:1893:25c8:1946"


# ──────────────────────────────────────────────────────────────────────
# is_restricted_ip
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "address",
    [
        "0.0.0.0",
        "0.1.2.3",
        "10.0.0.1",
        "100.64.0.1",  # carrier-grade NAT
        "100.127.255.254",
        "127.0.0.1",
        "127.255.255.254",
        "169.254.0.1",  # link-local
        "169.254.169.253",
        "169.254.169.254",
        "169.254.170.2",
        "172.16.0.1",
        "172.16.5.4",
        "172.31.255.254",
        "192.0.0.1",  # IETF protocol assignments
        "192.0.0.192",
        "192.0.2.1",  # documentation
        "192.88.99.1",
        "192.168.1.1",
        "198.18.0.1",  # benchmarking
        "198.19.255.254",
        "198.51.100.1",  # documentation
        "203.0.113.1",  # documentation
        "224.0.0.1",  # multicast
        "239.255.255.255",
        "240.0.0.1",  # reserved
        "255.255.255.255",
    ],
)
def test_ipv4_addresses_that_are_not_public_are_restricted(address):
    assert is_restricted_ip(address) is True


@pytest.mark.parametrize(
    "address",
    [
        "::",  # unspecified
        "::1",  # loopback
        "fc00::1",  # unique local
        "fd00:ec2::254",
        "fdff:ffff:ffff:ffff:ffff:ffff:ffff:ffff",
        "fe80::1",  # link-local
        "fe80::1%eth0",
        "fec0::1",  # site-local
        "ff02::1",  # multicast
        "100::1",  # discard
        "2001:db8::1",  # documentation
        "2001:2::1",  # benchmarking
    ],
)
def test_ipv6_addresses_that_are_not_public_are_restricted(address):
    assert is_restricted_ip(address) is True


@pytest.mark.parametrize(
    "address",
    [
        # IPv4-mapped
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
        "::ffff:169.254.170.2",
        "::ffff:a9fe:aa02",  # 169.254.170.2, written in hex
        # IPv4-compatible
        "::127.0.0.1",
        "::10.0.0.1",
        "::93.184.216.34",
        # IPv4-translated
        "::ffff:0:10.0.0.1",
        "::ffff:0:93.184.216.34",
        # NAT64
        "64:ff9b::127.0.0.1",
        "64:ff9b::a00:1",  # 10.0.0.1
        "64:ff9b::a9fe:aa02",  # 169.254.170.2
        "64:ff9b:1::a00:1",
        "64:ff9b:1::5db8:d822",  # local-use NAT64 is never public
        # 6to4
        "2002:7f00:1::",  # 127.0.0.1
        "2002:a00:1::1",  # 10.0.0.1
        "2002:a9fe:aa02::",  # 169.254.170.2
        "2002:5db8:d822::",
        # Teredo
        "2001:0:7f00:1::",
        "2001:0:5db8:d822:0:0:f5ff:fffe",  # client 10.0.0.1
    ],
)
def test_ipv6_addresses_that_embed_an_ipv4_address_are_restricted(address):
    assert is_restricted_ip(address) is True


@pytest.mark.parametrize(
    "address",
    [
        "1.1.1.1",
        "8.8.8.8",
        PUBLIC,
        "172.15.255.254",  # just outside 172.16.0.0/12
        "172.32.0.1",
        "100.63.255.254",  # just outside 100.64.0.0/10
        "169.253.255.254",
        "223.255.255.254",
        PUBLIC_V6,
        "2a00:1450:4001:81b::200e",
        # The IPv4 address these carry is public
        "::ffff:93.184.216.34",
        "64:ff9b::5db8:d822",
    ],
)
def test_public_addresses_are_not_restricted(address):
    assert is_restricted_ip(address) is False


@pytest.mark.parametrize("value", ["", "not-an-address", "1.2.3", "1.2.3.4.5", None])
def test_anything_that_is_not_an_address_is_restricted(value):
    assert is_restricted_ip(value) is True


# ──────────────────────────────────────────────────────────────────────
# resolve_public_addresses
# ──────────────────────────────────────────────────────────────────────


def test_resolves_a_public_host_once_and_returns_its_addresses():
    with fake_network({"vault.example": [PUBLIC, PUBLIC_V6]}) as network:
        addresses = resolve_public_addresses("vault.example", 8200)

    assert [info[4][:2] for info in addresses] == [(PUBLIC, 8200), (PUBLIC_V6, 8200)]
    assert [info[0] for info in addresses] == [socket.AF_INET, socket.AF_INET6]
    assert network.lookups == ["vault.example"]


@pytest.mark.parametrize(
    "answer",
    [
        ["10.0.0.5"],
        [PUBLIC, "10.0.0.5"],  # one private address among public ones
        ["10.0.0.5", PUBLIC],
        [PUBLIC, "fd00:ec2::254"],  # public over IPv4, private over IPv6
        [PUBLIC_V6, "127.0.0.1"],
        ["::ffff:169.254.170.2"],
    ],
)
def test_a_host_with_any_restricted_address_is_refused(answer):
    with fake_network({"sneaky.example": answer}):
        with pytest.raises(HostNotAllowed):
            resolve_public_addresses("sneaky.example", 443)


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "2130706433",  # 127.0.0.1 as one number
        "0x7f000001",
        "0x7f.1",
        "017700000001",  # octal
        "0177.0.0.1",
        "127.1",
        "127.0.1",
        "0",
        "0.0.0.0",
        "10.1",
        "169.254.170.2",
        "0xa9.0xfe.0xaa.0x2",  # 169.254.170.2
        "2852039170",  # 169.254.170.2 as one number
        "::1",
        "[::1]",
        "[::ffff:127.0.0.1]",
        "[64:ff9b::7f00:1]",
        "[2002:7f00:1::]",
        "fe80::1%lo",
        "",
    ],
)
def test_ip_addresses_written_in_any_form_are_checked(host):
    with fake_network():
        # Whatever the resolver makes of these, they aren't public hosts
        with pytest.raises((HostNotAllowed, OSError)):
            resolve_public_addresses(host, 80)


def test_an_address_in_a_legacy_form_is_refused_without_a_lookup():
    with fake_network() as network:
        with pytest.raises(HostNotAllowed):
            resolve_public_addresses("0x7f.1", 80)

    assert network.lookups == []


def test_a_name_that_does_not_resolve_raises_the_resolver_error():
    with fake_network():
        with pytest.raises(socket.gaierror):
            resolve_public_addresses("nonexistent.example", 443)


# ──────────────────────────────────────────────────────────────────────
# validate_url_is_safe
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "url",
    [
        "https://vault.example",
        "https://vault.example:8200/v1/",
        "vault.example",
        "vault.example:8200",
        "https://user:password@vault.example/",
        "HTTPS://Vault.Example/",
        "https://vault.example./",
    ],
)
def test_validate_accepts_a_public_host(url):
    with fake_network({"vault.example": [PUBLIC, PUBLIC_V6]}):
        validate_url_is_safe(url)


def test_validate_does_nothing_without_a_url():
    validate_url_is_safe("")
    validate_url_is_safe(None)


@pytest.mark.parametrize(
    "url",
    [
        "https://internal.example",
        "http://internal.example:8000/admin",
        "internal.example",
        "http://192.168.1.1",
        "http://127.0.0.1:8000",
        "http://169.254.169.254/latest/meta-data/",
        "http://169.254.170.2/v2/metadata",
        "http://[::1]/",
        "http://[fe80::1]/",
        "http://[fd00:ec2::254]/",
        "http://[::ffff:10.0.0.1]/",
        "http://2130706433/",
        "http://0x7f.1/",
        "http://017700000001/",
        "http://127.1/",
        "http://localhost/",
        "http://localhost./",
        "http://public@127.0.0.1/",
        "http://public:password@10.0.0.1/",
    ],
)
def test_validate_refuses_a_host_that_is_not_public(url):
    dns = {"internal.example": "10.0.0.5", "localhost": "127.0.0.1"}
    with fake_network(dns):
        with pytest.raises(ValidationError) as error:
            validate_url_is_safe(url)

    assert error.value.messages == [HOST_NOT_ALLOWED]


def test_validate_refuses_a_host_with_one_private_address_among_public_ones():
    with fake_network({"sneaky.example": [PUBLIC, "192.168.1.1"]}):
        with pytest.raises(ValidationError):
            validate_url_is_safe("https://sneaky.example")


def test_validate_checks_ipv6_addresses_of_a_name_too():
    with fake_network({"dual.example": [PUBLIC, "fd00::1"]}):
        with pytest.raises(ValidationError):
            validate_url_is_safe("https://dual.example")


def test_validate_does_not_name_the_address_it_refused():
    with fake_network({"internal.example": "10.0.0.5"}):
        with pytest.raises(ValidationError) as error:
            validate_url_is_safe("https://internal.example")

    assert "10.0.0.5" not in str(error.value)


def test_validate_reports_a_name_that_does_not_resolve():
    with fake_network():
        with pytest.raises(ValidationError, match="Could not resolve hostname"):
            validate_url_is_safe("https://nonexistent.example")


@pytest.mark.parametrize(
    "url",
    [
        # urllib.parse and urllib3 read different hosts in these
        "http://vault.example\\@127.0.0.1/",
        "http://127.0.0.1\\@vault.example/",
        "http://vault.example\\.internal.example/",
        "http://[fe80::1%25eth0]/",
        "http:///no-host",
        "http://",
    ],
)
def test_validate_refuses_a_url_whose_host_is_not_clear(url):
    dns = {"vault.example": PUBLIC, "internal.example": "10.0.0.5"}
    with fake_network(dns):
        with pytest.raises(ValidationError):
            validate_url_is_safe(url)
