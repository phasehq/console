"""verify_license: an expired license is told apart from one no key signed."""

from datetime import date, timedelta
from unittest.mock import patch

import pytest

from ee.licensing import verifier
from tests.ee.licensing.licenses import new_signing_key, public_key_hex, signed_license


@pytest.fixture
def signing_key():
    key = new_signing_key()
    with patch.object(
        verifier,
        "VERIFIER_KEYS",
        [public_key_hex(new_signing_key()), public_key_hex(key)],
    ):
        yield key


def test_license_signed_by_a_known_key_is_valid(signing_key):
    is_valid, phase_license = verifier.verify_license(signed_license(signing_key))

    assert is_valid is True
    assert phase_license.id == "lic_123"
    assert phase_license.organisation_name == "acme"
    assert phase_license.plan == "ENTERPRISE"


def test_expired_license_is_returned_as_not_valid(signing_key):
    yesterday = date.today() - timedelta(days=1)

    is_valid, phase_license = verifier.verify_license(
        signed_license(signing_key, expires_at=yesterday.isoformat())
    )

    assert is_valid is False
    assert phase_license.expires_at == yesterday


def test_license_expiring_today_is_still_valid(signing_key):
    is_valid, _ = verifier.verify_license(
        signed_license(signing_key, expires_at=date.today().isoformat())
    )

    assert is_valid is True


def test_license_signed_by_an_unknown_key_is_rejected(signing_key):
    assert verifier.verify_license(signed_license(new_signing_key())) is None


def test_tampered_license_is_rejected(signing_key):
    license_str = signed_license(signing_key)
    prefix, body = license_str.rsplit(":", 1)
    tampered = body[:-4] + ("AAAA" if not body.endswith("AAAA") else "BBBB")

    assert verifier.verify_license(f"{prefix}:{tampered}") is None


@pytest.mark.parametrize(
    "license_str",
    ["", "not a license", "phase_license:v2:abc:def", "phase_license:v1:abc"],
)
def test_malformed_license_is_rejected_without_trying_the_keys(
    signing_key, license_str
):
    with patch.object(verifier, "verify_signature") as verify_signature:
        assert verifier.verify_license(license_str) is None

    verify_signature.assert_not_called()
