"""ActivateLicenseMutation: who may activate a pasted license key, and which
keys are refused before anything is stored."""

from datetime import date
from unittest.mock import MagicMock, patch

import pytest
from graphql import GraphQLError

from ee.licensing.graphene import mutations
from ee.licensing.graphene.mutations import ActivateLicenseMutation
from ee.licensing.utils import LicenseActivationError

LICENSE_KEY = "phase_license:v1:abc:def"


@pytest.fixture
def deps(settings):
    settings.APP_HOST = "self"

    class DoesNotExist(Exception):
        pass

    with patch.object(mutations, "Organisation") as organisation, patch.object(
        mutations, "user_has_permission", return_value=True
    ) as user_has_permission, patch.object(
        mutations, "verify_license"
    ) as verify_license, patch.object(
        mutations, "activate_license_for_organisation"
    ) as activate:
        organisation.DoesNotExist = DoesNotExist
        verify_license.return_value = (True, MagicMock(expires_at=date(2099, 1, 1)))
        yield MagicMock(
            Organisation=organisation,
            user_has_permission=user_has_permission,
            verify_license=verify_license,
            activate=activate,
        )


def _mutate(license_key=LICENSE_KEY):
    return ActivateLicenseMutation.mutate(
        None, MagicMock(), organisation_id="org-1", license=license_key
    )


def test_activates_the_license_for_the_organisation(deps):
    org = deps.Organisation.objects.get.return_value
    phase_license = deps.verify_license.return_value[1]

    result = _mutate()

    deps.Organisation.objects.get.assert_called_once_with(id="org-1")
    deps.verify_license.assert_called_once_with(LICENSE_KEY)
    deps.activate.assert_called_once_with(phase_license, org)
    assert result.license is deps.activate.return_value


def test_requires_permission_to_update_billing(deps):
    deps.user_has_permission.return_value = False

    with pytest.raises(GraphQLError, match="permission to update Billing"):
        _mutate()

    assert deps.user_has_permission.call_args.args[1:] == (
        "update",
        "Billing",
        deps.Organisation.objects.get.return_value,
    )
    deps.verify_license.assert_not_called()
    deps.activate.assert_not_called()


def test_unknown_organisation_is_refused(deps):
    deps.Organisation.objects.get.side_effect = deps.Organisation.DoesNotExist

    with pytest.raises(GraphQLError, match="access to this organisation"):
        _mutate()

    deps.verify_license.assert_not_called()


def test_refused_on_phase_cloud(deps, settings):
    settings.APP_HOST = "cloud"

    with pytest.raises(GraphQLError, match="self-hosted"):
        _mutate()

    deps.Organisation.objects.get.assert_not_called()
    deps.verify_license.assert_not_called()
    deps.activate.assert_not_called()


def test_whitespace_from_a_wrapped_key_is_removed(deps):
    _mutate("  phase_license:v1:\nabc:de\r\n f \n")

    deps.verify_license.assert_called_once_with("phase_license:v1:abc:def")


def test_license_no_key_signed_is_refused(deps):
    deps.verify_license.return_value = None

    with pytest.raises(GraphQLError, match="isn't valid"):
        _mutate()

    deps.activate.assert_not_called()


@pytest.mark.parametrize(
    "license_key", ["", "   \n", "x" * (mutations.MAX_LICENSE_LENGTH + 1)]
)
def test_empty_or_oversized_input_is_refused_unverified(deps, license_key):
    with pytest.raises(GraphQLError, match="isn't valid"):
        _mutate(license_key)

    deps.verify_license.assert_not_called()
    deps.activate.assert_not_called()


def test_expired_license_is_refused(deps):
    deps.verify_license.return_value = (False, MagicMock(expires_at=date(2026, 1, 31)))

    with pytest.raises(GraphQLError, match="expired on 2026-01-31"):
        _mutate()

    deps.activate.assert_not_called()


def test_activation_errors_reach_the_caller(deps):
    deps.activate.side_effect = LicenseActivationError(
        'This license is issued to the organisation "acme", not "globex".'
    )

    with pytest.raises(GraphQLError, match='"acme", not "globex"'):
        _mutate()
