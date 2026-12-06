"""Tests for the disposable email domain check used by Cloud sign-ups."""

import re
from pathlib import Path

import pytest

from api.utils import disposable_email
from api.utils.disposable_email import is_disposable_email

_ALLOWLIST_ENV = "DISPOSABLE_EMAIL_DOMAIN_ALLOWLIST"

_DOMAIN = re.compile(
    r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$"
)


@pytest.fixture(autouse=True)
def _no_allowlist(monkeypatch):
    monkeypatch.delenv(_ALLOWLIST_ENV, raising=False)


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
        "user@mailinator.com\u3002",
        "user@mailinator.com\uff0e",
        "user@mailinator.com\uff61",
        # Listed as xn--5nx.cc
        "user@灵.cc",
        # No domain to look up.
        "user@[192.0.2.1]",
    ],
)
def test_disposable_addresses_are_detected(email):
    assert is_disposable_email(email)


def test_overlong_address_is_refused():
    assert is_disposable_email("a@" + "a." * 50_000 + "com")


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
        # Listed by some upstream lists, removed from ours
        "hotmail.co.in",
        "sohu.com",
        "ukr.net",
        "riseup.net",
        "passmail.net",
        "simplelogin.com",
        "keemail.me",
        "nus.edu.sg",
    ],
)
def test_mainstream_providers_are_not_blocked(domain):
    assert not is_disposable_email(f"user@{domain}")


def test_allowlisted_domain_and_its_subdomains_are_not_blocked(monkeypatch):
    monkeypatch.setenv(_ALLOWLIST_ENV, " Mailinator.com , euploading.com,")

    assert not is_disposable_email("user@mailinator.com")
    assert not is_disposable_email("user@inbox.mailinator.com")
    assert not is_disposable_email("user@euploading.com")
    assert is_disposable_email("user@yopmail.com")


def test_allowlisting_a_subdomain_leaves_its_parent_blocked(monkeypatch):
    monkeypatch.setenv(_ALLOWLIST_ENV, "team.mailinator.com")

    assert not is_disposable_email("user@team.mailinator.com")
    assert is_disposable_email("user@mailinator.com")


def test_blocklist_holds_valid_lowercase_domains():
    path = Path(disposable_email.__file__).parent / "blocklist.txt"
    entries = [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]

    assert entries
    assert len(entries) == len(set(entries))
    assert not [entry for entry in entries if not _DOMAIN.match(entry)]
