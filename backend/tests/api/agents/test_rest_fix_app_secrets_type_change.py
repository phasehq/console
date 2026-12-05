"""An Agent cannot change a stored secret into a config value. Config values
are handed to its model in the clear and are never replaced, so a retype alone
would let it read the secret's value back."""

import pytest
from rest_framework.test import APIClient

from api.models import AgentEvent, Secret, SecretEvent
from api.utils.crypto import decrypt_asymmetric
from api.utils.secrets import get_environment_keys

from .app_secrets import (
    app_connection,
    grant_app,
    lab,  # noqa: F401
    put_secret,
    refusal,
    secrets_url,
    token_client,
)


ALLOW_ALL = {"version": 1, "default": "allow", "rules": []}
REFUSED = "agent_type_change_refused"


@pytest.fixture
def writer(lab):
    grant_app(lab, app_connection(lab, [lab.dev], policy=ALLOW_ALL))
    lab.client = token_client(lab)
    lab.url = secrets_url(lab.app, "Development")
    return lab


def _typed(secret, secret_type):
    Secret.objects.filter(pk=secret.pk).update(type=secret_type)
    secret.refresh_from_db()
    return secret


def _change(lab, secret, **members):
    return lab.client.put(
        lab.url, {"secrets": [{"id": str(secret.id), **members}]}, format="json"
    )


def _stored(secret):
    """The row as it now is: its type, version and value."""

    public_key, private_key = get_environment_keys(secret.environment_id)
    secret.refresh_from_db()
    return (
        secret.type,
        secret.version,
        decrypt_asymmetric(secret.value, private_key, public_key),
    )


def _refusals(lab):
    return [
        event
        for event in AgentEvent.objects.filter(workflow=lab.workflow)
        if event.reason == REFUSED
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("stored_type", ["secret", "sealed"])
def test_an_agent_cannot_change_a_secret_into_a_config_value(writer, stored_type):
    secret = _typed(put_secret(writer.dev, "API_KEY", "the-secret-value"), stored_type)

    response = _change(writer, secret, type="config")

    body = refusal(response, 403, REFUSED)
    assert set(body) == {"error", "code"}
    assert "config value" in body["error"]
    assert _stored(secret) == (stored_type, 1, "the-secret-value")
    assert not SecretEvent.objects.filter(environment=writer.dev).exists()
    [event] = _refusals(writer)
    assert (event.method, event.proxy_decision, event.outcome) == (
        "PUT",
        AgentEvent.BLOCK,
        "denied",
    )
    assert event.detail["class"] == "update"
    # Still a secret to the Agent when it reads.
    [listed] = writer.client.get(writer.url).json()
    assert listed["type"] == stored_type


@pytest.mark.django_db
def test_a_retype_that_also_sends_a_new_value_is_refused(writer):
    secret = put_secret(writer.dev, "API_KEY", "the-secret-value")

    response = _change(writer, secret, type="config", value="replaced")

    refusal(response, 403, REFUSED)
    assert _stored(secret) == ("secret", 1, "the-secret-value")
    assert len(_refusals(writer)) == 1


@pytest.mark.django_db
def test_one_refused_retype_refuses_the_whole_update(writer):
    plain = put_secret(writer.dev, "PLAIN", "before")
    secret = put_secret(writer.dev, "API_KEY", "the-secret-value")

    response = writer.client.put(
        writer.url,
        {
            "secrets": [
                {"id": str(plain.id), "value": "after"},
                {"id": str(secret.id), "type": "config"},
            ]
        },
        format="json",
    )

    refusal(response, 403, REFUSED)
    assert _stored(plain) == ("secret", 1, "before")
    assert _stored(secret) == ("secret", 1, "the-secret-value")


@pytest.mark.django_db
def test_a_config_value_stays_config_with_a_new_value(writer):
    config = _typed(put_secret(writer.dev, "LOG_LEVEL", "debug"), "config")

    response = _change(writer, config, type="config", value="info")

    assert response.status_code == 200, response.content
    assert _stored(config) == ("config", 2, "info")
    assert _refusals(writer) == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "stored_type, asked", [("secret", "sealed"), ("config", "secret"), ("secret", "secret")]
)
def test_an_agent_may_make_a_value_more_guarded(writer, stored_type, asked):
    secret = _typed(put_secret(writer.dev, "API_KEY", "the-value"), stored_type)

    response = _change(writer, secret, type=asked)

    assert response.status_code == 200, response.content
    assert _stored(secret) == (asked, 2, "the-value")
    assert _refusals(writer) == []


@pytest.mark.django_db
def test_an_agent_may_create_a_new_key_as_config(writer):
    response = writer.client.post(
        writer.url,
        {"secrets": [{"key": "LOG_LEVEL", "value": "debug", "type": "config"}]},
        format="json",
    )

    assert response.status_code == 200, response.content
    [created] = Secret.objects.filter(environment=writer.dev)
    assert created.type == "config"
    assert _refusals(writer) == []


@pytest.mark.django_db
def test_a_retype_of_an_unknown_or_malformed_id_is_answered_by_the_view(writer):
    for identifier in ("00000000-0000-0000-0000-000000000000", "not-an-id", 7, None):
        response = writer.client.put(
            writer.url,
            {"secrets": [{"id": identifier, "type": "config"}]},
            format="json",
        )
        assert response.status_code == 404, response.content
    assert _refusals(writer) == []


@pytest.mark.django_db
def test_a_secret_of_another_environment_is_not_this_calls_to_refuse(writer):
    elsewhere = put_secret(writer.staging, "API_KEY", "staging-value")

    response = _change(writer, elsewhere, type="config")

    assert response.status_code == 404, response.content
    assert _stored(elsewhere) == ("secret", 1, "staging-value")


@pytest.mark.django_db
def test_a_member_still_changes_a_secret_into_a_config_value(lab):
    secret = put_secret(lab.dev, "LOG_LEVEL", "debug")
    client = APIClient()
    client.force_authenticate(
        user=lab.approver.user,
        token={
            "auth_type": "User",
            "org_member": lab.approver,
            "service_account": None,
            "service_account_token": None,
            "agent": None,
            "agent_token": None,
            "workflow": None,
            "organisation": lab.organisation,
            "environment": lab.dev,
            "app": lab.app,
        },
    )

    response = client.put(
        secrets_url(lab.app, "Development"),
        {"secrets": [{"id": str(secret.id), "type": "config"}]},
        format="json",
    )

    assert response.status_code == 200, response.content
    assert _stored(secret) == ("config", 2, "debug")
    assert not AgentEvent.objects.filter(reason=REFUSED).exists()
