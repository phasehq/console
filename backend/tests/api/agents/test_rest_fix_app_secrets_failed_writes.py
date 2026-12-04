"""A write to the secrets API that answers an error leaves nothing written:
no secret, tag or folder, no entry in the app's log, and no sync started."""

import pytest
from django.db import connection
from rest_framework.test import APIClient

from api.models import (
    AgentEvent,
    Environment,
    Secret,
    SecretEvent,
    SecretFolder,
    SecretTag,
)
from api.utils.crypto import decrypt_asymmetric
from api.utils.secrets import get_environment_keys

from .app_secrets import (
    app_connection,
    grant_app,
    lab,  # noqa: F401
    put_secret,
    secrets_url,
    token_client,
)


ALLOW_ALL = {"version": 1, "default": "allow", "rules": []}
TOO_LONG = "t" * 65


@pytest.fixture
def writer(lab):
    grant_app(lab, app_connection(lab, [lab.dev], policy=ALLOW_ALL))
    lab.client = token_client(lab)
    lab.url = secrets_url(lab.app, "Development")
    return lab


def _member_client(lab):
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
    return client


def _environment_saves(monkeypatch):
    """How deep in savepoints each save of an environment ran, from here on.
    Saving the environment is what starts its syncs."""

    saves = []
    save = Environment.save

    def counted(self, *args, **kwargs):
        saves.append(len(connection.savepoint_ids))
        return save(self, *args, **kwargs)

    monkeypatch.setattr(Environment, "save", counted)
    return saves


def _stored(secret):
    public_key, private_key = get_environment_keys(secret.environment_id)
    secret.refresh_from_db()
    return (
        secret.version,
        decrypt_asymmetric(secret.value, private_key, public_key),
        sorted(tag.name for tag in secret.tags.all()),
    )


def _nothing_written(lab, updated_at):
    lab.dev.refresh_from_db()
    return (
        not SecretEvent.objects.filter(environment=lab.dev).exists()
        and not SecretTag.objects.filter(organisation=lab.organisation).exists()
        and not SecretFolder.objects.filter(environment=lab.dev).exists()
        and lab.dev.updated_at == updated_at
    )


def _updated_at(lab):
    lab.dev.refresh_from_db()
    return lab.dev.updated_at


# --- A tag name that is too long, found after an earlier entry was written ----


@pytest.mark.django_db
@pytest.mark.parametrize("caller", ["agent", "member"])
def test_an_update_with_a_bad_tag_in_a_later_entry_writes_nothing(
    writer, monkeypatch, caller
):
    first = put_secret(writer.dev, "FIRST", "before")
    second = put_secret(writer.dev, "SECOND", "before")
    client = writer.client if caller == "agent" else _member_client(writer)
    before = _updated_at(writer)
    saves = _environment_saves(monkeypatch)

    response = client.put(
        writer.url,
        {
            "secrets": [
                {"id": str(first.id), "value": "after", "tags": ["fresh"], "path": "/moved"},
                {"id": str(second.id), "value": "after", "tags": [TOO_LONG]},
            ]
        },
        format="json",
    )

    assert response.status_code == 400, response.content
    assert "Tag name exceeds 64 characters" in response.json()["error"]
    assert _stored(first) == (1, "before", [])
    assert _stored(second) == (1, "before", [])
    assert first.path == "/"
    assert _nothing_written(writer, before)
    assert saves == []
    # The call was allowed, and what it wrote would be in the app's log.
    assert not AgentEvent.objects.filter(workflow=writer.workflow).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("caller", ["agent", "member"])
def test_a_create_with_a_bad_tag_in_a_later_entry_creates_nothing(
    writer, monkeypatch, caller
):
    client = writer.client if caller == "agent" else _member_client(writer)
    before = _updated_at(writer)
    saves = _environment_saves(monkeypatch)

    response = client.post(
        writer.url,
        {
            "secrets": [
                {"key": "FIRST", "value": "one", "tags": ["fresh"], "path": "/folder"},
                {"key": "SECOND", "value": "two", "tags": [TOO_LONG]},
            ]
        },
        format="json",
    )

    assert response.status_code == 400, response.content
    assert "Tag name exceeds 64 characters" in response.json()["error"]
    assert not Secret.objects.filter(environment=writer.dev).exists()
    assert _nothing_written(writer, before)
    assert saves == []


# --- An error part-way through the writes --------------------------------------


def _fail_on_tags(monkeypatch):
    def fail(tag_names, org):
        raise RuntimeError("the database went away")

    monkeypatch.setattr("api.views.secrets._resolve_secret_tags", fail)


@pytest.mark.django_db
def test_an_update_that_fails_part_way_writes_nothing(writer, monkeypatch):
    first = put_secret(writer.dev, "FIRST", "before")
    second = put_secret(writer.dev, "SECOND", "before")
    before = _updated_at(writer)
    saves = _environment_saves(monkeypatch)
    _fail_on_tags(monkeypatch)

    response = writer.client.put(
        writer.url,
        {
            "secrets": [
                {"id": str(first.id), "value": "after"},
                {"id": str(second.id), "value": "after", "tags": ["fresh"]},
            ]
        },
        format="json",
    )

    assert response.status_code == 500
    assert _stored(first) == (1, "before", [])
    assert _stored(second) == (1, "before", [])
    assert _nothing_written(writer, before)
    assert saves == []


