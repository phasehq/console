"""WebAuthn (passkey) second factor on top of py_webauthn."""

import json
import logging
import os
from urllib.parse import urlparse

from django.core.cache import cache
from django.utils import timezone
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import (
    base64url_to_bytes,
    bytes_to_base64url,
    decode_credential_public_key,
    encode_cbor,
    options_to_json_dict,
    parse_cbor,
    parse_client_data_json,
)
from webauthn.helpers.exceptions import InvalidAuthenticationResponse
from webauthn.helpers.structs import (
    AttestationConveyancePreference,
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    CredentialDeviceType,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from api.models import UserPasskey
from api.utils.passkey_authenticators import AUTHENTICATOR_NAMES

logger = logging.getLogger(__name__)

RP_NAME = "Phase Console"
# Long enough to find and tap a security key.
CEREMONY_TIMEOUT_MS = 120_000
CHALLENGE_TTL = 300

MAX_PASSKEYS_PER_USER = 20
PASSKEY_NAME_MAX_LENGTH = 64
# Registration responses with "none" attestation are a few KB at most.
MAX_CREDENTIAL_JSON_LENGTH = 64 * 1024
# WebAuthn: credential IDs are at most 1023 bytes.
MAX_CREDENTIAL_ID_BYTES = 1023

# Per purpose, so a management proof's challenge can't finish a sign-in.
PURPOSE_REGISTER = "register"
PURPOSE_MANAGE = "manage"
PURPOSE_LOGIN = "login"

_KNOWN_TRANSPORTS = {t.value for t in AuthenticatorTransport}
_SECURITY_KEY_TRANSPORTS = {"usb", "nfc", "ble", "smart-card"}

KIND_SYNCED = "synced"
KIND_SECURITY_KEY = "security_key"
KIND_DEVICE = "device"
_KIND_LABELS = {
    KIND_SYNCED: "Passkey",
    KIND_SECURITY_KEY: "Hardware security key",
    KIND_DEVICE: "Device passkey",
}

# The algorithms py_webauthn offers and accepts by default.
_COSE_ALGORITHMS = {-8: "EdDSA", -7: "ES256", -257: "RS256"}
_COSE_CURVES = {1: "P-256", 6: "Ed25519"}


def passkey_kind(backup_eligible, transports):
    if backup_eligible:
        return KIND_SYNCED
    transports = set(transports or [])
    if transports & _SECURITY_KEY_TRANSPORTS:
        return KIND_SECURITY_KEY
    if "internal" in transports:
        return KIND_DEVICE
    return KIND_SECURITY_KEY


def authenticator_name(aaguid):
    """Provider or key model for a known AAGUID (browsers may send zeros)."""
    return AUTHENTICATOR_NAMES.get((aaguid or "").lower())


def suggested_name(user, aaguid, kind):
    """Provider or key model, else the kind; numbered when already taken."""
    base = (authenticator_name(aaguid) or _KIND_LABELS[kind])[
        : PASSKEY_NAME_MAX_LENGTH - 4
    ]
    taken = {
        existing.casefold()
        for existing in UserPasskey.objects.filter(user=user).values_list(
            "name", flat=True
        )
    }
    name, n = base, 2
    while name.casefold() in taken:
        name, n = f"{base} {n}", n + 1
    return name


def public_key_jwk(public_key):
    """The stored COSE public key as JWK fields, for display."""
    try:
        key = decode_credential_public_key(bytes(public_key))
    except Exception:
        return None
    jwk = {"alg": _COSE_ALGORITHMS.get(int(key.alg), str(int(key.alg)))}
    if hasattr(key, "n"):
        jwk.update(kty="RSA", n=bytes_to_base64url(key.n), e=bytes_to_base64url(key.e))
    elif hasattr(key, "y"):
        jwk.update(
            kty="EC",
            crv=_COSE_CURVES.get(int(key.crv), str(int(key.crv))),
            x=bytes_to_base64url(key.x),
            y=bytes_to_base64url(key.y),
        )
    elif hasattr(key, "x"):
        jwk.update(
            kty="OKP",
            crv=_COSE_CURVES.get(int(key.crv), str(int(key.crv))),
            x=bytes_to_base64url(key.x),
        )
    return jwk


class PasskeyError(Exception):
    """A failed ceremony; `code` keys its user-facing message in _MESSAGES."""

    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


# User-facing: what happened and what to do, nothing internal.
_MESSAGES = {
    "invalid_response": "The browser sent an invalid passkey response. Please try again.",
    "wrong_origin": "Passkeys aren't set up for this address. Open Phase Console at "
    "its usual address, or ask your administrator to check its allowed origins.",
    "registration_expired": "Passkey setup expired. Please try again.",
    "registration_failed": "Couldn't verify the passkey. Please try again, or use a "
    "different passkey or hardware security key.",
    "expired": "This passkey request has expired. Please try again.",
    "unknown_credential": "This passkey isn't registered to your account. Try "
    "another passkey or hardware security key.",
    "counter": "This hardware security key's signature counter went backwards, which can "
    "mean it was copied, so it wasn't accepted. Use another method, then remove "
    "and re-add the key.",
    "concurrent_use": "This passkey was just used for another request. Please try again.",
    "verification_failed": "This passkey couldn't be verified. Please try again, "
    "or use another method.",
}


def passkey_error_details(error):
    """(code, message) from the fixed table, never the exception's text."""
    for code, message in _MESSAGES.items():
        if error.code == code:
            return code, message
    return "verification_failed", _MESSAGES["verification_failed"]


def _failure(user, ceremony, code, reason):
    """Log why a ceremony failed and return the error to raise."""
    logger.info(
        json.dumps(
            {
                "event": f"passkey_{ceremony}_failed",
                "user_id": str(user.userId),
                "code": code,
                # Partly client-supplied: keep log lines bounded.
                "reason": str(reason)[:200],
            }
        )
    )
    return PasskeyError(_MESSAGES[code], code)


def _verification_failure(user, ceremony, exc, code):
    """A py_webauthn rejection, mapped to what the user can act on."""
    reason = str(exc)
    if reason.startswith(("Unexpected client data origin", "Unexpected RP ID hash")):
        code = "wrong_origin"
    return _failure(user, ceremony, code, reason)


def _parse_origin(value):
    """(origin, host) as a browser writes it, or None without a usable host."""
    value = value.strip().rstrip("/")
    if "://" not in value:
        value = f"https://{value}"
    parsed = urlparse(value)
    host = (parsed.hostname or "").rstrip(".")
    if not host:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if port == {"https": 443, "http": 80}.get(scheme):
        port = None
    return f"{scheme}://{host}" + (f":{port}" if port else ""), host


def _allowed_origins():
    parsed = (_parse_origin(o) for o in os.getenv("ALLOWED_ORIGINS", "").split(","))
    return [p for p in parsed if p]


def get_rp_id():
    """First ALLOWED_ORIGINS host. Changing it invalidates every passkey."""
    origins = _allowed_origins()
    return origins[0][1] if origins else "localhost"


def get_expected_origins():
    """Allowed origins on the RP ID's host or its subdomains."""
    rp_id = get_rp_id()
    return list(
        dict.fromkeys(
            origin
            for origin, host in _allowed_origins()
            if host == rp_id or host.endswith("." + rp_id)
        )
    )


def user_handle(user):
    """Stable and PII-free: platforms key passkeys by RP ID + user.id."""
    return str(user.userId).encode()


def _challenge_key(purpose, user, challenge):
    return (
        f"webauthn_challenge:{purpose}:{user.userId}:{bytes_to_base64url(challenge)}"
    )


def _store_challenge(purpose, user, challenge):
    # One key per challenge: several can be outstanding (two tabs, re-renders).
    cache.set(_challenge_key(purpose, user, challenge), 1, timeout=CHALLENGE_TTL)


def _challenge_outstanding(purpose, user, challenge):
    return cache.get(_challenge_key(purpose, user, challenge)) is not None


def _claim_challenge(purpose, user, challenge):
    """Single use: of two concurrent claims, only the successful delete wins."""
    return bool(cache.delete(_challenge_key(purpose, user, challenge)))


def claim_registration_challenge(user, challenge):
    """False when the challenge expired or a concurrent request claimed it."""
    return _claim_challenge(PURPOSE_REGISTER, user, challenge)


def _signed_challenge(credential):
    """The challenge in clientDataJSON: a lookup key, checked by verification."""
    response = credential.get("response")
    client_data = response.get("clientDataJSON") if isinstance(response, dict) else None
    if not isinstance(client_data, str):
        return None
    try:
        return parse_client_data_json(base64url_to_bytes(client_data)).challenge
    except Exception:
        # Any malformed input, including JSON nested past the recursion limit.
        return None


def _load_credential(credential_json):
    """The response as a dict, or None. Strings only, so the size cap applies."""
    if (
        not isinstance(credential_json, str)
        or len(credential_json) > MAX_CREDENTIAL_JSON_LENGTH
    ):
        return None
    try:
        credential = json.loads(credential_json)
    except (ValueError, RecursionError):
        return None
    return credential if isinstance(credential, dict) else None


def _descriptor(passkey):
    transports = [
        AuthenticatorTransport(t)
        for t in passkey.transports or []
        if t in _KNOWN_TRANSPORTS
    ]
    return PublicKeyCredentialDescriptor(
        id=base64url_to_bytes(passkey.credential_id),
        transports=transports or None,
    )


def registration_options(user):
    """Creation options (JSON-ready). Stores the challenge."""
    existing = UserPasskey.objects.filter(user=user)
    options = generate_registration_options(
        rp_id=get_rp_id(),
        rp_name=RP_NAME,
        user_id=user_handle(user),
        user_name=user.email,
        user_display_name=getattr(user, "full_name", "") or user.email,
        timeout=CEREMONY_TIMEOUT_MS,
        # Only so browsers pass the AAGUID through for labels; never verified.
        attestation=AttestationConveyancePreference.DIRECT,
        # A second factor: no discoverable credential or UV, so a key is one tap.
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.DISCOURAGED,
            user_verification=UserVerificationRequirement.DISCOURAGED,
        ),
        exclude_credentials=[_descriptor(p) for p in existing],
    )
    _store_challenge(PURPOSE_REGISTER, user, options.challenge)
    data = options_to_json_dict(options)
    # Security keys only support PRF on credentials created with it.
    data["extensions"] = {"credProps": True, "prf": {}}
    return data


