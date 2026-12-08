"""An allowed call an Agent token makes to the secrets API leaves no Agent
event, whatever came of it. The app's own log records each secret it read or
wrote, and names the Agent, its token and its Workflow."""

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


def _agent_events(lab):
    return list(
        AgentEvent.objects.filter(workflow=lab.workflow, event_type="app_secrets")
    )


@pytest.mark.django_db
def test_the_apps_log_names_the_agent_for_each_kind_of_allowed_call(writer):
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
    assert _agent_events(writer) == []


@pytest.mark.django_db
def test_an_allowed_call_the_secrets_api_fails_itself_leaves_no_agent_event(writer):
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
    # Nothing was read or written, so no log has anything to hold.
    assert _agent_events(writer) == []
    assert not SecretEvent.objects.filter(environment=writer.dev).exists()


@pytest.mark.django_db
def test_an_allowed_read_that_finds_nothing_leaves_no_agent_event(writer):
    put_secret(writer.dev, "KEPT", "v")

    nothing = writer.client.get(f"{writer.url}&key=ABSENT")

    assert (nothing.status_code, nothing.json()) == (200, [])
    assert _agent_events(writer) == []
    assert not SecretEvent.objects.filter(environment=writer.dev).exists()


@pytest.mark.django_db
def test_an_ask_and_a_refusal_each_leave_an_agent_event(lab):
    policy = {
        "version": 1,
        "default": "ask",
        "rules": [{"class": "delete", "effect": "block"}],
    }
    grant_app(lab, app_connection(lab, [lab.dev], policy=policy))
    client = token_client(lab)
    url = secrets_url(lab.app, "Development")

    asked = client.get(url)
    blocked = client.delete(url, {"secrets": ["x"]}, format="json")

    assert (asked.status_code, blocked.status_code) == (403, 403)
    events = sorted(_agent_events(lab), key=lambda event: event.ingest_seq)
    assert [
        (event.method, event.proxy_decision, event.outcome, event.reason)
        for event in events
    ] == [
        ("GET", AgentEvent.ASK, "denied", "agent_access_ask"),
        ("DELETE", AgentEvent.BLOCK, "denied", "agent_access_blocked"),
    ]
    for event in events:
        assert event.detail["environment_name"] == "Development"
