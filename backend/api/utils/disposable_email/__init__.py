import os
from functools import lru_cache
from pathlib import Path

from django.utils.encoding import punycode

_BLOCKLIST = Path(__file__).resolve().parent / "blocklist.txt"


@lru_cache(maxsize=1)
def _blocked_domains():
    with open(_BLOCKLIST, encoding="utf-8") as f:
        return frozenset(
            line.strip() for line in f if line.strip() and not line.startswith("#")
        )


def _allowed_domains():
    raw = os.getenv("DISPOSABLE_EMAIL_DOMAIN_ALLOWLIST", "")
    return {d.strip().lower() for d in raw.split(",") if d.strip()}


def is_disposable_email(email):
    """True if the email's domain, or a parent of it, is a known disposable provider."""
    domain = email.rsplit("@", 1)[-1].strip().lower().rstrip(".")
    try:
        # Mail is sent to the punycode form, so that is the form to match.
        domain = punycode(domain)
    except UnicodeError:
        pass

    labels = domain.split(".")
    # Disposable providers accept mail on any subdomain.
    candidates = {".".join(labels[i:]) for i in range(len(labels) - 1)}
    if candidates & _allowed_domains():
        return False
    return not candidates.isdisjoint(_blocked_domains())
