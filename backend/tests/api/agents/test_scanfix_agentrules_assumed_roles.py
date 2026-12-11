"""AWS keys assumed for an AWS role credential are released only when the
credential is still at the revision they were assumed for. The AWS call is
replaced before anything can reach it, and makes its change by hand."""

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import AgentConnection, UserToken
from api.utils import agent_credentials
from api.utils.agent_config import get_config_registry
from api.utils.agent_credentials import (
    CredentialResolutionError,
    resolve_agent_credential,
)
from api.utils.agents import mint_agent_token
from api.views.agents.base import AgentCaller

from .custom_connections import (
    fetch_config,
    grant,
    provider_credential,
    use_test_server_keypair,
    workspace,
)


OLD_ROLE = "arn:aws:iam::123456789012:role/phase-agent-old"
NEW_ROLE = "arn:aws:iam::123456789012:role/phase-agent-new"


@pytest.fixture(autouse=True)
def server_keypair(monkeypatch):
    use_test_server_keypair(monkeypatch)


@pytest.fixture(autouse=True)
def no_cached_roles():
    agent_credentials._ASSUMED_ROLES.clear()
    yield
    agent_credentials._ASSUMED_ROLES.clear()


@pytest.fixture
def role(db):
    space = workspace("agentrules-assumed-roles")
    space.credential = provider_credential(
        space,
        "aws_assume_role",
        {"role_arn": OLD_ROLE, "region": "eu-west-1"},
        name="AWS deploy role",
    )
    connection = AgentConnection.objects.create(
        organisation=space.organisation,
        name="AWS role",
        service_type="aws",
        config=get_config_registry().validate_service_config("aws", {}),
        authentication=space.credential,
        state=AgentConnection.ACTIVE,
        created_by=space.member,
        updated_by=space.member,
    )
    space.grant = grant(space, connection)
    space.caller = _caller(space, member=space.member)
    return space


def _caller(space, *, member=None, token=None):
    return AgentCaller(
        organisation=space.organisation,
        workflow=space.workflow,
        agent_token=token,
        member=member,
        client={"features": ["provider_rules"], "injectionActions": ["aws_sigv4"]},
    )


def _assumed_keys(role_arn):
    return {
        "AccessKeyId": "ASIA" + "O" * 16,
        "SecretAccessKey": f"session-secret-for-{role_arn.rsplit('/', 1)[-1]}",
        "SessionToken": "session-token",
        "Expiration": timezone.now() + timedelta(hours=1),
    }


def test_keys_assumed_while_the_credential_changed_are_not_released(role, monkeypatch):
    assumed = []

    def assume_while_the_role_changes(role_arn, region=None, external_id=None, **options):
        assumed.append(role_arn)
        # A member's edit commits while AWS answers, as a credential update does.
        row = type(role.credential).objects.get(pk=role.credential.pk)
        row.credentials = provider_credential(
            role, "aws_assume_role", {"role_arn": NEW_ROLE, "region": "eu-west-1"}
        ).credentials
        row.save()
        return _assumed_keys(role_arn)

    # Installed before anything below can reach AWS.
    monkeypatch.setattr(
        "api.utils.syncing.aws.auth.assume_aws_role", assume_while_the_role_changes
    )

    with pytest.raises(CredentialResolutionError, match="changed while its role"):
        resolve_agent_credential(role.credential, role.caller, grant=role.grant)
    assert assumed == [OLD_ROLE]


def test_keys_assumed_for_an_unchanged_credential_are_released(role, monkeypatch):
    monkeypatch.setattr(
        "api.utils.syncing.aws.auth.assume_aws_role",
        lambda role_arn, region=None, external_id=None, **options: _assumed_keys(
            role_arn
        ),
    )

    resolved = resolve_agent_credential(role.credential, role.caller, grant=role.grant)

    assert resolved.material["secret_access_key"] == "session-secret-for-phase-agent-old"
    assert resolved.generation == str(role.credential.revision)


def _recording_aws(monkeypatch):
    """Stand in for AWS and keep the name each set of keys was asked under."""

    names = []

    def assume(role_arn, region=None, external_id=None, **options):
        names.append(options["role_session_name"])
        return _assumed_keys(role_arn)

    monkeypatch.setattr("api.utils.syncing.aws.auth.assume_aws_role", assume)
    return names


def _token(space, name):
    token, _, _ = mint_agent_token(
        agent=space.agent, workflow=space.workflow, name=name, created_by=space.member
    )
    return token