def _as_none_attestation(credential):
    """Attestation reduced to "none": never trusted, so it can't refuse a key."""
    response = credential.get("response")
    if not isinstance(response, dict) or not isinstance(
        response.get("attestationObject"), str
    ):
        return credential
    try:
        attestation = parse_cbor(base64url_to_bytes(response["attestationObject"]))
    except Exception:
        # Malformed: verification reports it.
        return credential
    if not isinstance(attestation, dict) or attestation.get("fmt") == "none":
        return credential
    stripped = {"fmt": "none", "attStmt": {}, "authData": attestation.get("authData")}
    try:
        encoded = encode_cbor(stripped)
    except Exception:
        # Malformed: verification reports it.
        return credential
    return {
        **credential,
        "response": {**response, "attestationObject": bytes_to_base64url(encoded)},
    }


def verify_registration(user, credential_json):
    """(UserPasskey fields, challenge). Claim the challenge before storing."""
    credential = _load_credential(credential_json)
    challenge = _signed_challenge(credential) if credential else None
    if challenge is None:
        raise _failure(user, "registration", "invalid_response", "unparseable")
    if not _challenge_outstanding(PURPOSE_REGISTER, user, challenge):
        raise _failure(
            user, "registration", "registration_expired", "challenge not outstanding"
        )
    try:
        verified = verify_registration_response(
            credential=_as_none_attestation(credential),
            expected_challenge=challenge,
            expected_rp_id=get_rp_id(),
            expected_origin=get_expected_origins(),
            require_user_verification=False,
        )
    except Exception as e:
        # Fail closed on anything malformed, not only py_webauthn's errors.
        raise _verification_failure(user, "registration", e, "registration_failed")
    # The spec's maximum; longer IDs could also overflow the unique index.
    if len(verified.credential_id) > MAX_CREDENTIAL_ID_BYTES:
        raise _failure(
            user, "registration", "registration_failed", "credential ID too long"
        )

    response = credential.get("response")
    transports = response.get("transports") if isinstance(response, dict) else None
    if not isinstance(transports, list):
        transports = []
    extensions = credential.get("clientExtensionResults")
    prf = extensions.get("prf") if isinstance(extensions, dict) else None
    fields = {
        "credential_id": bytes_to_base64url(verified.credential_id),
        "public_key": verified.credential_public_key,
        "sign_count": verified.sign_count,
        "aaguid": verified.aaguid,
        "transports": list(
            dict.fromkeys(
                t for t in transports if isinstance(t, str) and t in _KNOWN_TRANSPORTS
            )
        ),
        "backup_eligible": verified.credential_device_type
        == CredentialDeviceType.MULTI_DEVICE,
        "backed_up": verified.credential_backed_up,
        "prf_enabled": isinstance(prf, dict) and prf.get("enabled") is True,
    }
    return fields, challenge


