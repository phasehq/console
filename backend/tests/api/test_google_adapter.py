"""Google sign-in accepts an ID token only when Google signed it."""

import base64
import hashlib
import hmac
import json
import time
import unittest
from unittest.mock import MagicMock, patch

import jwt
from allauth.socialaccount.providers.oauth2.client import OAuth2Error
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.exceptions import PyJWKClientError

from api.authentication.adapters.google import CustomGoogleOAuth2Adapter

CLIENT_ID = "123456789-abc.apps.googleusercontent.com"


def _claims(**overrides):
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": "109876543210987654321",
        "email": "alice@gmail.com",
        "email_verified": True,
        "name": "Alice Johnson",
        "iat": now,
        "exp": now + 3600,
    }
    claims.update(overrides)
    return claims


class GoogleIdTokenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.google_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        self.app = MagicMock(client_id=CLIENT_ID)
        self.provider = MagicMock()
        for target, value in (
            (
                "api.authentication.adapters.google._jwk_client"
                ".get_signing_key_from_jwt",
                MagicMock(key=self.google_key.public_key()),
            ),
            (
                "api.authentication.adapters.google.CustomGoogleOAuth2Adapter"
                ".get_provider",
                self.provider,
            ),
            ("api.authentication.adapters.google.send_login_email", None),
        ):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _complete_login(self, id_token):
        adapter = CustomGoogleOAuth2Adapter(MagicMock())
        return adapter.complete_login(
            adapter.request, self.app, MagicMock(), response={"id_token": id_token}
        )

    def _signed(self, key, **claims):
        return jwt.encode(_claims(**claims), key, algorithm="RS256")

    def test_accepts_a_token_google_signed(self):
        login = self._complete_login(self._signed(self.google_key))

        claims = self.provider.sociallogin_from_response.call_args[0][1]
        self.assertEqual(claims["sub"], "109876543210987654321")
        self.assertIs(login, self.provider.sociallogin_from_response.return_value)

    def test_rejects_a_token_signed_with_another_key(self):
        with self.assertRaises(OAuth2Error):
            self._complete_login(self._signed(self.other_key))
        self.provider.sociallogin_from_response.assert_not_called()

    def test_rejects_an_unsigned_token(self):
        unsigned = jwt.encode(_claims(), key=None, algorithm="none")

        with self.assertRaises(OAuth2Error):
            self._complete_login(unsigned)
        self.provider.sociallogin_from_response.assert_not_called()

    def test_rejects_a_token_signed_with_the_public_key_as_a_secret(self):
        public_pem = self.google_key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )

        def b64(data):
            return base64.urlsafe_b64encode(data).rstrip(b"=")

        # PyJWT won't sign with a PEM as an HMAC secret, so sign by hand.
        signing_input = b".".join(
            b64(json.dumps(part).encode())
            for part in ({"alg": "HS256", "typ": "JWT"}, _claims())
        )
        signature = hmac.new(public_pem, signing_input, hashlib.sha256).digest()
        forged = (signing_input + b"." + b64(signature)).decode()

        with self.assertRaises(OAuth2Error):
            self._complete_login(forged)
        self.provider.sociallogin_from_response.assert_not_called()

    def test_rejects_a_token_for_another_client(self):
        with self.assertRaises(OAuth2Error):
            self._complete_login(self._signed(self.google_key, aud="someone-else"))

    def test_rejects_a_token_from_another_issuer(self):
        with self.assertRaises(OAuth2Error):
            self._complete_login(
                self._signed(self.google_key, iss="https://idp.tenant.example")
            )

    def test_rejects_an_expired_token(self):
        past = int(time.time()) - 7200
        with self.assertRaises(OAuth2Error):
            self._complete_login(
                self._signed(self.google_key, iat=past, exp=past + 3600)
            )

    def test_allows_a_small_clock_difference(self):
        self._complete_login(self._signed(self.google_key, iat=int(time.time()) + 5))

    def test_fails_when_googles_keys_cannot_be_fetched(self):
        with patch(
            "api.authentication.adapters.google._jwk_client.get_signing_key_from_jwt",
            side_effect=PyJWKClientError("unreachable"),
        ):
            with self.assertRaises(OAuth2Error):
                self._complete_login(self._signed(self.google_key))
