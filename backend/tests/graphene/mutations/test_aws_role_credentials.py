"""Saving an AWS assume-role credential: which external ID it may hold, and
when the role is checked with AWS first. STS is mocked: nothing here calls AWS."""

import secrets
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from graphql import GraphQLError

from api.utils.crypto import encrypt_asymmetric, random_key_pair
from api.utils.syncing import auth as credential_values
from api.utils.syncing.aws import auth as aws_auth
from backend.graphene.mutations import syncing as mutations

ORG_ID = "org-1"
ROLE_ARN = "arn:aws:iam::123456789012:role/phase-integration"
OTHER_ROLE_ARN = "arn:aws:iam::123456789012:role/another-role"
REGION = "eu-west-1"
ROLE_FIELDS = ("role_arn", "region", "external_id")


@pytest.fixture(autouse=True)
def server_keypair(monkeypatch):
    """The tests' own server key pair: the test SERVER_SECRET isn't a real one."""
    keypair = random_key_pair()
    for module in (credential_values, aws_auth, mutations):
        monkeypatch.setattr(module, "get_server_keypair", lambda: keypair)
    return keypair


@pytest.fixture
def verify(monkeypatch):
    mock = MagicMock(return_value="assumed-role-arn")
    monkeypatch.setattr(mutations, "verify_assume_role", mock)
    return mock


@pytest.fixture
def enforced(monkeypatch):
    monkeypatch.setattr(mutations, "external_id_is_enforced", lambda: True)


@pytest.fixture
def not_enforced(monkeypatch):
    monkeypatch.setattr(mutations, "external_id_is_enforced", lambda: False)


@pytest.fixture
def seal(server_keypair):
    """Encrypt values to the server, as the Console does before it sends them."""
    public_key, _ = server_keypair
    return lambda values: {
        field: encrypt_asymmetric(value, public_key.hex())
        for field, value in values.items()
    }


def _opened(credentials):
    return credential_values.decrypt_credential_values(credentials, ROLE_FIELDS)


def _save(seal, external_id, role_arn=ROLE_ARN, stored=None, **extra):
    submitted = seal(
        {"role_arn": role_arn, "region": REGION, "external_id": external_id, **extra}
    )
    return mutations.aws_assume_role_credentials(submitted, ORG_ID, stored=stored)


# ---- a new credential -------------------------------------------------------


def test_new_credential_keeps_the_external_id_phase_generated(seal, verify, enforced):
    external_id = aws_auth.generate_external_id(ORG_ID)

    stored = _save(seal, external_id)

    assert _opened(stored) == {
        "role_arn": ROLE_ARN,
        "region": REGION,
        "external_id": external_id,
    }
    verify.assert_called_once_with(ROLE_ARN, external_id, REGION)


@pytest.mark.parametrize(
    "external_id",
    [
        pytest.param("", id="none"),
        pytest.param("customer-chosen-id", id="customer-chosen"),
        pytest.param(secrets.token_hex(32), id="looks-generated"),
    ],
)
@pytest.mark.parametrize("mode", ["enforced", "not_enforced"])
def test_new_credential_cannot_choose_its_external_id(
    request, seal, verify, mode, external_id
):
    request.getfixturevalue(mode)

    with pytest.raises(GraphQLError) as error:
        _save(seal, external_id)

    assert error.value.message == aws_auth.EXTERNAL_ID_NOT_GENERATED_MESSAGE
    verify.assert_not_called()


def test_new_credential_cannot_use_another_organisations_external_id(
    seal, verify, enforced
):
    with pytest.raises(GraphQLError) as error:
        _save(seal, aws_auth.generate_external_id("org-2"))

    assert error.value.message == aws_auth.EXTERNAL_ID_NOT_GENERATED_MESSAGE
    verify.assert_not_called()