def authentication_options(user, purpose):
    """Request options (JSON-ready), or None without passkeys. Stores the challenge."""
    passkeys = list(UserPasskey.objects.filter(user=user))
    if not passkeys:
        return None
    options = generate_authentication_options(
        rp_id=get_rp_id(),
        timeout=CEREMONY_TIMEOUT_MS,
        allow_credentials=[_descriptor(p) for p in passkeys],
        user_verification=UserVerificationRequirement.DISCOURAGED,
    )
    _store_challenge(purpose, user, options.challenge)
    return options_to_json_dict(options)


def verify_assertion(user, purpose, credential_json):
    """The user's passkey that signed the challenge. One attempt per challenge."""
    credential = _load_credential(credential_json)
    challenge = _signed_challenge(credential) if credential else None
    if challenge is None:
        raise _failure(user, "assertion", "invalid_response", "unparseable")
    if not _claim_challenge(purpose, user, challenge):
        raise _failure(user, "assertion", "expired", "challenge not outstanding")
    raw_id = credential.get("rawId")
    try:
        if not isinstance(raw_id, str):
            raise ValueError("missing rawId")
        credential_id = bytes_to_base64url(base64url_to_bytes(raw_id))
    except ValueError:
        raise _failure(user, "assertion", "invalid_response", "unparseable")

    passkey = UserPasskey.objects.filter(user=user, credential_id=credential_id).first()
    if passkey is None:
        raise _failure(
            user, "assertion", "unknown_credential", "not registered to the user"
        )

    # Synced passkeys report 0 or per-device counters; challenges stop replays.
    enforce_counter = not passkey.backup_eligible
    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=get_rp_id(),
            expected_origin=get_expected_origins(),
            credential_public_key=bytes(passkey.public_key),
            credential_current_sign_count=passkey.sign_count if enforce_counter else 0,
            require_user_verification=False,
        )
    except InvalidAuthenticationResponse as e:
        if str(e).startswith("Response sign count"):
            raise _failure(user, "assertion", "counter", str(e))
        raise _verification_failure(user, "assertion", e, "verification_failed")
    except Exception as e:
        # Fail closed on anything malformed, not only py_webauthn's errors.
        raise _verification_failure(user, "assertion", e, "verification_failed")

    # Conditional, so two assertions checked against one count can't both pass.
    rows = UserPasskey.objects.filter(pk=passkey.pk)
    if enforce_counter and verified.new_sign_count > 0:
        rows = rows.filter(sign_count__lt=verified.new_sign_count)
    updated = rows.update(
        sign_count=verified.new_sign_count,
        backed_up=verified.credential_backed_up,
        last_used_at=timezone.now(),
    )
    if updated != 1:
        raise _failure(
            user, "assertion", "concurrent_use", "counter advanced concurrently"
        )
    return passkey
