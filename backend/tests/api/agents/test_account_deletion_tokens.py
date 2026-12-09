"""A member who deletes their account leaves their Agent tokens behind:
retired, with no creator, and still named in the secret log."""

from unittest.mock import patch

import pytest
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIClient, APIRequestFactory

from api.auth import SecretsAPIAuthentication
from api.models import (
    AgentEvent,
    AgentToken,
    AuditEvent,
    CustomUser,
    SecretEvent,
)
from backend.graphene.agents.mutations import MintAgentTokenMutation
from backend.graphene.mutations.account import DeleteAccountMutation

from .app_secrets import (
    app_connection,
    grant_app,
    lab,  # noqa: F401
    put_secret,
    secrets_url,
)
from .custom_connections import generation, graphql, info


SECRET_LOGS = """query($app: ID!, $env: ID!) {
    secretLogs(appId: $app, environmentId: $env) {
        logs { eventType actorDeleted agent { id workflow { id } token { id name } } }
    }
}"""


def _mint(lab, name):
    minted = MintAgentTokenMutation.mutate(
        None,
        info(lab.member),
        agent_id=lab.agent.id,
        workflow_id=lab.workflow.id,
        name=name,
    ).minted
    authorization = f"Bearer Agent {minted.full_token.split(':')[2]}"
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=authorization)
    return minted.token, client, authorization


def _activity(lab, token):
    return AgentEvent.objects.create(
        event_id=f"console-release-{token.id}",
        organisation=lab.organisation,
        agent=lab.agent,
        workflow=lab.workflow,
        proxy_created_at=timezone.now(),
        event_type="credential_release",
        protocol="https",
        host="",
        provider="custom",
        proxy_decision=AgentEvent.ALLOW,
        detail={"principal_type": "agent_token", "principal_id": str(token.id)},
    )


def _delete_account(member):
    with patch(
        "backend.graphene.mutations.account.require_fresh_session_graphql"
    ), patch("backend.graphene.mutations.account.logout"):
        return DeleteAccountMutation.mutate(None, info(member))


def _rows(queryset):
    fields = [field.attname for field in queryset.model._meta.concrete_fields]
    return {row["pk"]: row for row in queryset.values("pk", *fields)}


@pytest.mark.django_db
def test_deleting_an_account_keeps_its_agent_tokens_retired_and_named_in_the_secret_log(
    lab,
):
    put_secret(lab.dev, "DATABASE_URL", "postgres://dev")
    grant_app(lab, app_connection(lab, [lab.dev]))
    token, client, _ = _mint(lab, "deploy")
    url = secrets_url(lab.app, "Development")
    assert client.get(url).status_code == 200
    event = SecretEvent.objects.get(environment=lab.dev, agent_token=token)
    _activity(lab, token)
    activity = _rows(AgentEvent.objects.filter(agent=lab.agent))
    audit = _rows(AuditEvent.objects.filter(actor_id=str(lab.member.id)))
    assert any(
        row["resource_metadata"].get("token_id") == str(token.id)
        for row in audit.values()
    )
    before = generation(lab.workflow)
    user_id = lab.member.user_id

    assert _delete_account(lab.member).ok is True

    assert not CustomUser.objects.filter(pk=user_id).exists()
    kept = AgentToken.objects.get(pk=token.pk)
    assert kept.deleted_at is not None
    assert kept.wrapped_key_share == ""
    assert kept.created_by_id is None
    assert generation(lab.workflow) > before
    event.refresh_from_db()
    assert str(event.agent_token_id) == str(token.id)
    logs = graphql(
        lab,
        SECRET_LOGS,
        member=lab.approver,
        app=str(lab.app.id),
        env=str(lab.dev.id),
    )
    assert logs.errors is None, logs.errors
    [log] = logs.data["secretLogs"]["logs"]
    assert log["actorDeleted"] is False
    assert log["agent"]["token"] == {"id": str(token.id), "name": "deploy"}
    assert client.get(url).status_code == 401
    assert _rows(AgentEvent.objects.filter(agent=lab.agent)) == activity
    assert _rows(AuditEvent.objects.filter(pk__in=audit)) == audit


@pytest.mark.django_db
def test_deleting_an_account_keeps_the_tokens_of_a_membership_removed_earlier(lab):
    token, _, _ = _mint(lab, "old laptop")
    lab.member.delete()

    assert _delete_account(lab.member).ok is True

    kept = AgentToken.objects.get(pk=token.pk)
    assert kept.deleted_at is not None
    assert kept.created_by_id is None


@pytest.mark.django_db
def test_a_token_without_a_creator_never_authenticates(lab):
    put_secret(lab.dev, "DATABASE_URL", "postgres://dev")
    grant_app(lab, app_connection(lab, [lab.dev]))
    token, client, authorization = _mint(lab, "laptop")
    url = secrets_url(lab.app, "Development")
    assert client.get(url).status_code == 200

    AgentToken.objects.filter(pk=token.pk).update(created_by=None)

    response = client.get(url)
    assert response.status_code == 401, response.content
    assert response.json()["code"] == "invalid_token"
    # Still live and found by its digest: the missing creator alone refuses it.
    assert AgentToken.objects.get(pk=token.pk).deleted_at is None
    request = APIRequestFactory().get(url, HTTP_AUTHORIZATION=authorization)
    with pytest.raises(AuthenticationFailed, match="Agent token is no longer active"):
        SecretsAPIAuthentication().authenticate(request)
