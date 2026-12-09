"""The external IDs Phase issues for AWS assume-role credentials."""

import re
import secrets
import uuid

import pytest

from api.utils.crypto import random_key_pair
from api.utils.syncing.aws import auth


@pytest.fixture(autouse=True)
def server_keypair(monkeypatch):
    """The tests' own server key pair: the test SERVER_SECRET isn't a real one."""
    keypair = random_key_pair()
    monkeypatch.setattr(auth, "get_server_keypair", lambda: keypair)
    return keypair


def test_generated_id_is_one_aws_accepts():
    external_id = auth.generate_external_id("org-1")

    # AWS: 2 to 1224 characters of [\w+=,.@:/-].
    assert re.fullmatch(r"[0-9a-f]{64}", external_id)


def test_generated_id_is_recognised_for_its_organisation_only():
    external_id = auth.generate_external_id("org-1")

    assert auth.is_phase_external_id(external_id, "org-1")
    assert not auth.is_phase_external_id(external_id, "org-2")


def test_every_generated_id_is_different():
    assert auth.generate_external_id("org-1") != auth.generate_external_id("org-1")


def test_organisation_id_may_be_a_uuid_or_its_string():
    organisation_id = uuid.uuid4()
    external_id = auth.generate_external_id(str(organisation_id))

    assert auth.is_phase_external_id(external_id, organisation_id)


@pytest.mark.parametrize(
    "external_id",
    [
        None,
        "",
        "customer-chosen-id",
        secrets.token_hex(32),
        secrets.token_hex(32).upper(),
        secrets.token_hex(31),
        12345,
    ],
)
def test_an_id_phase_did_not_generate_is_not_recognised(external_id):
    assert not auth.is_phase_external_id(external_id, "org-1")


def _altered(character):
    return "0" if character != "0" else "1"


def test_an_altered_id_is_not_recognised():
    external_id = auth.generate_external_id("org-1")

    assert not auth.is_phase_external_id(
        _altered(external_id[0]) + external_id[1:], "org-1"
    )
    assert not auth.is_phase_external_id(
        external_id[:-1] + _altered(external_id[-1]), "org-1"
    )


def test_an_id_from_another_phase_instance_is_not_recognised(monkeypatch):
    external_id = auth.generate_external_id("org-1")

    other_instance = random_key_pair()
    monkeypatch.setattr(auth, "get_server_keypair", lambda: other_instance)

    assert not auth.is_phase_external_id(external_id, "org-1")
