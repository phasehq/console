from api.utils.syncing.auth import get_credentials
import requests
import re
from django.conf import settings
from api.utils.network import validate_url_is_safe
from api.utils.safe_requests import SafeSession, describe_error


def get_nomad_token_info(credential_id):
    """Get info for a given nomad token."""

    credentials = get_credentials(credential_id)

    NOMAD_ADDR = credentials["nomad_addr"]
    NOMAD_TOKEN = credentials["nomad_token_secret"]

    if settings.APP_HOST == "cloud":
        validate_url_is_safe(NOMAD_ADDR)

    session = SafeSession()
    session.headers.update(
        {
            "Authorization": f"Bearer {NOMAD_TOKEN}",
            "Content-Type": "application/json",
        }
    )

    url = f"{NOMAD_ADDR}/v1/acl/token/self"
    response = session.get(url)
    response.raise_for_status()
    return response.json()


def test_nomad_creds(credential_id):
    """Test Nomad credentials by attempting to get token info."""
    try:
        get_nomad_token_info(credential_id)
        return True
    except requests.HTTPError as e:
        return False


def sync_nomad_secrets(secrets, credential_id, path, namespace="default"):
    results = {}

    if not secrets or len(secrets) == 0:
        results["error"] = "Error: No secrets to sync."
        return False, results

    try:
        secrets_dict = {k: v for k, v, _ in secrets}

        # Regex to validate the path
        path_regex = re.compile(r"^[a-zA-Z0-9-_~/]{1,128}$")

        # Normalize and check the path
        safe_path = path.strip("/").replace("//", "/")
        if not path_regex.match(safe_path):
            raise ValueError(
                f"Invalid path: {safe_path}. Path must match the pattern [a-zA-Z0-9-_~/]{{1,128}}."
            )

        credentials = get_credentials(credential_id)

        NOMAD_ADDR = credentials["nomad_addr"]
        NOMAD_TOKEN = credentials["nomad_token_secret"]

        if settings.APP_HOST == "cloud":
            validate_url_is_safe(NOMAD_ADDR)

        session = SafeSession()
        session.headers.update(
            {
                "Authorization": f"Bearer {NOMAD_TOKEN}",
                "Content-Type": "application/json",
            }
        )

        url = f"{NOMAD_ADDR}/v1/var/{safe_path}?namespace={namespace}"

        # All secrets are included under the 'Items' field in the payload
        payload = {
            "Namespace": namespace,
            "Path": safe_path,
            "Items": secrets_dict,
        }

        response = session.put(url, json=payload)

        response.raise_for_status()

        success = True
        results["message"] = (
            f"All secrets successfully synced to Nomad at path: {safe_path} in namespace: {namespace}."
        )

    except Exception as e:
        success = False
        results["error"] = f"An error occurred: {describe_error(e)}"

    return success, results