def test_assumed_keys_are_named_after_the_caller_and_reused_by_it(role, monkeypatch):
    """The caller is the member for a person's login, or the Agent token:
    every call it makes is given the same keys until they are close to
    expiry, however many proxies it has started."""

    names = _recording_aws(monkeypatch)
    token = _token(role, "first")
    as_member = _caller(role, member=role.member)
    as_token = _caller(role, token=token)

    for caller in (as_member, as_member, as_token, as_token, _caller(role, token=token)):
        resolve_agent_credential(role.credential, caller, grant=role.grant)

    assert names == [f"phase-agent-{role.member.id}", f"phase-agent-{token.id}"]


def test_another_token_of_the_same_workflow_is_given_keys_of_its_own(
    role, monkeypatch
):
    names = _recording_aws(monkeypatch)
    first, second = _token(role, "first"), _token(role, "second")

    for token in (first, second):
        resolve_agent_credential(
            role.credential, _caller(role, token=token), grant=role.grant
        )

    assert names == [f"phase-agent-{first.id}", f"phase-agent-{second.id}"]


def test_keys_are_assumed_again_for_a_changed_credential(role, monkeypatch):
    names = _recording_aws(monkeypatch)
    resolve_agent_credential(role.credential, role.caller, grant=role.grant)

    row = type(role.credential).objects.get(pk=role.credential.pk)
    row.credentials = provider_credential(
        role, "aws_assume_role", {"role_arn": NEW_ROLE, "region": "eu-west-1"}
    ).credentials
    row.save()
    resolved = resolve_agent_credential(row, role.caller, grant=role.grant)

    assert len(names) == 2
    assert resolved.material["secret_access_key"] == "session-secret-for-phase-agent-new"


@pytest.mark.parametrize(
    "caller_id",
    ["3f0c2c1e-6f0b-4c53-9a53-0d1c1c5a2f10", "x" * 200, "odd id/with:chars and spaces"],
)
def test_the_name_given_to_aws_stays_within_what_aws_accepts(caller_id):
    """Two to 64 characters of letters, digits and ``_+=,.@-``."""

    import re
    from types import SimpleNamespace

    name = agent_credentials._role_session_name(SimpleNamespace(id=caller_id))

    assert re.fullmatch(r"[\w+=,.@-]{2,64}", name), name
    assert name.startswith("phase-agent-")


# How long the keys last, beside when the grant ends


def _timed_aws(monkeypatch):
    """Stand in for AWS: keys last as long as asked, an hour unasked."""

    asked = []

    def assume(role_arn, region=None, external_id=None, **options):
        seconds = options.get("duration_seconds")
        asked.append(seconds)
        return {
            **_assumed_keys(role_arn),
            "Expiration": timezone.now() + timedelta(seconds=seconds or 3600),
        }

    monkeypatch.setattr("api.utils.syncing.aws.auth.assume_aws_role", assume)
    return asked


def _end_grant_in(role, **left):
    role.grant.expires_at = timezone.now() + timedelta(**left)
    role.grant.save(update_fields=["expires_at"])


def _resolve(role):
    return resolve_agent_credential(role.credential, role.caller, grant=role.grant)


def test_a_grant_with_no_end_is_left_to_awss_hour(role, monkeypatch):
    asked = _timed_aws(monkeypatch)

    _resolve(role)

    assert asked == [None]


def test_keys_for_a_grant_that_ends_within_the_hour_end_with_it(role, monkeypatch):
    asked = _timed_aws(monkeypatch)
    _end_grant_in(role, minutes=40)

    resolved = _resolve(role)

    [seconds] = asked
    assert 40 * 60 - 5 <= seconds <= 40 * 60
    assert resolved.expires_at <= role.grant.expires_at + timedelta(seconds=1)


def test_keys_last_no_longer_than_an_hour_whenever_the_grant_ends(role, monkeypatch):
    asked = _timed_aws(monkeypatch)
    _end_grant_in(role, days=7)

    _resolve(role)

    assert asked == [3600]


def test_aws_issues_no_keys_shorter_than_fifteen_minutes(role, monkeypatch):
    asked = _timed_aws(monkeypatch)
    _end_grant_in(role, minutes=5)

    _resolve(role)

    assert asked == [900]


