"""A suffix host rule must name a domain its author controls, never a public
suffix such as ``.vercel.app``, under which anyone can register a name."""

import json
import shutil

import pytest

from api.utils.agent_config import (
    DEFAULT_SERVICE_ROOT,
    REGISTRY,
    ConfigRegistry,
    ConfigRegistryError,
    validate_host_rules,
)
from api.utils.agent_config.http_definition import DefinitionError, validate_definition
from api.utils.agent_config.public_suffix import (
    PUBLIC_SUFFIX_LIST,
    SHARED_HOST_DOMAINS,
    is_public_suffix,
    public_suffix_rules,
)


def _suffix(value):
    return [{"match": "suffix", "value": value}]


def _definition(hosts):
    return {
        "specVersion": 1,
        "hosts": hosts,
        "fields": [{"name": "token", "kind": "secret", "source": {"type": "sealed"}}],
        "injections": [
            {
                "type": "header",
                "name": "Authorization",
                "prefix": "Bearer ",
                "field": "token",
            }
        ],
    }


# The vendored list


def test_the_vendored_list_says_where_it_came_from():
    header = PUBLIC_SUFFIX_LIST.read_text(encoding="ascii").split("\n\n", 1)[0]

    assert header.splitlines()[0] == (
        "// The Public Suffix List, from https://publicsuffix.org/"
    )
    assert "golang.org/x/net v0.62.0" in header
    assert "d6c92f1bbb7433e5db7b8405c25d4035fb8ff376 (2026-02-06T07:36:33Z)" in header
    assert "Mozilla Public" in header and "https://mozilla.org/MPL/2.0/" in header


def test_the_vendored_list_holds_every_kind_of_rule_in_both_sections():
    plain, wildcards, exceptions = public_suffix_rules()

    assert len(plain) + len(wildcards) + len(exceptions) == 10133
    # ICANN and private entries, a wildcard and its exception.
    assert {"com", "co.uk", "vercel.app", "github.io", "workers.dev"} <= plain
    assert {"pages.dev", "herokuapp.com", "s3.amazonaws.com"} <= plain
    assert "ck" in wildcards and "www.ck" in exceptions
    for rule in plain | wildcards | exceptions:
        assert rule == rule.lower().strip(".") and rule.isascii(), rule
        assert "*" not in rule and "!" not in rule, rule


def test_the_list_is_read_once():
    assert public_suffix_rules() is public_suffix_rules()


# Which names are public suffixes


@pytest.mark.parametrize(
    "name",
    [
        "com",
        "co.uk",
        "vercel.app",
        "github.io",
        "workers.dev",
        "pages.dev",
        "herokuapp.com",
        "s3.amazonaws.com",
        # ``*.ck`` covers every name one label below ``ck``.
        "anything.ck",
        "us-east-2.compute.amazonaws.com",
        # A name under no rule at all: its last label is the public suffix.
        "internal",
    ],
)
def test_a_listed_or_wildcard_covered_name_is_a_public_suffix(name):
    assert is_public_suffix(name)


@pytest.mark.parametrize(
    "name",
    [
        "example.com",
        "amazonaws.com",
        "github.com",
        "internal.corp.co.uk",
        "corp.co.uk",
        "my-app.vercel.app",
        # ``!www.ck`` takes this one name back out of ``*.ck``.
        "www.ck",
        # Two labels below a wildcard is a registered name.
        "shop.anything.ck",
        "corp.internal",
        "svc.cluster.local",
    ],
)
def test_a_registered_name_or_an_exception_is_not_a_public_suffix(name):
    assert not is_public_suffix(name)


# Host rules


@pytest.mark.parametrize(
    "value",
    [
        ".co.uk",
        ".vercel.app",
        ".github.io",
        ".workers.dev",
        ".s3.amazonaws.com",
        ".execute-api.us-east-1.amazonaws.com",
        # Covered by ``*.ck``.
        ".anything.ck",
    ],
)
def test_a_suffix_rule_on_a_public_suffix_is_refused(value):
    with pytest.raises(ConfigRegistryError) as refusal:
        validate_host_rules(_suffix(value), protocol="http")

    assert str(refusal.value) == (
        "hosts[0].value: suffix host rules must name a domain you control: "
        f"'{value}' is a public suffix that anyone can register names under"
    )


