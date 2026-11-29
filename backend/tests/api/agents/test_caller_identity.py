"""A config names the organisation and the principal it was sent to, so a
client that holds logins for several organisations can keep them apart."""

import pytest

from tests.api.agents.test_runtime_authorization import CLIENT, _client, _runtime


def _call(client, runtime, endpoint="config", run="identity-run-0001"):
    return client.post(
        f"/v1/agents/runtime/{endpoint}/",
        {
            "schemaVersion": 1,
            "workflowId": str(runtime["workflow"].id),
            "run": run,
            "client": CLIENT,
        },
        format="json",
    )


def _expected_principal(runtime, auth_type):
    if auth_type == "Agent":
        return {"type": "agent", "id": str(runtime["agent"].id)}
    return {"type": "user", "id": str(runtime["member"].id)}


def _configs(runtime, auth_type):
    """A start and a refresh: the same call, made twice."""

    client = _client(runtime, auth_type=auth_type)
    responses = [_call(client, runtime), _call(client, runtime)]
    for response in responses:
        assert response.status_code == 200, response.content
    return responses


@pytest.mark.django_db
@pytest.mark.parametrize("auth_type", ["Agent", "User"])
def test_a_config_names_the_organisation_and_principal(auth_type):
    runtime = _runtime(f"identity-{auth_type.lower()}", ["read"])

    for response in _configs(runtime, auth_type):
        body = response.json()
        assert body["schemaVersion"] == 1
        assert body["organisation"] == {"id": str(runtime["organisation"].id)}
        assert body["principal"] == _expected_principal(runtime, auth_type)


@pytest.mark.django_db
def test_an_agent_principal_is_the_agent_not_the_member_who_minted_the_token():
    runtime = _runtime("identity-agent-not-member", ["read"])

    body = _call(_client(runtime), runtime).json()

    assert body["principal"]["id"] == str(runtime["agent"].id)
    assert body["principal"]["id"] != str(runtime["member"].id)


@pytest.mark.django_db
@pytest.mark.parametrize("auth_type", ["Agent", "User"])
def test_a_config_never_names_another_organisation(auth_type):
    first = _runtime(f"identity-a-{auth_type.lower()}", ["read"])
    second = _runtime(f"identity-b-{auth_type.lower()}", ["read"])

    for runtime, other in ((first, second), (second, first)):
        for response in _configs(runtime, auth_type):
            text = response.content.decode()
            body = response.json()
            assert body["organisation"]["id"] == str(runtime["organisation"].id)
            assert str(other["organisation"].id) not in text
            assert str(other["agent"].id) not in text
            assert str(other["member"].id) not in text


@pytest.mark.django_db
def test_other_runtime_responses_do_not_carry_the_identity():
    runtime = _runtime("identity-elsewhere", ["read"])
    client = _client(runtime)

    for endpoint in ("context", "capabilities"):
        body = _call(client, runtime, endpoint).json()
        assert "organisation" not in body, endpoint
        assert "principal" not in body, endpoint