@pytest.mark.django_db
def test_a_create_that_fails_part_way_creates_nothing(writer, monkeypatch):
    before = _updated_at(writer)
    saves = _environment_saves(monkeypatch)
    _fail_on_tags(monkeypatch)

    response = writer.client.post(
        writer.url,
        {
            "secrets": [
                {"key": "FIRST", "value": "one", "path": "/folder"},
                {"key": "SECOND", "value": "two", "tags": ["fresh"]},
            ]
        },
        format="json",
    )

    assert response.status_code == 500
    assert not Secret.objects.filter(environment=writer.dev).exists()
    assert _nothing_written(writer, before)
    assert saves == []


# --- A value or comment that is not text is answered before any write ---------


@pytest.mark.django_db
@pytest.mark.parametrize("member", ["value", "comment"])
@pytest.mark.parametrize("given", [5, None, ["x"], {"a": "b"}])
def test_an_update_with_a_value_or_comment_that_is_not_text_writes_nothing(
    writer, monkeypatch, member, given
):
    first = put_secret(writer.dev, "FIRST", "before")
    second = put_secret(writer.dev, "SECOND", "before")
    before = _updated_at(writer)
    saves = _environment_saves(monkeypatch)

    response = writer.client.put(
        writer.url,
        {
            "secrets": [
                {"id": str(first.id), "value": "after"},
                {"id": str(second.id), member: given},
            ]
        },
        format="json",
    )

    assert response.status_code == 400, response.content
    assert response.json() == {"error": f"'{member}' must be a string."}
    assert _stored(first) == (1, "before", [])
    assert _stored(second) == (1, "before", [])
    assert _nothing_written(writer, before)
    assert saves == []


@pytest.mark.django_db
@pytest.mark.parametrize("given", [5, None, ["x"]])
def test_a_create_with_a_comment_that_is_not_text_creates_nothing(
    writer, monkeypatch, given
):
    before = _updated_at(writer)
    saves = _environment_saves(monkeypatch)

    response = writer.client.post(
        writer.url,
        {
            "secrets": [
                {"key": "FIRST", "value": "one"},
                {"key": "SECOND", "value": "two", "comment": given},
            ]
        },
        format="json",
    )

    assert response.status_code == 400, response.content
    assert response.json() == {"error": "'comment' must be a string."}
    assert not Secret.objects.filter(environment=writer.dev).exists()
    assert _nothing_written(writer, before)
    assert saves == []


# --- A write that succeeds still writes, logs and starts syncs once -----------


def _logged(lab, event_type):
    events = SecretEvent.objects.filter(environment=lab.dev, event_type=event_type)
    assert {str(event.agent_id) for event in events} == {str(lab.agent.id)}
    return sorted(event.version for event in events)


@pytest.mark.django_db
def test_an_update_that_succeeds_writes_logs_and_saves_the_environment_once(
    writer, monkeypatch
):
    first = put_secret(writer.dev, "FIRST", "before")
    second = put_secret(writer.dev, "SECOND", "before")
    before = _updated_at(writer)
    outside = len(connection.savepoint_ids)
    saves = _environment_saves(monkeypatch)

    response = writer.client.put(
        writer.url,
        {
            "secrets": [
                {"id": str(first.id), "value": "after", "comment": "why"},
                {"id": str(second.id), "value": "after", "tags": ["fresh", "kept"]},
            ]
        },
        format="json",
    )

    assert response.status_code == 200, response.content
    assert _stored(first) == (2, "after", [])
    assert _stored(second) == (2, "after", ["fresh", "kept"])
    assert _logged(writer, SecretEvent.UPDATE) == [2, 2]
    # Once, and after the writes were committed: a sync job must find them.
    assert saves == [outside]
    assert _updated_at(writer) > before


@pytest.mark.django_db
def test_a_create_that_succeeds_writes_logs_and_saves_the_environment_once(
    writer, monkeypatch
):
    before = _updated_at(writer)
    outside = len(connection.savepoint_ids)
    saves = _environment_saves(monkeypatch)

    response = writer.client.post(
        writer.url,
        {
            "secrets": [
                {"key": "FIRST", "value": "one", "comment": "why", "path": "/folder"},
                {"key": "SECOND", "value": "two", "tags": ["fresh"]},
            ]
        },
        format="json",
    )

    assert response.status_code == 200, response.content
    created = Secret.objects.filter(environment=writer.dev).order_by("path")
    assert [_stored(secret) for secret in created] == [
        (1, "two", ["fresh"]),
        (1, "one", []),
    ]
    assert [secret.path for secret in created] == ["/", "/folder"]
    assert _logged(writer, SecretEvent.CREATE) == [1, 1]
    assert saves == [outside]
    assert _updated_at(writer) > before
