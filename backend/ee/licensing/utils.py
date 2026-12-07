import base64
from datetime import datetime
from django.apps import apps
from django.db import transaction
from datetime import datetime
from dataclasses import dataclass
from enum import Enum
import logging
from django.utils import timezone
from datetime import timedelta

logger = logging.getLogger(__name__)


class PlanTier(Enum):
    PRO_PLAN = "PRO"
    ENTERPRISE_PLAN = "ENTERPRISE"


@dataclass
class PhaseLicense:
    id: str
    customer_name: str
    organisation_name: str
    plan: PlanTier
    seats: int
    tokens: int
    issued_at: datetime
    expires_at: datetime
    metadata: dict
    environment: str
    license_type: str
    signature_date: str
    issuing_authority: str

    def __str__(self):
        return f"License ID: {self.id}, Customer Name: {self.customer_name}, Tier: {self.plan}, Expiry: {self.expires_at}"


def parse_license_format(license_str):
    """
    Parses the custom license format and extracts the public key and the encoded signed message.
    """
    try:
        # Split the license string into its components
        parts = license_str.split(":")
        if len(parts) != 4 or parts[0] != "phase_license" or parts[1] != "v1":
            raise ValueError("License format is invalid.")

        public_key_hex = parts[2]
        encoded_signed_message = parts[3]
        # Correctly handle base64 padding
        padding = "=" * ((4 - len(encoded_signed_message) % 4) % 4)
        encoded_signed_message += padding
        # Decode the base64-encoded signed message
        signed_message = base64.urlsafe_b64decode(encoded_signed_message)
        return public_key_hex, signed_message
    except Exception as e:
        raise ValueError(f"Error parsing license: {e}")


def update_existing_org_license(phase_license):
    Organisation = apps.get_model("api", "Organisation")
    try:
        existing_org = Organisation.objects.get(name=phase_license.organisation_name)

        if phase_license.plan == PlanTier.PRO_PLAN.value:
            existing_org.plan = Organisation.PRO_PLAN
        elif phase_license.plan == PlanTier.ENTERPRISE_PLAN.value:
            existing_org.plan = Organisation.ENTERPRISE_PLAN
        existing_org.save()
        logger.info(f"Updated license for {existing_org.name}")
    except Organisation.DoesNotExist:
        logger.info("Existing organisation not found for this license")
        pass


def organisation_has_valid_license(organisation):
    """Return True if the organisation has an activated, non-expired license.

    A license whose `expires_at` is in the past no longer grants any plan
    entitlements (unlimited apps/envs/tokens, teams, SCIM, rotating secrets),
    so quota bypasses must check validity rather than mere existence.
    """
    ActivatedPhaseLicense = apps.get_model("api", "ActivatedPhaseLicense")

    return ActivatedPhaseLicense.objects.filter(
        organisation=organisation, expires_at__gte=timezone.now()
    ).exists()


def get_instance_license():
    """The license this instance runs under: the one in PHASE_LICENSE_OFFLINE,
    or else the unexpired license that was activated last."""
    from django.conf import settings

    if settings.PHASE_LICENSE or settings.APP_HOST == "cloud":
        return settings.PHASE_LICENSE

    Organisation = apps.get_model("api", "Organisation")
    ActivatedPhaseLicense = apps.get_model("api", "ActivatedPhaseLicense")

    activated = (
        ActivatedPhaseLicense.objects.filter(expires_at__gte=timezone.now())
        .select_related("organisation")
        .order_by("-activated_at")
        .first()
    )
    if activated is None:
        return None

    plan = {
        Organisation.PRO_PLAN: PlanTier.PRO_PLAN.value,
        Organisation.ENTERPRISE_PLAN: PlanTier.ENTERPRISE_PLAN.value,
    }.get(activated.plan)

    return PhaseLicense(
        id=activated.id,
        customer_name=activated.customer_name,
        organisation_name=activated.organisation.name,
        plan=plan,
        seats=activated.seats,
        tokens=activated.tokens,
        issued_at=activated.issued_at.date(),
        expires_at=activated.expires_at.date(),
        metadata=activated.metadata,
        environment=activated.environment,
        license_type=activated.license_type,
        signature_date=str(activated.signature_date),
        issuing_authority=activated.issuing_authority,
    )


