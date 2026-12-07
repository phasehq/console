"""Overwriting a saved sealed secret through the GraphQL edit mutation.

The console never receives a saved sealed value, so every edit it sends for a
sealed secret carries a placeholder (an encrypted empty string). Only an edit
that sets `overwrite_sealed_value` may replace the stored value.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from graphql import GraphQLError

_M = "backend.graphene.mutations.environment"


def _info():
    info = MagicMock()
    info.context.user.userId = "user-1"
    return info


def _secret(type="sealed", rotating_secret_id=None):
    env = SimpleNamespace(
        id="env-1", app=SimpleNamespace(organisation="org"), save=MagicMock()
    )
    return SimpleNamespace(
        id="secret-1",
        environment=env,
        path="/",
        folder=None,
        type=type,
        rotating_secret_id=rotating_secret_id,
        version=1,
        value="ph:v1:saved",
        comment="",
        tags=MagicMock(),
        save=MagicMock(),
    )


def _data(**fields):
    data = dict(
        id="secret-1",
        path="/",
        key="ph:v1:key",
        key_digest="digest",
        value="ph:v1:sent",
        comment="",
        tags=[],
        type="sealed",
        overwrite_sealed_value=None,
    )
    data.update(fields)
    return SimpleNamespace(**data)


def _edit(secret, data):
    """Runs the edit on one secret; returns the audit log mock."""
    from backend.graphene.mutations.environment import BulkEditSecretMutation

    with patch(f"{_M}.Secret") as MockSecret, patch(
        f"{_M}.user_has_permission", return_value=True
    ), patch(f"{_M}.user_can_access_environment", return_value=True), patch(
        f"{_M}.SecretTag"
    ), patch(
        f"{_M}.create_environment_folder_structure"
    ), patch(
        f"{_M}._sync_rotating_key_map"
    ), patch(
        f"{_M}.get_resolver_request_meta", return_value=("127.0.0.1", "test")
    ), patch(
        f"{_M}.OrganisationMember"
    ), patch(
        f"{_M}.log_secret_events_bulk"
    ) as log_events:
        MockSecret.objects.get.return_value = secret
        BulkEditSecretMutation.mutate(None, _info(), [data])
    return log_events


@pytest.mark.parametrize("flag", [None, False])
def test_an_edit_without_the_flag_keeps_the_sealed_value(flag):
    secret = _secret()

    _edit(secret, _data(overwrite_sealed_value=flag, comment="ph:v1:note"))

    assert secret.value == "ph:v1:saved"
    # The rest of the edit still lands
    assert secret.comment == "ph:v1:note"
    assert secret.version == 2


def test_an_overwrite_replaces_the_sealed_value_in_one_write():
    secret = _secret()

    log_events = _edit(secret, _data(overwrite_sealed_value=True))

    assert secret.value == "ph:v1:sent"
    assert secret.type == "sealed"
    assert secret.version == 2
    secret.save.assert_called_once_with(trigger_sync=False)
    # One environment save: its syncs run once, not for a delete and a create
    secret.environment.save.assert_called_once()
    assert log_events.call_args.args[0] == [secret]


def test_an_overwrite_cannot_unseal():
    secret = _secret()

    with pytest.raises(GraphQLError, match="cannot be unsealed"):
        _edit(secret, _data(overwrite_sealed_value=True, type="secret"))

    assert secret.value == "ph:v1:saved"
    secret.save.assert_not_called()


def test_a_rotating_sealed_value_stays_with_its_rotation():
    secret = _secret(rotating_secret_id="rotation-1")

    _edit(secret, _data(overwrite_sealed_value=True))

    assert secret.value == "ph:v1:saved"


@pytest.mark.parametrize("flag", [None, True])
def test_a_secret_sealed_by_this_edit_takes_the_value_sent(flag):
    # Not sealed yet, so the client still holds its value
    secret = _secret(type="secret")

    _edit(secret, _data(overwrite_sealed_value=flag))

    assert secret.value == "ph:v1:sent"
    assert secret.type == "sealed"
