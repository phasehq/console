"""How a license in PHASE_LICENSE_OFFLINE and one activated in the Console
share an organisation: the license activated last is the current one, and the
one in the environment is only ever activated once."""

from datetime import date, datetime, timedelta, timezone as dt_timezone
from unittest.mock import MagicMock, patch

import pytest

from ee.licensing import utils
from ee.licensing.utils import (
    LicenseActivationError,
    PhaseLicense,
    activate_license,
    activate_license_for_organisation,
    get_instance_license,
)
from tests.ee.licensing.licenses import license_payload


def _license(**overrides):
    data = license_payload(**overrides)
    data["issued_at"] = date.fromisoformat(data["issued_at"])
    data["expires_at"] = date.fromisoformat(data["expires_at"])
    return PhaseLicense(**data)


def _org(org_id="org-1", name="acme", plan="FR"):
    org = MagicMock()
    org.id = org_id
    org.name = name
    org.plan = plan
    return org


@pytest.fixture
def models():
    organisation = MagicMock()
    organisation.PRO_PLAN = "PR"
    organisation.ENTERPRISE_PLAN = "EN"
    organisation.DoesNotExist = type("DoesNotExist", (Exception,), {})
    activated_license = MagicMock()

    by_name = {"Organisation": organisation, "ActivatedPhaseLicense": activated_license}
    with patch.object(utils, "apps") as apps, patch.object(utils, "transaction"):
        apps.get_model.side_effect = lambda app, name: by_name[name]
        yield MagicMock(
            Organisation=organisation, ActivatedPhaseLicense=activated_license
        )


class TestActivateForOrganisation:
    def test_new_license_is_stored_and_sets_the_plan(self, models):
        org = _org()
        row = MagicMock(plan="EN", organisation_id="org-1")
        models.ActivatedPhaseLicense.objects.get_or_create.return_value = (row, True)

        result = activate_license_for_organisation(_license(), org)

        assert result is row
        kwargs = models.ActivatedPhaseLicense.objects.get_or_create.call_args.kwargs
        assert kwargs["id"] == "lic_123"
        assert kwargs["defaults"]["organisation"] is org
        assert kwargs["defaults"]["plan"] == "EN"
        assert kwargs["defaults"]["seats"] == 50
        assert org.plan == "EN"
        org.save.assert_called_once_with(update_fields=["plan", "updated_at"])
        row.save.assert_not_called()

    def test_pro_license_sets_the_pro_plan(self, models):
        org = _org(plan="EN")
        row = MagicMock(plan="PR", organisation_id="org-1")
        models.ActivatedPhaseLicense.objects.get_or_create.return_value = (row, True)

        activate_license_for_organisation(_license(plan="PRO"), org)

        defaults = models.ActivatedPhaseLicense.objects.get_or_create.call_args.kwargs[
            "defaults"
        ]
        assert defaults["plan"] == "PR"
        assert org.plan == "PR"

    def test_license_activated_before_becomes_the_current_one_again(self, models):
        org = _org(plan="PR")
        activated_long_ago = datetime(2026, 1, 1, tzinfo=dt_timezone.utc)
        row = MagicMock(
            plan="EN", organisation_id="org-1", activated_at=activated_long_ago
        )
        models.ActivatedPhaseLicense.objects.get_or_create.return_value = (row, False)

        activate_license_for_organisation(_license(), org)

        assert row.activated_at > activated_long_ago
        row.save.assert_called_once_with(update_fields=["activated_at"])
        assert org.plan == "EN"
        org.save.assert_called_once_with(update_fields=["plan", "updated_at"])

    def test_license_held_by_another_organisation_is_refused(self, models):
        org = _org()
        row = MagicMock(plan="EN", organisation_id="org-2")
        models.ActivatedPhaseLicense.objects.get_or_create.return_value = (row, False)

        with pytest.raises(LicenseActivationError, match="another organisation"):
            activate_license_for_organisation(_license(), org)

        row.save.assert_not_called()
        org.save.assert_not_called()

    def test_license_issued_to_another_organisation_is_refused(self, models):
        org = _org(name="globex")

        with pytest.raises(LicenseActivationError, match='"acme", not "globex"'):
            activate_license_for_organisation(_license(), org)

        models.ActivatedPhaseLicense.objects.get_or_create.assert_not_called()
        org.save.assert_not_called()

    def test_organisation_name_must_match_exactly(self, models):
        with pytest.raises(LicenseActivationError):
            activate_license_for_organisation(_license(), _org(name="Acme"))

        models.ActivatedPhaseLicense.objects.get_or_create.assert_not_called()

    def test_license_for_an_unknown_plan_is_refused(self, models):
        org = _org()

        with pytest.raises(LicenseActivationError, match="plan"):
            activate_license_for_organisation(_license(plan="TEAM"), org)

        models.ActivatedPhaseLicense.objects.get_or_create.assert_not_called()
        org.save.assert_not_called()


