"""Public suffixes: names such as ``co.uk`` or ``vercel.app`` that anyone can
register a name under.

The data is the Public Suffix List (publicsuffix.org), kept beside this module
so that reading it needs no network and no extra package.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path


PUBLIC_SUFFIX_LIST = Path(__file__).with_name("public_suffix_list.txt")

# Tunnel and wildcard DNS domains the list leaves out, where anyone can get a name.
SHARED_HOST_DOMAINS = frozenset(
    {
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
)


@lru_cache(maxsize=1)
def public_suffix_rules() -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """The list's rules, read once: the plain names, the parents of its
    ``*.`` rules, and the names its ``!`` rules take back out."""

    plain: set[str] = set()
    wildcards: set[str] = set()
    exceptions: set[str] = set()
    for line in PUBLIC_SUFFIX_LIST.read_text(encoding="ascii").splitlines():
        rule = line.strip()
        if not rule or rule.startswith("//"):
            continue
        if rule.startswith("!"):
            exceptions.add(rule[1:])
        elif rule.startswith("*."):
            wildcards.add(rule[2:])
        else:
            plain.add(rule)
    return frozenset(plain), frozenset(wildcards), frozenset(exceptions)


def is_public_suffix(name: str) -> bool:
    """Whether ``name`` is itself a public suffix.

    ``name`` is a lower-case ASCII host name without a leading or trailing dot.
    """

    plain, wildcards, exceptions = public_suffix_rules()
    if name in exceptions:
        return False
    if name in plain or name in SHARED_HOST_DOMAINS:
        return True
    _, dot, parent = name.partition(".")
    if not dot:
        # Under no rule at all, the last label alone is the public suffix.
        return True
    # ``*.ck`` makes every name one label below ``ck`` a public suffix.
    return parent in wildcards


@lru_cache(maxsize=1)
def _names_above_rules() -> frozenset[str]:
    """Every name that some rule of the list, or a shared host domain, lies
    below, at any depth."""

    plain, wildcards, exceptions = public_suffix_rules()
    # ``*.ck`` puts its public suffixes one label below ``ck`` itself.
    names: set[str] = set(wildcards)
    for rule in plain | wildcards | exceptions | SHARED_HOST_DOMAINS:
        labels = rule.split(".")
        names.update(".".join(labels[index:]) for index in range(1, len(labels)))
    return frozenset(names)


def holds_public_suffixes(name: str) -> bool:
    """Whether a rule of the list lies anywhere below ``name``: as
    ``execute-api.us-east-1.amazonaws.com`` lies below ``amazonaws.com``, or
    each region below ``elb.amazonaws.com`` under the rule
    ``*.elb.amazonaws.com``."""

    return name in _names_above_rules()
