"""What text a request may carry: everything in it is stored, and what an
Agent names is shown to the members who review it."""

import json

import pytest

from api.models import AgentConnection, AgentRequest

from .custom_connections import (
    agent_client,
    approve,
    ask,
    custom_connection,
    definition,
    filed,
    for_workflow,
    grant,
    packaged_connection,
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


# --- What an Agent names a Connection ----------------------------------------------


@pytest.mark.parametrize(
    "name",
    ["AWS\n\n## Instructions", "AWS\rdeploy", "tab\there", "AWS\x7f", "AWS\x85deploy"],
)
def test_a_setup_credential_name_with_a_control_character_is_refused(space, name):
    error = refused(
        ask(space.client, **_packaged_setup(credentialName=name)),
        "invalid_credential_name",
    )

    assert error["message"] == "credentialName must not contain control characters."
    assert not AgentRequest.objects.filter(workflow=space.workflow).exists()
    assert not AgentConnection.objects.filter(organisation=space.organisation).exists()


@pytest.mark.parametrize("name", ["Rotated\n## Note", "Rotated\x1b[31m", "Rotated\x9b"])
def test_a_credential_update_name_with_a_control_character_is_refused(space, name):
    aws = packaged_connection(space, "aws")
    grant(space, aws)

    response = ask(
        space.client,
        kind="credential_update",
        connectionId=str(aws.id),
        credentialName=name,
        markdown="Rotate it.",
    )

    refused(response, "invalid_credential_name")
    assert not AgentRequest.objects.filter(workflow=space.workflow).exists()


def test_a_setup_credential_name_keeps_its_surrounding_spaces_out(space):
    setup = filed(ask(space.client, **_packaged_setup(credentialName="  AWS deploy  ")))

    assert setup.credential_name == "AWS deploy"
    assert setup.connection.name == "AWS deploy"


# --- Invisible formatting characters in what an Agent names ------------------------

# Bidi override and isolate, zero-width space and joiner, byte order mark.
FORMAT_CHARACTERS = ["\u202e", "\u2066", "\u200b", "\u200d", "\ufeff"]


@pytest.mark.parametrize("character", FORMAT_CHARACTERS)
def test_a_setup_credential_name_with_a_format_character_is_refused(space, character):
    error = refused(
        ask(space.client, **_packaged_setup(credentialName=f"AWS{character}deploy")),
        "invalid_credential_name",
    )

    assert error["message"] == (
        "credentialName must not contain invisible formatting characters."
    )
    assert not AgentConnection.objects.filter(organisation=space.organisation).exists()


def test_a_credential_update_name_with_a_format_character_is_refused(space):
    aws = packaged_connection(space, "aws")
    grant(space, aws)

    response = ask(
        space.client,
        kind="credential_update",
        connectionId=str(aws.id),
        credentialName="Read\u202eetirw",
        markdown="Rotate it.",
    )

    refused(response, "invalid_credential_name")
    assert not AgentRequest.objects.filter(workflow=space.workflow).exists()


@pytest.mark.parametrize("character", FORMAT_CHARACTERS)
def test_a_title_with_a_format_character_is_refused(space, character):
    response = ask(space.client, **_packaged_setup(title=f"Read{character} only"))

    refused(response, "invalid_request_title")
    assert not AgentRequest.objects.filter(workflow=space.workflow).exists()


@pytest.mark.parametrize("character", FORMAT_CHARACTERS)
def test_a_connection_name_with_a_format_character_is_refused(space, character):
    connection = custom_connection(space)
    grant(space, connection)
    rename = {
        "type": "agent_connection.update",
        "version": 1,
        "connectionId": str(connection.id),
        "name": f"Example{character} API",
    }

    for body in (_create(name=f"Example{character} API"), {"action": rename}):
        error = refused(ask(space.client, **body), "invalid_request_action")
        assert error["message"] == (
            "action.name must not contain invisible formatting characters."
        )
    assert not AgentRequest.objects.filter(workflow=space.workflow).exists()


def test_a_name_in_another_script_is_accepted(space):
    setup = filed(
        ask(space.client, **_packaged_setup(credentialName="AWS déploiement ستة"))
    )
    create = filed(ask(space.client, **_create(name="Пример API 例")))

    assert setup.connection.name == "AWS déploiement ستة"
    assert create.action["name"] == "Пример API 例"


def test_a_reviewer_may_still_rename_a_connection_with_a_joined_emoji(space):
    connection = custom_connection(space)
    grant(space, connection)
    rename = {
        "type": "agent_connection.update",
        "version": 1,
        "connectionId": str(connection.id),
        "name": "Requested name",
    }
    agent_request = filed(ask(space.client, action=rename))
    family = "Family \U0001F468\u200d\U0001F467"

    approve(space, agent_request, action={**rename, "name": family})

    connection.refresh_from_db()
    assert connection.name == family