def check_existing_licenses():
    """Check for existing licenses for all orgs and validate them"""
    Organisation = apps.get_model("api", "Organisation")
    ActivatedPhaseLicense = apps.get_model("api", "ActivatedPhaseLicense")

    print("Checking existing licenses...")

    expired_licenses = ActivatedPhaseLicense.objects.filter(
        expires_at__lt=timezone.now() + timedelta(days=1)
    )

    orgs_to_check = set(expired_licenses.values_list("organisation_id", flat=True))

    for org_id in orgs_to_check:
        org = Organisation.objects.get(id=org_id)

        has_valid_license = ActivatedPhaseLicense.objects.filter(
            organisation=org, expires_at__gte=timezone.now() + timedelta(days=1)
        ).exists()

        if not has_valid_license and org.plan != Organisation.FREE_PLAN:
            org.plan = Organisation.FREE_PLAN
            org.save()
            logging.info(f"!!! Downgraded organisation {org.name} to free tier. !!!")
            logging.info(f"!!! Please contact support for a new license. !!!")


class LicenseActivationError(Exception):
    """A license that can't be activated for an organisation."""


def _organisation_plan(phase_license):
    Organisation = apps.get_model("api", "Organisation")

    return {
        PlanTier.PRO_PLAN.value: Organisation.PRO_PLAN,
        PlanTier.ENTERPRISE_PLAN.value: Organisation.ENTERPRISE_PLAN,
    }.get(phase_license.plan)


def _license_fields(phase_license, org):
    return {
        "customer_name": phase_license.customer_name,
        "organisation": org,
        "plan": _organisation_plan(phase_license),
        "seats": phase_license.seats,
        "tokens": phase_license.tokens,
        "metadata": phase_license.metadata,
        "environment": phase_license.environment,
        "license_type": phase_license.license_type,
        "signature_date": datetime.strptime(phase_license.signature_date, "%Y-%m-%d"),
        "issuing_authority": phase_license.issuing_authority,
        "issued_at": datetime.now(),
        "expires_at": phase_license.expires_at,
        "activated_at": datetime.now(),
    }


def _set_organisation_plan(org, plan):
    org.plan = plan
    # Only the plan: a full save would also write back a stale deleted_at.
    org.save(update_fields=["plan", "updated_at"])


def activate_license(phase_license):
    """Activate the PHASE_LICENSE_OFFLINE license for the organisation it names.

    Does nothing once that license has been activated, so a license that is
    still in the environment never replaces one activated after it."""
    Organisation = apps.get_model("api", "Organisation")
    ActivatedPhaseLicense = apps.get_model("api", "ActivatedPhaseLicense")

    if ActivatedPhaseLicense.objects.filter(id=phase_license.id).exists():
        logger.info("License is already activated")
        return True

    try:
        org = Organisation.objects.get(name=phase_license.organisation_name)
    except Organisation.DoesNotExist:
        logger.info("Existing organisation not found for this license")
        return

    fields = _license_fields(phase_license, org)

    with transaction.atomic():
        new_license = ActivatedPhaseLicense.objects.create(
            id=phase_license.id, **fields
        )
        _set_organisation_plan(org, fields["plan"])

    logger.info(f"Activated license: {new_license}")


def activate_license_for_organisation(phase_license, org):
    """Activate a license an organisation's admin supplied, and make it the
    organisation's current license even if it was activated before."""
    ActivatedPhaseLicense = apps.get_model("api", "ActivatedPhaseLicense")

    if phase_license.organisation_name != org.name:
        raise LicenseActivationError(
            f'This license is issued to the organisation "{phase_license.organisation_name}", '
            f'not "{org.name}".'
        )

    fields = _license_fields(phase_license, org)
    if fields["plan"] is None:
        raise LicenseActivationError("This license is for a plan that isn't supported.")

    with transaction.atomic():
        activated, created = ActivatedPhaseLicense.objects.get_or_create(
            id=phase_license.id, defaults=fields
        )

        if not created:
            if activated.organisation_id != org.id:
                raise LicenseActivationError(
                    "This license is already activated for another organisation."
                )
            # The current license is the one activated last.
            activated.activated_at = timezone.now()
            activated.save(update_fields=["activated_at"])

        _set_organisation_plan(org, activated.plan)

    logger.info(f"Activated license: {activated}")
    return activated
