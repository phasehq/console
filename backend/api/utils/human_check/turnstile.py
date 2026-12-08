"""Cloudflare Turnstile, the first provider behind `api.utils.human_check`."""

import requests

NAME = "turnstile"

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TIMEOUT_SECONDS = 5

# Turnstile tokens are at most 2048 characters
MAX_TOKEN_LENGTH = 2048


class Unavailable(Exception):
    """siteverify could not be reached, or did not answer as documented."""


def siteverify(secret, token, remote_ip=None):
    """Ask Cloudflare whether a token is valid. Returns the decoded answer,
    which has at least `success` and `error-codes`. Raises Unavailable if
    there is no usable answer, including on a timeout."""
    data = {"secret": secret, "response": token}
    if remote_ip:
        data["remoteip"] = remote_ip
    try:
        response = requests.post(SITEVERIFY_URL, data=data, timeout=TIMEOUT_SECONDS)
    except requests.RequestException as e:
        raise Unavailable(type(e).__name__) from None

    # A refusal can come with an error status, e.g. 400 for a wrong secret
    # key, and still carry its error codes, so read the answer either way.
    try:
        answer = response.json()
    except ValueError:
        answer = None
    if not isinstance(answer, dict) or not isinstance(answer.get("success"), bool):
        raise Unavailable(f"HTTP {response.status_code}")
    if answer["success"] and response.status_code != 200:
        raise Unavailable(f"HTTP {response.status_code}")
    return answer