def test_keys_that_last_to_the_grants_end_are_not_renewed(role, monkeypatch):
    asked = _timed_aws(monkeypatch)
    _end_grant_in(role, minutes=20)
    first = _resolve(role)

    # Inside the last ten minutes, where keys for a longer grant are renewed.
    [cached] = agent_credentials._ASSUMED_ROLES.values()
    cached["Expiration"] = role.grant.expires_at
    late = role.grant.expires_at - timedelta(minutes=2)
    monkeypatch.setattr(timezone, "now", lambda: late)
    again = _resolve(role)

    assert len(asked) == 1
    assert again.material == first.material


def test_a_grant_whose_end_moved_is_given_new_keys(role, monkeypatch):
    asked = _timed_aws(monkeypatch)
    _resolve(role)

    # A member shortens the grant: the hour-long keys are not handed out again.
    _end_grant_in(role, minutes=30)
    resolved = _resolve(role)

    assert len(asked) == 2 and asked[0] is None
    assert 30 * 60 - 5 <= asked[1] <= 30 * 60
    assert resolved.expires_at <= role.grant.expires_at + timedelta(seconds=1)


# How long the keys last, beside when the caller's token ends


def _token_ending_in(space, **left):
    token, _, _ = mint_agent_token(
        agent=space.agent,
        workflow=space.workflow,
        name="ending",
        expires_at=timezone.now() + timedelta(**left),
        created_by=space.member,
    )
    return token


def test_keys_for_a_token_that_ends_within_the_hour_end_with_it(role, monkeypatch):
    asked = _timed_aws(monkeypatch)
    token = _token_ending_in(role, minutes=20)

    resolved = resolve_agent_credential(
        role.credential, _caller(role, token=token), grant=role.grant
    )

    [seconds] = asked
    assert 20 * 60 - 5 <= seconds <= 20 * 60
    assert resolved.expires_at <= token.expires_at + timedelta(seconds=1)


@pytest.mark.parametrize("grant_minutes, token_minutes", [(30, 50), (50, 20)])
def test_keys_end_with_the_token_or_the_grant_whichever_ends_first(
    role, monkeypatch, grant_minutes, token_minutes
):
    asked = _timed_aws(monkeypatch)
    _end_grant_in(role, minutes=grant_minutes)
    token = _token_ending_in(role, minutes=token_minutes)

    resolve_agent_credential(role.credential, _caller(role, token=token), grant=role.grant)

    [seconds] = asked
    first = min(grant_minutes, token_minutes) * 60
    assert first - 5 <= seconds <= first


def test_keys_that_last_to_the_tokens_end_are_not_renewed(role, monkeypatch):
    asked = _timed_aws(monkeypatch)
    token = _token_ending_in(role, minutes=20)
    caller = _caller(role, token=token)
    first = resolve_agent_credential(role.credential, caller, grant=role.grant)

    # Inside the last ten minutes, where keys for a longer-lived token are renewed.
    [cached] = agent_credentials._ASSUMED_ROLES.values()
    cached["Expiration"] = token.expires_at
    late = token.expires_at - timedelta(minutes=2)
    monkeypatch.setattr(timezone, "now", lambda: late)
    again = resolve_agent_credential(role.credential, caller, grant=role.grant)

    assert len(asked) == 1
    assert again.material == first.material


def test_keys_for_a_token_with_no_end_follow_the_grant_alone(role, monkeypatch):
    asked = _timed_aws(monkeypatch)
    caller = _caller(role, token=_token(role, "open-ended"))

    resolve_agent_credential(role.credential, caller, grant=role.grant)
    _end_grant_in(role, minutes=40)
    resolve_agent_credential(role.credential, caller, grant=role.grant)

    assert len(asked) == 2 and asked[0] is None
    assert 40 * 60 - 5 <= asked[1] <= 40 * 60


def test_keys_released_to_a_persons_login_end_with_its_token(role, monkeypatch):
    asked = _timed_aws(monkeypatch)
    login = UserToken.objects.create(
        user=role.member,
        name="cli",
        identity_key="",
        token="0" * 64,
        wrapped_key_share="",
        expires_at=timezone.now() + timedelta(minutes=20),
    )
    client = APIClient()
    client.force_authenticate(
        user=role.member.user,
        token={
            "auth_type": "User",
            "org_member": role.member,
            "user_token": login,
            "service_account": None,
            "agent": None,
            "agent_token": None,
            "workflow": None,
            "organisation": role.organisation,
            "org_only": True,
        },
    )

    fetch_config(client, role.workflow)

    [seconds] = asked
    assert 20 * 60 - 5 <= seconds <= 20 * 60
