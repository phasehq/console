"""Fields that name an Integration Credential by id hold a member to their
network access policies, as fields that name the organisation do."""

from types import SimpleNamespace

import pytest
from django.test import RequestFactory
from graphql import GraphQLError

from api.models import (
    CustomUser,
    NetworkAccessPolicy,
    Organisation,
    OrganisationMember,
    ProviderCredentials,
    Role,
)
from api.utils.crypto import encrypt_asymmetric, get_server_keypair
from backend.graphene.middleware import IPRestrictedError
from backend.graphene.mutations.syncing import (
    DeleteProviderCredentials,
    UpdateProviderCredentials,
)
from backend.graphene.queries.syncing import resolve_provider_credential


ALLOWED = "203.0.113.7"
OUTSIDE = "198.51.100.7"


@pytest.fixture
def member(db):
    organisation = Organisation.objects.create(
        name="Credential network policy",
        identity_key="00" * 32,
        plan=Organisation.ENTERPRISE_PLAN,
    )
    role = Role.objects.create(
        organisation=organisation,
        name="Integration editor",
        permissions={
            "permissions": {
                "IntegrationCredentials": ["create", "read", "update", "delete"]
            }
        },
    )
    user = CustomUser.objects.create_user(
        username="credential-network", email="credential-network@example.com"
    )
    NetworkAccessPolicy.objects.create(
        name="Office",
        organisation=organisation,
        allowed_ips="203.0.113.0/24",
        is_global=True,
    )
    return OrganisationMember.objects.create(
        organisation=organisation, user=user, role=role
    )


def _info(member, address):
    request = RequestFactory().post("/graphql/", REMOTE_ADDR=address)
    request.user = member.user
    return SimpleNamespace(context=request)


def _encrypt(values):
    public_key, _ = get_server_keypair()
    return {
        key: encrypt_asymmetric(value, public_key.hex())
        for key, value in values.items()
    }


def _credential(member):
    return ProviderCredentials.objects.create(
        organisation=member.organisation,
        provider="aws",
        name="AWS deploy",
        credentials=_encrypt(
            {
                "access_key_id": "AKIAIOSFODNN7EXAMPLE",
                "secret_access_key": "aws-secret",
                "region": "us-east-2",
            }
        ),
    )


def _read(member, credential, address):
    return resolve_provider_credential(
        None, _info(member, address), credential_id=credential.id
    )


def _rename(member, credential, address):
    return UpdateProviderCredentials.mutate(
        None,
        _info(member, address),
        credential_id=credential.id,
        expected_revision=credential.revision,
        name="Renamed",
        credentials=_encrypt(
            {"access_key_id": "AKIAIOSFODNN7EXAMPLE", "region": "us-east-2"}
        ),
    ).credential


def _delete(member, credential, address):
    return DeleteProviderCredentials.mutate(
        None, _info(member, address), credential_id=credential.id
    ).ok


def _refused(error):
    return (
        isinstance(error.value, IPRestrictedError)
        and error.value.extensions["code"] == "IP_RESTRICTED"
    )


@pytest.mark.django_db
def test_reading_updating_and_deleting_a_credential_are_held_to_the_policy(member):
    credential = _credential(member)

    for operation in (_read, _rename, _delete):
        with pytest.raises(GraphQLError) as refused:
            operation(member, credential, OUTSIDE)
        assert _refused(refused), operation.__name__

    credential.refresh_from_db()
    assert credential.name == "AWS deploy"


@pytest.mark.django_db
def test_a_member_inside_the_policy_reads_updates_and_deletes_a_credential(member):
    credential = _credential(member)

    assert _read(member, credential, ALLOWED).name == "AWS deploy"
    credential = _rename(member, credential, ALLOWED)
    assert credential.name == "Renamed"
    assert _delete(member, credential, ALLOWED)
    assert not ProviderCredentials.objects.filter(id=credential.id).exists()


@pytest.mark.django_db
def test_a_free_organisations_credentials_are_not_held_to_a_policy(member):
    Organisation.objects.filter(id=member.organisation_id).update(
        plan=Organisation.FREE_PLAN
    )
    credential = _credential(member)

    assert _read(member, credential, OUTSIDE).name == "AWS deploy"
    assert _rename(member, credential, OUTSIDE).name == "Renamed"
