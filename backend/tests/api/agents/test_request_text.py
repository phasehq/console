"""What text a request may carry: everything in it is stored, and what an
Agent names is shown to the members who review it."""

import json

import pytest

from api.models import AgentConnection, AgentRequest

from .custom_connections import (
    agent_client,
    ask,
    custom_connection,
    definition,
    filed,
    for_workflow,
    grant,
    refused,
    use_test_server_keypair,
    workspace,
)


@pytest.fixture(autouse=True)
def server_keypair(monkeypatch):
    use_test_server_keypair(monkeypatch)


@pytest.fixture
def space(db):
    space = workspace("request-text")
    space.client, _ = agent_client(space)
    for_workflow(space.client, space.workflow)
    return space


def _packaged_setup(**changes):
    return {
        "schemaVersion": 1,
        "kind": "setup",
        "serviceType": "aws",
        "credentialProvider": "aws",
        "credentialName": "AWS deploy",
        "markdown": "Connect this Workflow to AWS.",
        **changes,
    }


def _create(**changes):
    return {
        "schemaVersion": 1,
        "action": {
            "type": "agent_connection.create",
            "version": 1,
            "serviceType": "http",
            "name": "Example API",
            "definition": definition(),
            **changes,
        },
    }


def _send(client, path, body):
    """Send the body as ASCII JSON, which carries a lone surrogate as an escape."""

    return client.post(path, json.dumps(body), content_type="application/json")


# --- Text the database cannot store ----------------------------------------------


@pytest.mark.parametrize("text", ["line\x00break", "lone \ud800 half", "\udfff"])
@pytest.mark.parametrize(
    "body",
    [
        lambda text: _packaged_setup(markdown=f"Connect AWS. {text}"),
        lambda text: _packaged_setup(dedupKey=text),
        lambda text: _packaged_setup(credentialName=text),
        lambda text: _packaged_setup(title=text),
        lambda text: _create(name=text),
        lambda text: {
            "schemaVersion": 1,
            "action": {
                "type": "agent_workflow.context_update",
                "version": 1,
                "markdown": text,
            },
        },
        lambda text: {**_packaged_setup(), text: True},
    ],
    ids=[
        "markdown",
        "dedupKey",
        "credentialName",
        "title",
        "action name",
        "context markdown",
        "key",
    ],
)
def test_a_request_with_text_the_database_cannot_store_is_refused(space, body, text):
    response = _send(space.client, "/v1/agents/requests/", body(text))

    error = refused(response, "invalid_request_body")
    assert error["retryable"] is False
    assert not AgentRequest.objects.filter(workflow=space.workflow).exists()
    assert not AgentConnection.objects.filter(organisation=space.organisation).exists()


def test_an_allow_with_a_blocked_call_the_database_cannot_store_is_refused(space):
    connection = custom_connection(space)
    grant(space, connection)
    body = {
        "schemaVersion": 1,
        "action": {
            "type": "agent_grant.allow",
            "version": 1,
            "connectionId": str(connection.id),
            "allow": {"match": {"methods": ["GET"], "path": "/v1/*"}},
            "blockedCall": {"method": "GET", "path": "/v1/\ud800"},
        },
    }

    refused(_send(space.client, "/v1/agents/requests/", body), "invalid_request_body")
    assert not AgentRequest.objects.filter(workflow=space.workflow).exists()


def test_a_cancel_with_text_the_database_cannot_store_is_refused(space):
    agent_request = filed(ask(space.client, **_packaged_setup()))

    response = _send(
        space.client,
        f"/v1/agents/requests/{agent_request.id}/cancel/",
        {"workflowId": "\x00"},
    )

    refused(response, "invalid_request_body")
    agent_request.refresh_from_db()
    assert agent_request.status == AgentRequest.PENDING


@pytest.mark.parametrize("endpoint", ["config", "context", "capabilities"])
def test_a_runtime_call_with_text_the_database_cannot_store_is_refused(
    space, endpoint
):
    body = {**space.client.envelope, "harnessLabel": "label \ud800"}

    response = _send(space.client, f"/v1/agents/runtime/{endpoint}/", body)

    refused(response, "invalid_request_body")


def test_a_request_keeps_its_other_control_characters_in_markdown(space):
    agent_request = filed(
        ask(space.client, **_packaged_setup(markdown="one\ttwo\nthree"))
    )

    assert agent_request.markdown == "one\ttwo\nthree"
