"""AWS keys assumed for an AWS role credential are released only when the
credential is still at the revision they were assumed for. The AWS call is
replaced before anything can reach it, and makes its change by hand."""

from datetime import timedelta

import pytest
from django.utils import timezone

from api.models import AgentConnection
from api.utils import agent_credentials
from api.utils.agent_config import get_config_registry
from api.utils.agent_credentials import (
    CredentialResolutionError,
    resolve_agent_credential,
)
from api.utils.agents import mint_agent_token
from api.views.agents.base import AgentCaller

from .custom_connections import (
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