@pytest.mark.parametrize(
    "value",
    [
        # ``*.elb.amazonaws.com``: each region below is a public suffix, and
        # anyone's load balancer is a name below that.
        ".elb.amazonaws.com",
        ".compute.amazonaws.com",
        # ``*.kawasaki.jp`` with ``!city.kawasaki.jp`` taken back out.
        ".kawasaki.jp",
        # Public suffixes two or more labels down: anyone's API Gateway,
        # Lambda URL or storage account is a name below them.
        ".amazonaws.com",
        ".on.aws",
        ".windows.net",
        ".core.windows.net",
        ".render.com",
    ],
)
def test_a_suffix_rule_above_public_suffixes_is_refused(value):
    with pytest.raises(ConfigRegistryError) as refusal:
        validate_host_rules(_suffix(value), protocol="http")

    assert str(refusal.value) == (
        "hosts[0].value: suffix host rules must name a domain you control: "
        f"some names below '{value}' are public suffixes that anyone can "
        "register names under"
    )


@pytest.mark.parametrize(
    "value",
    [
        ".example.com",
        ".github.com",
        ".sentry.io",
        ".my-balancer-1234.us-east-1.elb.amazonaws.com",
        ".city.kawasaki.jp",
        ".internal.corp.co.uk",
        ".abc123.execute-api.us-east-1.amazonaws.com",
        # ``!www.ck`` takes this name back out of ``*.ck``.
        ".www.ck",
        ".corp.internal",
    ],
)
def test_a_suffix_rule_on_a_registered_domain_is_accepted(value):
    assert validate_host_rules(_suffix(value), protocol="http") == _suffix(value)


@pytest.mark.parametrize(
    "value",
    ["vercel.app", "my-app.vercel.app", "co.uk", "s3.amazonaws.com", "anything.ck"],
)
def test_an_exact_rule_is_not_held_to_the_list(value):
    rules = [{"match": "exact", "value": value}]

    assert validate_host_rules(rules, protocol="http") == rules


def test_a_top_level_domain_keeps_its_own_refusal():
    with pytest.raises(ConfigRegistryError, match="below a top-level domain"):
        validate_host_rules(_suffix(".com"), protocol="http")


# Where host rules are written


def test_the_packaged_services_still_load():
    registry = ConfigRegistry.load(DEFAULT_SERVICE_ROOT)

    assert set(registry.services) == set(REGISTRY.services)
    suffixes = [
        rule["value"]
        for service in registry.services.values()
        for rule in service["hosts"]
        if rule["match"] == "suffix"
    ]
    assert suffixes == [".amazonaws.com"]


@pytest.mark.parametrize(
    "value", [".amazonaws.com", ".s3.amazonaws.com", ".s3.eu-west-1.amazonaws.com"]
)
def test_a_signed_service_may_be_held_to_a_public_suffix(value):
    # AWS requests are signed and never carry the credential, so holding a
    # Connection to S3 alone gives nothing away.
    config = REGISTRY.validate_service_config("aws", {"hosts": _suffix(value)})

    assert config["hosts"] == _suffix(value)


def test_a_service_that_sends_its_credential_is_held_to_the_list(tmp_path):
    root = tmp_path / "v1"
    shutil.copytree(DEFAULT_SERVICE_ROOT, root)
    path = root / "vercel.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["hosts"] = _suffix(".windows.net")
    path.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(ConfigRegistryError) as refusal:
        ConfigRegistry.load(root)

    assert str(refusal.value) == (
        f"{path}.hosts[0].value: suffix host rules must name a domain you "
        "control: some names below '.windows.net' are public suffixes that "
        "anyone can register names under"
    )


def test_a_custom_connection_cannot_take_a_domain_with_public_suffixes_below_it():
    with pytest.raises(DefinitionError) as refusal:
        validate_definition(_definition(_suffix(".amazonaws.com")))

    assert str(refusal.value) == (
        "definition.hosts[0].value: suffix host rules must name a domain you "
        "control: some names below '.amazonaws.com' are public suffixes that "
        "anyone can register names under"
    )