@pytest.mark.parametrize(
    "message",
    [
        aws_auth.ROLE_NOT_ASSUMABLE_MESSAGE,
        aws_auth.EXTERNAL_ID_NOT_REQUIRED_MESSAGE,
        aws_auth.ROLE_CHECK_FAILED_MESSAGE,
    ],
)
def test_new_credential_is_refused_when_the_role_fails_its_check(
    seal, verify, enforced, message
):
    verify.side_effect = aws_auth.AssumeRoleError(message)

    with pytest.raises(GraphQLError) as error:
        _save(seal, aws_auth.generate_external_id(ORG_ID))

    assert error.value.message == message


def test_new_credential_is_not_checked_where_the_external_id_is_not_enforced(
    seal, verify, not_enforced
):
    external_id = aws_auth.generate_external_id(ORG_ID)

    stored = _save(seal, external_id)

    assert _opened(stored)["external_id"] == external_id
    verify.assert_not_called()


def test_stored_credential_only_holds_the_role_fields(seal, verify, enforced):
    stored = _save(
        seal,
        aws_auth.generate_external_id(ORG_ID),
        access_key_id="AKIAEXAMPLE",
        anything_else="value",
    )

    assert set(stored) == set(ROLE_FIELDS)


@pytest.mark.parametrize(
    "role_arn",
    ["", "phase-integration", "arn:aws:iam::123456789012:user/someone"],
)
@pytest.mark.parametrize("mode", ["enforced", "not_enforced"])
def test_malformed_role_arn_is_refused(request, seal, verify, mode, role_arn):
    request.getfixturevalue(mode)

    with pytest.raises(GraphQLError) as error:
        _save(seal, aws_auth.generate_external_id(ORG_ID), role_arn=role_arn)

    assert error.value.message == aws_auth.INVALID_ROLE_ARN_MESSAGE
    verify.assert_not_called()


def test_malformed_region_is_refused(seal, verify, enforced):
    submitted = seal(
        {
            "role_arn": ROLE_ARN,
            "region": "eu-west-1.example.com",
            "external_id": aws_auth.generate_external_id(ORG_ID),
        }
    )

    with pytest.raises(GraphQLError, match="Choose an AWS region"):
        mutations.aws_assume_role_credentials(submitted, ORG_ID)

    verify.assert_not_called()


@pytest.mark.parametrize(
    "submitted",
    [{"role_arn": "not-ciphertext"}, ["role_arn"], "role_arn"],
)
def test_unreadable_credentials_are_refused(verify, enforced, submitted):
    with pytest.raises(GraphQLError, match="Could not read these AWS credentials"):
        mutations.aws_assume_role_credentials(submitted, ORG_ID)

    verify.assert_not_called()


# ---- an existing credential -------------------------------------------------


@pytest.fixture
def earlier_credential(seal):
    """One saved before Phase generated external IDs."""
    return lambda external_id="customer-chosen-id": seal(
        {"role_arn": ROLE_ARN, "region": REGION, "external_id": external_id}
    )


@pytest.mark.parametrize("external_id", ["customer-chosen-id", ""])
def test_existing_credential_keeps_its_external_id_when_the_role_is_unchanged(
    seal, verify, enforced, earlier_credential, external_id
):
    stored = _save(seal, external_id, stored=earlier_credential(external_id))

    assert (_opened(stored).get("external_id") or "") == external_id
    verify.assert_not_called()


def test_existing_credential_without_a_region_can_still_be_saved(seal, verify, enforced):
    current = seal({"role_arn": ROLE_ARN, "region": "", "external_id": "customer-chosen-id"})
    submitted = seal({"role_arn": ROLE_ARN, "region": "", "external_id": "customer-chosen-id"})

    stored = mutations.aws_assume_role_credentials(submitted, ORG_ID, stored=current)

    assert _opened(stored) == {
        "role_arn": ROLE_ARN,
        "external_id": "customer-chosen-id",
    }
    verify.assert_not_called()


