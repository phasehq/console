import graphene
from django.conf import settings
from graphql import GraphQLError

from api.models import Organisation
from api.utils.access.permissions import user_has_permission
from backend.graphene.types import ActivatedPhaseLicenseType
from ee.licensing.utils import (
    LicenseActivationError,
    activate_license_for_organisation,
)
from ee.licensing.verifier import verify_license

# Far above any real license; keeps junk input away from the verifier.
MAX_LICENSE_LENGTH = 8192


class ActivateLicenseMutation(graphene.Mutation):
    """Activate or renew a self-hosted organisation's license from a pasted
    license key."""

    class Arguments:
        organisation_id = graphene.ID(required=True)
        license = graphene.String(required=True)

    license = graphene.Field(ActivatedPhaseLicenseType)

    @classmethod
    def mutate(cls, root, info, organisation_id, license):
        if settings.APP_HOST == "cloud":
            raise GraphQLError(
                "Licenses can only be activated on self-hosted instances of Phase."
            )

        try:
            org = Organisation.objects.get(id=organisation_id)
        except Organisation.DoesNotExist:
            raise GraphQLError("You don't have access to this organisation")

        if not user_has_permission(info.context.user, "update", "Billing", org):
            raise GraphQLError("You don't have permission to update Billing")

        # A key copied from an email can arrive wrapped over several lines.
        license_str = "".join(license.split())

        result = (
            verify_license(license_str)
            if 0 < len(license_str) <= MAX_LICENSE_LENGTH
            else None
        )
        if result is None:
            raise GraphQLError(
                "This license isn't valid. Check that you copied the whole license key."
            )

        is_valid, phase_license = result
        if not is_valid:
            raise GraphQLError(
                f"This license expired on {phase_license.expires_at.isoformat()}."
            )

        try:
            activated = activate_license_for_organisation(phase_license, org)
        except LicenseActivationError as e:
            raise GraphQLError(str(e))

        return ActivateLicenseMutation(license=activated)