def test_a_custom_connection_cannot_take_every_name_under_a_public_suffix():
    with pytest.raises(DefinitionError) as refusal:
        validate_definition(_definition(_suffix(".vercel.app")))

    assert str(refusal.value) == (
        "definition.hosts[0].value: suffix host rules must name a domain you "
        "control: '.vercel.app' is a public suffix that anyone can register "
        "names under"
    )


def test_a_custom_connection_can_take_one_name_under_a_public_suffix_or_its_domain():
    hosts = [
        {"match": "exact", "value": "my-app.vercel.app"},
        {"match": "suffix", "value": ".my-app.vercel.app"},
        {"match": "suffix", "value": ".example.co.uk"},
    ]

    assert validate_definition(_definition(hosts))["hosts"] == hosts


# Tunnel and wildcard DNS domains outside the list


def test_the_shared_host_domains_are_the_ones_chosen():
    assert SHARED_HOST_DOMAINS == {
        "loca.lt",
        "lhr.life",
        "localhost.run",
        "serveo.net",
        "serveousercontent.com",
        "a.pinggy.link",
        "free.pinggy.link",
        "pinggy.link",
        "pinggy.online",
        "share.zrok.io",
        "devtunnels.ms",
        "app.github.dev",
        "gitpod.io",
        "oast.fun",
        "oast.live",
        "oast.me",
        "oast.online",
        "oast.pro",
        "oast.site",
        "interact.sh",
        "webhook.site",
        "requestbin.net",
        "m.pipedream.net",
        "nip.io",
        "sslip.io",
        "traefik.me",
        "lvh.me",
        "localtest.me",
    }


def test_the_shared_host_domains_stay_out_of_the_vendored_list():
    plain, wildcards, exceptions = public_suffix_rules()

    assert not SHARED_HOST_DOMAINS & (plain | wildcards | exceptions)


@pytest.mark.parametrize("name", sorted(SHARED_HOST_DOMAINS))
def test_a_shared_host_domain_counts_as_a_public_suffix(name):
    assert is_public_suffix(name)
    assert not is_public_suffix(f"abc.{name}")


@pytest.mark.parametrize("name", sorted(SHARED_HOST_DOMAINS))
def test_a_custom_connection_cannot_take_every_name_under_a_shared_host_domain(name):
    with pytest.raises(DefinitionError) as refusal:
        validate_definition(_definition(_suffix(f".{name}")))

    assert str(refusal.value) == (
        "definition.hosts[0].value: suffix host rules must name a domain you "
        f"control: '.{name}' is a public suffix that anyone can register "
        "names under"
    )


@pytest.mark.parametrize("value", [".github.dev", ".zrok.io", ".pipedream.net"])
def test_a_custom_connection_cannot_take_a_domain_with_a_shared_host_domain_below_it(
    value,
):
    with pytest.raises(DefinitionError) as refusal:
        validate_definition(_definition(_suffix(value)))

    assert str(refusal.value) == (
        "definition.hosts[0].value: suffix host rules must name a domain you "
        f"control: some names below '{value}' are public suffixes that anyone "
        "can register names under"
    )


@pytest.mark.parametrize("name", sorted(SHARED_HOST_DOMAINS))
def test_a_custom_connection_can_take_one_name_under_a_shared_host_domain(name):
    hosts = [
        {"match": "exact", "value": f"abc.{name}"},
        {"match": "suffix", "value": f".abc.{name}"},
    ]

    assert validate_definition(_definition(hosts))["hosts"] == hosts


@pytest.mark.parametrize(
    "value", [".example.com", ".corp.example", ".github.com", ".myloca.lt"]
)
def test_a_custom_connection_can_take_a_domain_beside_the_shared_host_domains(value):
    assert validate_definition(_definition(_suffix(value)))["hosts"] == _suffix(value)


def test_a_signed_service_may_be_held_to_a_shared_host_domain():
    rules = _suffix(".nip.io")

    assert validate_host_rules(rules, protocol="http", carries_secret=False) == rules
