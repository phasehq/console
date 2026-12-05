from functools import lru_cache
from pathlib import Path

from django.utils.encoding import punycode

_DATA_DIR = Path(__file__).resolve().parent


def _read_domains(filename):
    with open(_DATA_DIR / filename, encoding="utf-8") as f:
        return {line.strip() for line in f if line.strip() and not line.startswith("#")}


@lru_cache(maxsize=1)
def _blocked_domains():
    return frozenset(_read_domains("blocklist.txt") - _read_domains("allowlist.txt"))


def is_disposable_email(email):
    """True if the email's domain, or a parent of it, is a known disposable provider."""
    domain = email.rsplit("@", 1)[-1].strip().lower().rstrip(".")
    try:
        # Mail is sent to the punycode form, so that is the form to match.
        domain = punycode(domain)
    except UnicodeError:
        pass

    blocked = _blocked_domains()
    labels = domain.split(".")
    # Disposable providers accept mail on any subdomain.
    return any(".".join(labels[i:]) in blocked for i in range(len(labels) - 1))
