"""A call an Agent token makes to the secrets API that the app's own log does
not hold leaves an Agent event: one the API itself fails, and a read that
finds nothing."""

import pytest

from api.models import AgentEvent, SecretEvent

from .app_secrets import (
    app_connection,
    grant_app,
    lab,  # noqa: F401
    put_secret,
    secrets_url,
    token_client,
)


ALLOW_ALL = {"version": 1, "default": "allow", "rules": []}


@pytest.fixture
def writer(lab):
    grant_app(lab, app_connection(lab, [lab.dev], policy=ALLOW_ALL))
    lab.client = token_client(lab)
    lab.url = secrets_url(lab.app, "Development")
    return lab


def _post(lab, value, key="NEW"):
    return lab.client.post(
        lab.url, {"secrets": [{"key": key, "value": value}]}, format="json"
    )

@pytest.mark.django_db
def test_calls_the_secrets_api_fails_itself_are_recorded(writer):
    put_secret(writer.dev, "DUP", "v")

    duplicate = _post(writer, "x", key="DUP")
    missing = writer.client.put(
        writer.url,
        {"secrets": [{"id": "00000000-0000-0000-0000-000000000000", "value": "x"}]},
        format="json",
    )
    malformed = writer.client.post(writer.url, {"secrets": []}, format="json")

    assert (duplicate.status_code, missing.status_code, malformed.status_code) == (
        409,
        404,
        400,
    )
    events = list(
        AgentEvent.objects.filter(
            workflow=writer.workflow, event_type="app_secrets"
        ).order_by("ingest_seq")
    )
    assert [(event.method, event.status_code) for event in events] == [
        ("POST", 409),
        ("PUT", 404),
        ("POST", 400),
    ]
    for event in events:
        # Allowed by the grant; the call itself failed.
        assert (event.proxy_decision, event.outcome) == (AgentEvent.ALLOW, "error")
        assert event.detail["environment_name"] == "Development"
        assert event.session_id is None
    assert not SecretEvent.objects.filter(environment=writer.dev).exists()


@pytest.mark.django_db
def test_an_allowed_read_that_finds_nothing_is_recorded(writer):
    put_secret(writer.dev, "KEPT", "v")

    nothing = writer.client.get(f"{writer.url}&key=ABSENT")

    assert (nothing.status_code, nothing.json()) == (200, [])
    # The app's own log has an entry per secret read, so none for this call.
    assert not SecretEvent.objects.filter(environment=writer.dev).exists()
    [event] = AgentEvent.objects.filter(
        workflow=writer.workflow, event_type="app_secrets"
    )
    assert (event.method, event.status_code) == ("GET", 200)
    assert (event.proxy_decision, event.outcome) == (AgentEvent.ALLOW, "allowed")
    assert event.detail["class"] == "read"
    assert "ABSENT" not in f"{event.path} {event.detail} {event.reason}"


@pytest.mark.django_db
def test_an_allowed_call_the_apps_log_holds_leaves_no_agent_event(writer):
    created = _post(writer, "one")
    assert created.status_code == 200, created.content
    secret_id = created.json()[0]["id"]
    calls = [
        writer.client.get(writer.url),
        writer.client.put(
            writer.url, {"secrets": [{"id": secret_id, "value": "two"}]}, format="json"
        ),
        writer.client.delete(writer.url, {"secrets": [secret_id]}, format="json"),
    ]

    assert [call.status_code for call in calls] == [200, 200, 200]
    logged = SecretEvent.objects.filter(environment=writer.dev).order_by("timestamp")
    assert [entry.event_type for entry in logged] == [
        SecretEvent.CREATE,
        SecretEvent.READ,
        SecretEvent.UPDATE,
        SecretEvent.DELETE,
    ]
    for entry in logged:
        assert str(entry.agent_id) == str(writer.agent.id)
        assert str(entry.agent_token_id) == str(writer.client.agent_token.id)
        assert str(entry.agent_workflow_id) == str(writer.workflow.id)
    assert not AgentEvent.objects.filter(
        workflow=writer.workflow, event_type="app_secrets"
    ).exists()
