"""Every Connection value the runtime config releases is recorded in the
Agent's activity log, without the value."""

from datetime import timedelta
import json

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import AgentConnectionKeyCopy, AgentEvent, UserToken
from api.utils.agent_connection_values import write_custom_connection_value

from ..custom_connections import (
    ACTIONS,
    SECRETS,
    agent_client,
    custom_connection,
    definition,
    fetch_config,
    grant,
    live_packaged_connection,
    post_events,
    runtime_post,
    seal,
    use_test_server_keypair,
    workspace,
)


GITHUB_TOKEN = "live-github-token"


@pytest.fixture(autouse=True)
def server_keypair(monkeypatch):
    use_test_server_keypair(monkeypatch)


@pytest.fixture
def space(db):
    space = workspace("releases")
    role = space.member.role
    role.permissions["permissions"]["IntegrationCredentials"] = ACTIONS
    role.save()
    space.custom = custom_connection(space)
    space.custom_grant = grant(space, space.custom)
    space.github = live_packaged_connection(
        space, "github", {"access_token": GITHUB_TOKEN}, name="GitHub"
    )
    space.github_grant = grant(space, space.github)
    return space


def _login(space):
    """A client signed in with a member's personal token."""

    token = UserToken.objects.create(
        user=space.member,
        name="cli",
        identity_key="",
        token="0" * 64,
        wrapped_key_share="",
        expires_at=timezone.now() + timedelta(days=1),
    )
    client = APIClient()
    client.force_authenticate(
        user=space.member.user,
        token={
            "auth_type": "User",
            "org_member": space.member,
            "user_token": token,
            "service_account": None,
            "agent": None,
            "agent_token": None,
            "workflow": None,
            "organisation": space.organisation,
            "org_only": True,
        },
    )
    client.user_token = token
    return client


def _releases(space):
    return AgentEvent.objects.filter(
        workflow=space.workflow, event_type="credential_release"
    )


def _by_connection(space):
    return {str(event.connection_id): event for event in _releases(space)}


def test_each_connection_released_to_a_members_login_is_recorded(space):
    client = _login(space)

    payload = fetch_config(client, space.workflow)

    assert {connection["connectionId"] for connection in payload["connections"]} == {
        str(space.custom.id),
        str(space.github.id),
    }
    events = _by_connection(space)
    assert set(events) == {str(space.custom.id), str(space.github.id)}
    for connection, grant_row, provider in (
        (space.custom, space.custom_grant, "http"),
        (space.github, space.github_grant, "github"),
    ):
        event = events[str(connection.id)]
        assert event.event_id.startswith("console-release-")
        assert str(event.agent_id) == str(space.agent.id)
        assert event.provider == provider
        assert event.proxy_decision == AgentEvent.ALLOW
        assert event.outcome == "released"
        assert event.run == ""
        assert event.detail == {
            "principal_type": "member",
            "principal_id": str(space.member.id),
            "user_token_id": str(client.user_token.id),
            "lane": "plain",
            "grant_id": str(grant_row.id),
            "material_generation": event.detail["material_generation"],
            "run": client.envelope["run"],
            "ip_address": "127.0.0.1",
        }
    assert events[str(space.custom.id)].detail["material_generation"] == "1.1"
    # The row says who received the value, never the value itself.
    stored = json.dumps(
        [
            {
                field.name: str(getattr(event, field.attname))
                for field in AgentEvent._meta.fields
            }
            for event in _releases(space)
        ]
    )
    for secret in (*SECRETS.values(), GITHUB_TOKEN):
        assert secret not in stored


def test_a_run_records_a_release_once_per_value(space):
    client = _login(space)
    fetch_config(client, space.workflow)
    github = _by_connection(space)[str(space.github.id)].detail["material_generation"]

    runtime_post(client, refresh=True)
    runtime_post(client, refresh=True)
    assert _releases(space).count() == 2

    space.custom.refresh_from_db()
    write_custom_connection_value(
        space.custom,
        seal(
            definition(),
            space.custom.encryption_public_key,
            fields={"token": "second-token", "password": "second-password"},
        ),
        space.member,
    )
    runtime_post(client, refresh=True)

    # Only the Connection whose value changed is recorded again.
    assert sorted(
        (str(event.connection_id), event.detail["material_generation"])
        for event in _releases(space)
    ) == sorted(
        [
            (str(space.custom.id), "1.1"),
            (str(space.custom.id), "1.2"),
            (str(space.github.id), github),
        ]
    )

    # Another proxy start is recorded again.
    fetch_config(client, space.workflow)
    assert _releases(space).count() == 5


def test_a_value_released_still_sealed_names_the_agent_token(space):
    client, _ = agent_client(space)

    fetch_config(client, space.workflow)

    event = _by_connection(space)[str(space.custom.id)]
    assert event.detail["principal_type"] == "agent_token"
    assert event.detail["principal_id"] == str(client.agent_token.id)
    assert event.detail["lane"] == "sealed"
    assert "user_token_id" not in event.detail


def test_a_connection_that_releases_nothing_is_not_recorded(space):
    type(space.custom).objects.filter(pk=space.custom.pk).update(sealed_value="")

    payload = fetch_config(_login(space), space.workflow)

    custom = next(
        connection
        for connection in payload["connections"]
        if connection["connectionId"] == str(space.custom.id)
    )
    assert custom["authorization"]["state"] == "denied"
    assert set(_by_connection(space)) == {str(space.github.id)}


def test_a_value_that_could_not_be_released_is_not_recorded(space):
    space.custom.key_copies.filter(
        reader_type=AgentConnectionKeyCopy.SERVER
    ).delete()

    response = fetch_config(_login(space), space.workflow, expect=400)

    assert response["error"]["code"] == "credential_resolution_failed"
    assert not _releases(space).exists()
    assert AgentEvent.objects.filter(
        workflow=space.workflow, event_type="credential_resolution_error"
    ).exists()


def test_no_value_is_sent_when_its_release_cannot_be_recorded(space, monkeypatch):
    def refuse(*args, **kwargs):
        raise RuntimeError("the activity log is unavailable")

    monkeypatch.setattr(AgentEvent.objects, "bulk_create", refuse)

    response = fetch_config(_login(space), space.workflow, expect=500)

    assert response["error"]["code"] == "agent_runtime_error"
    for secret in (*SECRETS.values(), GITHUB_TOKEN):
        assert secret not in json.dumps(response)


def _proxy_event(**overrides):
    return {
        "eventId": "event-0001",
        "createdAt": "2026-11-13T10:00:00.000000Z",
        "eventType": "request",
        "protocol": "http",
        "method": "GET",
        "host": "api.example.com",
        "port": 443,
        "path": "/v1/items",
        "provider": "http",
        "statusCode": 200,
        "proxyDecision": "allow",
        "outcome": "success",
        **overrides,
    }


@pytest.mark.parametrize(
    "overrides,field",
    [
        ({"eventType": "credential_release"}, "event_type"),
        ({"eventId": "console-release-0001"}, "event_id"),
    ],
)
def test_a_proxy_cannot_report_a_release(space, overrides, field):
    client = _login(space)
    fetch_config(client, space.workflow)

    response = post_events(client, [_proxy_event(**overrides)])

    assert response.status_code == 400, response.content
    assert response.json()["error"]["details"]["field"] == field
    assert post_events(client, [_proxy_event()]).status_code == 202
