"""Licenses signed with a throwaway key, in the format Phase issues them."""

import base64
import json
from datetime import date, timedelta

from nacl import encoding, signing


def license_payload(**overrides):
    payload = {
        "id": "lic_123",
        "customer_name": "Acme Inc",
        "organisation_name": "acme",
        "plan": "ENTERPRISE",
        "seats": 50,
        "tokens": 100,
        "issued_at": "2026-01-01",
        "expires_at": (date.today() + timedelta(days=365)).isoformat(),
        "metadata": {},
        "environment": "production",
        "license_type": "offline",
        "signature_date": "2026-01-01",
        "issuing_authority": "Phase",
    }
    payload.update(overrides)
    return payload


def public_key_hex(signing_key):
    return signing_key.verify_key.encode(encoder=encoding.HexEncoder).decode()


def signed_license(signing_key, **overrides):
    signed = signing_key.sign(json.dumps(license_payload(**overrides)).encode())
    body = base64.urlsafe_b64encode(bytes(signed)).decode().rstrip("=")
    return f"phase_license:v1:{public_key_hex(signing_key)}:{body}"


def new_signing_key():
    return signing.SigningKey.generate()
