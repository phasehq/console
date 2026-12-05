import jwt
from api.emails import send_login_email
from allauth.socialaccount.providers.oauth2.client import OAuth2Error
from allauth.socialaccount.providers.google.views import GoogleOAuth2Adapter

GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"

# One client per process, so Google's signing keys are cached between logins.
_jwk_client = jwt.PyJWKClient(GOOGLE_JWKS_URL, lifespan=3600, timeout=10)


class CustomGoogleOAuth2Adapter(GoogleOAuth2Adapter):
    def complete_login(self, request, app, token, response, **kwargs):
        try:
            id_token = response["id_token"]  # another nested id_token was returned
            signing_key = _jwk_client.get_signing_key_from_jwt(id_token)
            identity_data = jwt.decode(
                id_token,
                key=signing_key.key,
                algorithms=["RS256"],
                issuer=self.id_token_issuer,
                audience=app.client_id,
                # Google's clock can be slightly ahead of ours.
                leeway=10,
            )
        except jwt.PyJWTError as e:
            raise OAuth2Error("Invalid id_token") from e
        login = self.get_provider().sociallogin_from_response(request, identity_data)
        email = identity_data.get("email")
        full_name = identity_data.get("name")  # Get the full name from the id_token

        try:
            send_login_email(request, email, full_name, "Google")
        except Exception as e:
            print(f"Error sending email: {e}")

        return login