def test_existing_credential_keeps_its_external_id_when_none_is_sent(
    seal, verify, enforced, earlier_credential
):
    submitted = seal({"role_arn": ROLE_ARN, "region": "us-east-1"})

    stored = mutations.aws_assume_role_credentials(
        submitted, ORG_ID, stored=earlier_credential()
    )

    assert _opened(stored) == {
        "role_arn": ROLE_ARN,
        "region": "us-east-1",
        "external_id": "customer-chosen-id",
    }
    verify.assert_not_called()


@pytest.mark.parametrize("mode", ["enforced", "not_enforced"])
@pytest.mark.parametrize("external_id", ["", "another-chosen-id", secrets.token_hex(32)])
def test_existing_credential_cannot_be_given_a_chosen_external_id(
    request, seal, verify, earlier_credential, mode, external_id
):
    request.getfixturevalue(mode)

    with pytest.raises(GraphQLError) as error:
        _save(seal, external_id, stored=earlier_credential())

    assert error.value.message == aws_auth.EXTERNAL_ID_NOT_GENERATED_MESSAGE
    verify.assert_not_called()


def test_changing_the_role_needs_a_generated_external_id(
    seal, verify, enforced, earlier_credential
):
    with pytest.raises(GraphQLError, match="Generate a new External ID"):
        _save(
            seal,
            "customer-chosen-id",
            role_arn=OTHER_ROLE_ARN,
            stored=earlier_credential(),
        )

    verify.assert_not_called()


def test_changing_the_role_checks_the_new_role(seal, verify, enforced):
    external_id = aws_auth.generate_external_id(ORG_ID)
    current = seal({"role_arn": ROLE_ARN, "region": REGION, "external_id": external_id})

    stored = _save(seal, external_id, role_arn=OTHER_ROLE_ARN, stored=current)

    assert _opened(stored)["role_arn"] == OTHER_ROLE_ARN
    verify.assert_called_once_with(OTHER_ROLE_ARN, external_id, REGION)


def test_changed_role_that_fails_its_check_is_refused(seal, verify, enforced):
    external_id = aws_auth.generate_external_id(ORG_ID)
    current = seal({"role_arn": ROLE_ARN, "region": REGION, "external_id": external_id})
    verify.side_effect = aws_auth.AssumeRoleError(
        aws_auth.EXTERNAL_ID_NOT_REQUIRED_MESSAGE
    )

    with pytest.raises(GraphQLError) as error:
        _save(seal, external_id, role_arn=OTHER_ROLE_ARN, stored=current)

    assert error.value.message == aws_auth.EXTERNAL_ID_NOT_REQUIRED_MESSAGE


def test_a_new_generated_external_id_is_checked_before_it_replaces_the_old_one(
    seal, verify, enforced, earlier_credential
):
    external_id = aws_auth.generate_external_id(ORG_ID)

    stored = _save(seal, external_id, stored=earlier_credential())

    assert _opened(stored)["external_id"] == external_id
    verify.assert_called_once_with(ROLE_ARN, external_id, REGION)


def test_role_change_is_not_checked_where_the_external_id_is_not_enforced(
    seal, verify, not_enforced, earlier_credential
):
    stored = _save(
        seal, "customer-chosen-id", role_arn=OTHER_ROLE_ARN, stored=earlier_credential()
    )

    assert _opened(stored) == {
        "role_arn": OTHER_ROLE_ARN,
        "region": REGION,
        "external_id": "customer-chosen-id",
    }
    verify.assert_not_called()


# ---- the mutations ------------------------------------------------------------


def _info():
    return SimpleNamespace(context=SimpleNamespace(user=SimpleNamespace(userId="user-1")))


