"""Tests for the disposable email domain check used by Cloud sign-ups."""

import re
from pathlib import Path

import pytest

from api.utils import disposable_email
from api.utils.disposable_email import is_disposable_email

_DOMAIN = re.compile(
    r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$"
)


def _entries(filename):
    path = Path(disposable_email.__file__).parent / filename
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]


@pytest.mark.parametrize(
    "email",
    [
        "user@mailinator.com",
        "user@euploading.com",
        "user@inbox.mailinator.com",
        "user@a.b.mailinator.com",
        "USER@Mailinator.COM",
        "user@mailinator.com.",
        "user@mailinator。com",
        # Listed as xn--5nx.cc
        "user@灵.cc",
    ],
)
def test_disposable_addresses_are_detected(email):
    assert is_disposable_email(email)


@pytest.mark.parametrize(
    "email",
    [
        "user@example.com",
        "user@phase.dev",
        "user@mailinator.com.example.org",
        "mailinator.com@example.com",
        "not-an-email",
        "",
    ],
)
def test_other_addresses_are_not_flagged(email):
    assert not is_disposable_email(email)


@pytest.mark.parametrize(
    "domain",
    [
        "gmail.com",
        "googlemail.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "yahoo.com",
        "icloud.com",
        "me.com",
        "aol.com",
        "proton.me",
        "protonmail.com",
        "pm.me",
        "tutanota.com",
        "tuta.io",
        "fastmail.com",
        "hey.com",
        "zoho.com",
        "gmx.com",
        "gmx.de",
        "web.de",
        "mail.com",
        "yandex.com",
        "mail.ru",
        "qq.com",
        "163.com",
        "naver.com",
        "privaterelay.appleid.com",
    ],
)
def test_mainstream_providers_are_not_blocked(domain):
    assert not is_disposable_email(f"user@{domain}")


def test_allowlist_overrides_the_blocklist():
    blocklist = set(_entries("blocklist.txt"))

    for domain in _entries("allowlist.txt"):
        assert not is_disposable_email(f"user@{domain}"), domain
    # Otherwise the allowlist would not be exercising anything.
    assert {"duck.com", "zp.ua"} <= blocklist


def test_domain_under_an_allowlisted_registry_suffix_is_not_blocked():
    assert not is_disposable_email("user@company.zp.ua")


@pytest.mark.parametrize("filename", ["blocklist.txt", "allowlist.txt"])
def test_list_files_hold_valid_lowercase_domains(filename):
    entries = _entries(filename)

    assert entries
    assert len(entries) == len(set(entries))
    invalid = [entry for entry in entries if not _DOMAIN.match(entry)]
    assert not invalid