class TestActivateFromEnvironment:
    def test_new_license_is_stored_and_sets_the_plan(self, models):
        org = _org()
        models.ActivatedPhaseLicense.objects.filter.return_value.exists.return_value = (
            False
        )
        models.Organisation.objects.get.return_value = org

        activate_license(_license())

        models.Organisation.objects.get.assert_called_once_with(name="acme")
        kwargs = models.ActivatedPhaseLicense.objects.create.call_args.kwargs
        assert kwargs["id"] == "lic_123"
        assert kwargs["organisation"] is org
        assert kwargs["plan"] == "EN"
        assert org.plan == "EN"
        org.save.assert_called_once_with(update_fields=["plan", "updated_at"])

    def test_license_already_activated_changes_nothing(self, models):
        # The license in the environment at every start: it must not replace a
        # license the organisation activated in the Console after it.
        models.ActivatedPhaseLicense.objects.filter.return_value.exists.return_value = (
            True
        )

        activate_license(_license())

        models.ActivatedPhaseLicense.objects.filter.assert_called_once_with(
            id="lic_123"
        )
        models.ActivatedPhaseLicense.objects.create.assert_not_called()
        models.Organisation.objects.get.assert_not_called()

    def test_license_for_an_organisation_that_does_not_exist_is_skipped(self, models):
        models.ActivatedPhaseLicense.objects.filter.return_value.exists.return_value = (
            False
        )
        models.Organisation.objects.get.side_effect = models.Organisation.DoesNotExist

        activate_license(_license())

        models.ActivatedPhaseLicense.objects.create.assert_not_called()


class TestInstanceLicense:
    def _latest_unexpired(self, models):
        return (
            models.ActivatedPhaseLicense.objects.filter.return_value.select_related.return_value.order_by.return_value.first
        )

    def test_license_in_the_environment_comes_first(self, models, settings):
        settings.APP_HOST = "self"
        settings.PHASE_LICENSE = _license(id="lic_env")

        assert get_instance_license().id == "lic_env"
        models.ActivatedPhaseLicense.objects.filter.assert_not_called()

    def test_cloud_never_reads_activated_licenses(self, models, settings):
        settings.APP_HOST = "cloud"
        settings.PHASE_LICENSE = None

        assert get_instance_license() is None
        models.ActivatedPhaseLicense.objects.filter.assert_not_called()

    def test_falls_back_to_the_unexpired_license_activated_last(self, models, settings):
        settings.APP_HOST = "self"
        settings.PHASE_LICENSE = None
        expires_at = datetime.now(dt_timezone.utc) + timedelta(days=30)
        self._latest_unexpired(models).return_value = MagicMock(
            id="lic_console",
            customer_name="Acme Inc",
            organisation=_org(),
            plan="EN",
            seats=50,
            tokens=100,
            issued_at=datetime(2026, 1, 1, tzinfo=dt_timezone.utc),
            expires_at=expires_at,
            metadata={},
            environment="production",
            license_type="offline",
            signature_date=date(2026, 1, 1),
            issuing_authority="Phase",
        )

        phase_license = get_instance_license()

        filters = models.ActivatedPhaseLicense.objects.filter.call_args.kwargs
        assert list(filters) == ["expires_at__gte"]
        models.ActivatedPhaseLicense.objects.filter.return_value.select_related.return_value.order_by.assert_called_once_with(
            "-activated_at"
        )
        assert phase_license.id == "lic_console"
        assert phase_license.organisation_name == "acme"
        assert phase_license.plan == "ENTERPRISE"
        assert phase_license.expires_at == expires_at.date()

    def test_no_license_at_all(self, models, settings):
        settings.APP_HOST = "self"
        settings.PHASE_LICENSE = None
        self._latest_unexpired(models).return_value = None

        assert get_instance_license() is None