@pytest.fixture
def models(monkeypatch):
    org = SimpleNamespace(id=ORG_ID)
    org_model = MagicMock()
    org_model.objects.get.return_value = org
    monkeypatch.setattr(mutations, "Organisation", org_model)

    credential = MagicMock(
        id="cred-1",
        organisation=org,
        organisation_id=ORG_ID,
        provider="aws_assume_role",
        credentials={"role_arn": "stored"},
    )
    credential_model = MagicMock()
    credential_model.objects.get.return_value = credential
    monkeypatch.setattr(mutations, "ProviderCredentials", credential_model)

    permission = MagicMock(return_value=True)
    monkeypatch.setattr(mutations, "user_has_permission", permission)

    to_store = MagicMock(return_value={"role_arn": "to-store"})
    monkeypatch.setattr(mutations, "aws_assume_role_credentials", to_store)

    return SimpleNamespace(
        org=org,
        credential=credential,
        credential_model=credential_model,
        permission=permission,
        to_store=to_store,
    )


def test_create_stores_what_the_server_built(models):
    mutations.CreateProviderCredentials.mutate(
        None,
        _info(),
        org_id=ORG_ID,
        provider="aws_assume_role",
        name="AWS",
        credentials={"role_arn": "submitted"},
    )

    models.to_store.assert_called_once_with({"role_arn": "submitted"}, ORG_ID)
    models.credential_model.objects.create.assert_called_once_with(
        organisation=models.org,
        name="AWS",
        provider="aws_assume_role",
        credentials={"role_arn": "to-store"},
    )


def test_create_refused_by_the_role_check_stores_nothing(models):
    models.to_store.side_effect = GraphQLError(aws_auth.EXTERNAL_ID_NOT_REQUIRED_MESSAGE)

    with pytest.raises(GraphQLError):
        mutations.CreateProviderCredentials.mutate(
            None,
            _info(),
            org_id=ORG_ID,
            provider="aws_assume_role",
            name="AWS",
            credentials={"role_arn": "submitted"},
        )

    models.credential_model.objects.create.assert_not_called()


def test_update_stores_what_the_server_built_from_the_stored_credential(models):
    stored_before = models.credential.credentials

    mutations.UpdateProviderCredentials.mutate(
        None,
        _info(),
        credential_id="cred-1",
        name="AWS",
        credentials={"role_arn": "submitted"},
    )

    models.to_store.assert_called_once_with(
        {"role_arn": "submitted"}, ORG_ID, stored=stored_before
    )
    assert models.credential.credentials == {"role_arn": "to-store"}
    models.credential.save.assert_called_once()


def test_update_refused_by_the_role_check_changes_nothing(models):
    stored_before = models.credential.credentials
    models.to_store.side_effect = GraphQLError(aws_auth.ROLE_NOT_ASSUMABLE_MESSAGE)

    with pytest.raises(GraphQLError):
        mutations.UpdateProviderCredentials.mutate(
            None,
            _info(),
            credential_id="cred-1",
            name="AWS",
            credentials={"role_arn": "submitted"},
        )

    assert models.credential.credentials == stored_before
    models.credential.save.assert_not_called()


def test_other_providers_are_saved_as_before(models):
    mutations.CreateProviderCredentials.mutate(
        None,
        _info(),
        org_id=ORG_ID,
        provider="aws",
        name="AWS keys",
        credentials={"access_key_id": "enc"},
    )

    models.to_store.assert_not_called()
    assert models.credential_model.objects.create.call_args.kwargs["credentials"] == {
        "access_key_id": "enc"
    }


def test_generating_an_external_id_needs_credential_permission(models):
    models.permission.return_value = False

    with pytest.raises(GraphQLError, match="permission to set up Integration Credentials"):
        mutations.GenerateAWSExternalId.mutate(None, _info(), organisation_id=ORG_ID)

    assert {call.args[1] for call in models.permission.call_args_list} == {
        "create",
        "update",
    }
    for call in models.permission.call_args_list:
        assert call.args[2:] == ("IntegrationCredentials", models.org)


def test_generated_external_id_belongs_to_the_organisation(models):
    result = mutations.GenerateAWSExternalId.mutate(
        None, _info(), organisation_id=ORG_ID
    )

    assert aws_auth.is_phase_external_id(result.external_id, ORG_ID)
    assert not aws_auth.is_phase_external_id(result.external_id, "org-2")
