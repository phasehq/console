from api.emails import send_user_joined_email, send_welcome_email, send_ownership_transferred_email
from api.utils.access.permissions import (
    role_assignment_error,
    role_has_global_access,
    role_has_permission,
    user_has_permission,
    user_is_org_member,
)
from api.utils.access.roles import (
    ADMIN_ROLE_KEY,
    DEVELOPER_ROLE_KEY,
    MANAGED_ROLE_NAMES,
    OWNER_ROLE_KEY,
    role_has_managed_key,
)
from api.utils import human_check
from api.utils.agents import retire_unusable_agent_tokens
from api.utils.audit_logging import log_audit_event, get_actor_info_from_graphql, get_member_display_name
from api.utils.keys import provision_pending_team_keys
from api.utils.reauth import relogin_preserving_session
from api.utils.rest import get_resolver_request_meta
from api.tasks.emails import send_invite_email_job
from api.tasks.organisation_deletion import (
    enqueue_deletion_requested,
    enqueue_organisation_restored,
)
from api.utils.resource_deletion import restart_grace_periods
from api.utils.organisation_deletion import (
    deletion_scheduled_for,
    has_pending_invoices,
)
import logging

logger = logging.getLogger(__name__)
from backend.quotas import can_add_account
import graphene
from django.db import transaction
from graphql import GraphQLError
from api.models import (
    App,
    Organisation,
    CustomUser,
    OrganisationMember,
    OrganisationMemberInvite,
    Role,
)
from backend.graphene.types import (
    OrganisationMemberInviteType,
    OrganisationMemberType,
    OrganisationType,
)
from datetime import timedelta
from django.utils import timezone
from django.conf import settings


class CreateOrganisationMutation(graphene.Mutation):
    class Arguments:
        id = graphene.ID(required=True)
        name = graphene.String(required=True)
        identity_key = graphene.String(required=True)
        wrapped_keyring = graphene.String(required=True)
        wrapped_recovery = graphene.String(required=True)
        # Needed only when the optional human check is on and this session
        # has no recent pass.
        human_check_token = graphene.String(required=False)

    organisation = graphene.Field(OrganisationType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        id,
        name,
        identity_key,
        wrapped_keyring,
        wrapped_recovery,
        human_check_token=None,
    ):
        check = human_check.verify_human(
            info.context, human_check.CREATE_ORGANISATION, human_check_token
        )
        if not check:
            raise GraphQLError(check.message, extensions={"code": check.code.upper()})

        if Organisation.objects.filter(name__iexact=name).exists():
            raise GraphQLError("This organisation name is not available.")

        user = CustomUser.objects.get(userId=info.context.user.userId)
        org = Organisation.objects.create(
            id=id,
            name=name,
            identity_key=identity_key,
            pricing_version=Organisation.PRICING_V2,
        )

        for managed_key, role_name in MANAGED_ROLE_NAMES.items():
            Role.objects.create(
                name=role_name,
                organisation=org,
                is_default=True,
                managed_key=managed_key,
            )

        owner_role = Role.objects.get(
            organisation=org,
            is_default=True,
            managed_key=OWNER_ROLE_KEY,
        )

        owner = OrganisationMember.objects.create(
            user=user,
            organisation=org,
            role=owner_role,
            identity_key=identity_key,
            wrapped_keyring=wrapped_keyring,
            wrapped_recovery=wrapped_recovery,
        )

        try:
            send_welcome_email(owner)
        except Exception as e:
            print(f"Error sending new user welcome email: {e}")

        if settings.APP_HOST == "cloud":
            from ee.billing.stripe import create_stripe_customer

            create_stripe_customer(org, user.email)

        if settings.PHASE_LICENSE:
            from ee.licensing.utils import activate_license

            activate_license(settings.PHASE_LICENSE)

        return CreateOrganisationMutation(organisation=org)


class UpdateUserWrappedSecretsMutation(graphene.Mutation):
    """Re-wrap this member's keyring (SSO recovery) or establish it on
    first-key ceremony (SCIM-preprovisioned members). Validates the
    supplied identity_key against the member's stored one, except on
    first ceremony when there's nothing yet to compare against.
    """

    class Arguments:
        org_id = graphene.ID(required=True)
        identity_key = graphene.String(required=True)
        wrapped_keyring = graphene.String(required=True)
        wrapped_recovery = graphene.String(required=True)

    org_member = graphene.Field(OrganisationMemberType)

    @classmethod
    def mutate(cls, root, info, org_id, identity_key, wrapped_keyring, wrapped_recovery):
        try:
            org = Organisation.objects.get(id=org_id)
        except Organisation.DoesNotExist:
            raise GraphQLError("Organisation not found.")

        try:
            org_member = OrganisationMember.objects.get(
                organisation=org, user=info.context.user, deleted_at=None
            )
        except OrganisationMember.DoesNotExist:
            raise GraphQLError("Not a member of this organisation.")

        if org_member.identity_key and org_member.identity_key != identity_key:
            raise GraphQLError("Invalid recovery proof.")

        first_key_ceremony = identity_key and not org_member.identity_key

        if identity_key:
            org_member.identity_key = identity_key

        org_member.wrapped_keyring = wrapped_keyring
        org_member.wrapped_recovery = wrapped_recovery
        org_member.save()

        # SCIM users get their team env keys on first ceremony.
        if first_key_ceremony:
            try:
                provision_pending_team_keys(org_member)
            except Exception as e:
                # Log but don't fail — keys can be re-provisioned later.
                logger.error(
                    f"Failed to provision pending team keys for {org_member.id}: {e}",
                    exc_info=True,
                )

        return UpdateUserWrappedSecretsMutation(org_member=org_member)


class RecoverAccountKeyringMutation(graphene.Mutation):
    """Rewrap this member's keyring with a deviceKey derived from the
    user's account password. Used when the local keyring is lost
    (cleared cache, new device) but the user still has their password.
    Requires identity_key to match the member's stored value AND
    auth_hash to match user.password. Does not rotate user.password.
    """

    class Arguments:
        org_id = graphene.ID(required=True)
        auth_hash = graphene.String(required=True)
        identity_key = graphene.String(required=True)
        wrapped_keyring = graphene.String(required=True)
        wrapped_recovery = graphene.String(required=True)

    org_member = graphene.Field(OrganisationMemberType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        org_id,
        auth_hash,
        identity_key,
        wrapped_keyring,
        wrapped_recovery,
    ):
        from api.views.auth_password import _password_auth_enabled
        if not _password_auth_enabled():
            raise GraphQLError(
                "Password-based recovery is disabled on this instance."
            )

        request = info.context
        user = request.user

        if not user.has_usable_password():
            raise GraphQLError("No account password set for SSO users.")

        try:
            org = Organisation.objects.get(id=org_id)
        except Organisation.DoesNotExist:
            raise GraphQLError("Organisation not found.")

        try:
            org_member = OrganisationMember.objects.get(
                user=user, organisation=org, deleted_at=None
            )
        except OrganisationMember.DoesNotExist:
            raise GraphQLError("Not a member of this organisation.")

        if org_member.identity_key != identity_key:
            raise GraphQLError("Invalid recovery proof.")

        if not user.check_password(auth_hash):
            raise GraphQLError(
                "Password does not match your account. Use your "
                "current login password to recover this organisation."
            )

        with transaction.atomic():
            org_member.wrapped_keyring = wrapped_keyring
            org_member.wrapped_recovery = wrapped_recovery or ""
            org_member.save()

        relogin_preserving_session(request, user)

        return RecoverAccountKeyringMutation(org_member=org_member)


class ChangeAccountPasswordMutation(graphene.Mutation):
    """Rotate user.password and rewrap the active org's keyring with
    the new deviceKey. Other orgs keep the old deviceKey and fall
    through to per-org recovery on next access.
    """

    class Arguments:
        org_id = graphene.ID(required=True)
        current_auth_hash = graphene.String(required=True)
        new_auth_hash = graphene.String(required=True)
        identity_key = graphene.String(required=True)
        wrapped_keyring = graphene.String(required=True)
        wrapped_recovery = graphene.String(required=True)

    org_member = graphene.Field(OrganisationMemberType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        org_id,
        current_auth_hash,
        new_auth_hash,
        identity_key,
        wrapped_keyring,
        wrapped_recovery,
    ):
        from api.views.auth_password import _password_auth_enabled
        if not _password_auth_enabled():
            raise GraphQLError(
                "Password changes are disabled on this instance."
            )

        request = info.context
        user = request.user

        if not user.has_usable_password():
            raise GraphQLError("SSO users cannot change their password here.")

        if not user.check_password(current_auth_hash):
            raise GraphQLError("Current password is incorrect.")

        try:
            org = Organisation.objects.get(id=org_id)
        except Organisation.DoesNotExist:
            raise GraphQLError("Organisation not found.")

        try:
            org_member = OrganisationMember.objects.get(
                user=user, organisation=org, deleted_at=None
            )
        except OrganisationMember.DoesNotExist:
            raise GraphQLError("Not a member of this organisation.")

        if org_member.identity_key != identity_key:
            raise GraphQLError("Invalid recovery proof.")

        with transaction.atomic():
            user.set_password(new_auth_hash)
            user.save()

            org_member.wrapped_keyring = wrapped_keyring
            org_member.wrapped_recovery = wrapped_recovery or ""
            org_member.save()

        relogin_preserving_session(request, user)

        return ChangeAccountPasswordMutation(org_member=org_member)


class InviteInput(graphene.InputObjectType):
    email = graphene.String(required=True)
    apps = graphene.List(graphene.String)
    role_id = graphene.ID(required=True)


class BulkInviteOrganisationMembersMutation(graphene.Mutation):

    class Arguments:
        org_id = graphene.ID(required=True)
        invites = graphene.List(InviteInput, required=True)

    invites = graphene.List(OrganisationMemberInviteType)

    @classmethod
    def mutate(cls, root, info, org_id, invites):
        org = Organisation.objects.get(id=org_id)

        if not user_has_permission(info.context.user, "create", "Members", org):
            raise GraphQLError("You don’t have permission to invite members")

        if not user_is_org_member(info.context.user, org_id):
            raise GraphQLError("You don’t have permission to perform this action")

        invited_by = OrganisationMember.objects.get(
            user=info.context.user, organisation_id=org_id, deleted_at=None
        )

        expiry = timezone.now() + timedelta(days=14)
        created_invites = []

        if not can_add_account(org, len(invites)):
            raise GraphQLError(
                f"You cannot add {len(invites)} more members to this organisation"
            )

        # Restrict roles that can be assigned via invites
        org_roles = Role.objects.filter(organisation=org)

        allowed_invite_roles = [
            r
            for r in org_roles
            if not role_has_global_access(r)
            and not role_has_permission(r, "create", "ServiceAccountTokens")
        ]

        # Validate the whole batch first so a rejected role can't leave earlier invites half-applied
        pending_invites = []
        pending_emails = set()

        for invite in invites:
            email = invite.email.lower().strip()
            apps = invite.apps or []
            role_id = invite.role_id

            if email in pending_emails:
                continue  # Skip duplicates within the batch

            if OrganisationMember.objects.filter(
                organisation_id=org_id, user__email=email, deleted_at=None
            ).exists():
                continue  # Skip already existing members

            if OrganisationMemberInvite.objects.filter(
                organisation_id=org_id,
                invitee_email=email,
                valid=True,
                expires_at__gte=timezone.now(),
            ).exists():
                continue  # Skip if an active invite already exists

            role = Role.objects.get(organisation=org, id=role_id)
            if role not in allowed_invite_roles:
                allowed_role_names = [r.name for r in allowed_invite_roles]
                raise GraphQLError(
                    f"You can only invite members with the following roles: {', '.join(allowed_role_names)}"
                )

            assignment_error = role_assignment_error([invited_by.role], role)
            if assignment_error:
                raise GraphQLError(assignment_error)

            pending_emails.add(email)
            pending_invites.append((email, apps, role_id, role))

        for email, apps, role_id, role in pending_invites:
            app_scope = App.objects.filter(id__in=apps)

            new_invite = OrganisationMemberInvite.objects.create(
                organisation=org,
                role_id=role_id,
                invited_by=invited_by,
                invitee_email=email,
                expires_at=expiry,
            )
            new_invite.apps.set(app_scope)

            try:
                send_invite_email_job(new_invite)
            except Exception as e:
                print(f"Error sending invite email to {email}: {e}")

            created_invites.append(new_invite)

            actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=org)
            ip_address, user_agent = get_resolver_request_meta(info.context)
            log_audit_event(
                organisation=org,
                event_type="C",
                resource_type="invite",
                resource_id=str(new_invite.id),
                actor_type=actor_type,
                actor_id=actor_id,
                actor_metadata=actor_metadata,
                resource_metadata={"email": email, "role": role.name},
                description=f"Invited '{email}' with role '{role.name}'",
                ip_address=ip_address,
                user_agent=user_agent,
            )

        return BulkInviteOrganisationMembersMutation(invites=created_invites)


class DeleteInviteMutation(graphene.Mutation):
    class Arguments:
        invite_id = graphene.ID(required=True)

    ok = graphene.Boolean()

    @classmethod
    def mutate(cls, rooot, info, invite_id):
        invite = OrganisationMemberInvite.objects.get(id=invite_id)

        if not user_has_permission(
            info.context.user, "delete", "Members", invite.organisation
        ):
            raise GraphQLError("You don't have permission to delete invites")

        if user_is_org_member(info.context.user, invite.organisation.id):
            invite_email = invite.invitee_email
            invite_id = str(invite.id)
            invite.delete()

            actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=invite.organisation)
            ip_address, user_agent = get_resolver_request_meta(info.context)
            log_audit_event(
                organisation=invite.organisation,
                event_type="D",
                resource_type="invite",
                resource_id=invite_id,
                actor_type=actor_type,
                actor_id=actor_id,
                actor_metadata=actor_metadata,
                resource_metadata={"email": invite_email},
                description=f"Deleted invite for '{invite_email}'",
                ip_address=ip_address,
                user_agent=user_agent,
            )

            return DeleteInviteMutation(ok=True)

        else:
            raise GraphQLError("You don't have permission to perform this action")


class CreateOrganisationMemberMutation(graphene.Mutation):
    class Arguments:
        org_id = graphene.ID(required=True)
        identity_key = graphene.String(required=True)
        wrapped_keyring = graphene.String(required=False)
        wrapped_recovery = graphene.String(required=False)
        invite_id = graphene.ID(required=True)

    org_member = graphene.Field(OrganisationMemberType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        org_id,
        identity_key,
        wrapped_keyring,
        wrapped_recovery,
        invite_id,
    ):
        if user_is_org_member(info.context.user.userId, org_id):
            raise GraphQLError("You are already a member of this organisation")

        if OrganisationMemberInvite.objects.filter(
            id=invite_id, valid=True, expires_at__gte=timezone.now()
        ).exists():
            invite = OrganisationMemberInvite.objects.get(
                id=invite_id, valid=True, expires_at__gte=timezone.now()
            )

            # The invite is bound to a specific email. A valid session alone
            # is not enough — the authenticated caller's email MUST match
            # the invitee. Otherwise a leaked invite_id could be claimed by
            # any account holder. resolve_validate_invite already enforces
            # this for the read path, but this mutation is the canonical
            # write gate and must enforce independently.
            if invite.invitee_email.lower() != info.context.user.email.lower():
                raise GraphQLError("This invite is for another user")

            # An invite is bound to a specific organisation. The client-
            # supplied org_id must match — otherwise a legitimate invite
            # to org A can be redeemed to join org B (seat bumps, role
            # assignment, membership creation) by anyone who knows B's
            # UUID. UUIDs leak via URLs, logs, screenshots.
            if str(invite.organisation_id) != str(org_id):
                raise GraphQLError(
                    "Invite does not match the specified organisation"
                )

            org = Organisation.objects.get(id=org_id)

            role = (
                invite.role
                if invite.role is not None
                else Role.objects.get(
                    organisation=org,
                    is_default=True,
                    managed_key=DEVELOPER_ROLE_KEY,
                )
            )

            org_member = OrganisationMember.objects.create(
                user_id=info.context.user.userId,
                organisation=org,
                role=role,
                identity_key=identity_key,
                wrapped_keyring=wrapped_keyring,
                wrapped_recovery=wrapped_recovery,
            )

            org_member.apps.set(invite.apps.all())  # broken

            invite.valid = False
            invite.save()

            if settings.APP_HOST == "cloud":
                from ee.billing.stripe import update_stripe_subscription_seats

                update_stripe_subscription_seats(org)

            try:
                send_user_joined_email(invite, org_member)
                send_welcome_email(org_member)
            except Exception as e:
                print(f"Error sending new user joined email: {e}")

            # Audit: a new member joined the org by accepting an invite. The
            # joining user is both the actor and the resource — they acted on
            # their own membership.
            if invite.invited_by_service_account is not None:
                inviter_type = "service_account"
                inviter_id = str(invite.invited_by_service_account.id)
                inviter_name = invite.invited_by_service_account.name
            elif invite.invited_by is not None:
                inviter_type = "user"
                inviter_id = str(invite.invited_by.id)
                inviter_name = get_member_display_name(invite.invited_by)
            else:
                inviter_type = None
                inviter_id = None
                inviter_name = None

            member_display_name = get_member_display_name(org_member)
            ip_address, user_agent = get_resolver_request_meta(info.context)
            log_audit_event(
                organisation=org,
                event_type="C",
                resource_type="member",
                resource_id=str(org_member.id),
                actor_type="user",
                actor_id=str(org_member.id),
                actor_metadata={
                    "email": getattr(info.context.user, "email", ""),
                    "username": getattr(info.context.user, "username", ""),
                },
                resource_metadata={
                    "email": invite.invitee_email,
                    "name": member_display_name,
                    "invite_id": str(invite.id),
                    "invited_by_type": inviter_type,
                    "invited_by_id": inviter_id,
                    "invited_by_name": inviter_name,
                },
                new_values={"email": invite.invitee_email, "role": role.name},
                description=(
                    f"'{member_display_name}' joined the organisation as "
                    f"'{role.name}' via invite from '{inviter_name}'"
                    if inviter_name
                    else f"'{member_display_name}' joined the organisation as '{role.name}'"
                ),
                ip_address=ip_address,
                user_agent=user_agent,
            )

            return CreateOrganisationMemberMutation(org_member=org_member)
        else:
            raise GraphQLError("You need a valid invite to join this organisation")


class DeleteOrganisationMemberMutation(graphene.Mutation):
    class Arguments:
        member_id = graphene.ID(required=True)

    ok = graphene.Boolean()

    @classmethod
    def mutate(cls, root, info, member_id):
        org_member = OrganisationMember.objects.get(id=member_id, deleted_at=None)

        if not user_has_permission(
            info.context.user, "delete", "Members", org_member.organisation
        ):
            raise GraphQLError("You don't have permission to remove members")

        if org_member.user == info.context.user:
            raise GraphQLError("You can't remove yourself from an organisation")

        if role_has_managed_key(org_member.role, OWNER_ROLE_KEY):
            raise GraphQLError(
                "The organisation owner cannot be removed. "
                "Use the ownership transfer flow."
            )

        # Mirror UpdateOrganisationMemberRole: non-global callers cannot
        # remove a global-access member.
        acting_member = OrganisationMember.objects.get(
            user=info.context.user,
            organisation=org_member.organisation,
            deleted_at=None,
        )
        if role_has_global_access(org_member.role) and not role_has_global_access(
            acting_member.role
        ):
            raise GraphQLError(
                "You cannot remove a member with a global access role."
            )

        # Capture member identity before delete for audit logging — once
        # deactivate_scim_user runs, the OrganisationMember row is soft-deleted
        # and the underlying SCIMUser/user relations are gone.
        member_id_val = org_member.id
        member_org = org_member.organisation
        member_email = getattr(org_member.user, "email", "")
        member_display_name = get_member_display_name(org_member)

        # SCIM-provisioned: deactivate (revoke team keys, wipe crypto, soft-delete OM)
        # then hard-delete the SCIMUser. Targeted IdP ops on the old id 404; the
        # next sync POSTs and re-adopts the OM under a fresh SCIM id.
        scim_users = list(org_member.scimuser_set.all())
        if scim_users:
            from ee.authentication.scim.exceptions import SCIMDeactivationForbidden
            from ee.authentication.scim.utils import deactivate_scim_user

            for scim_user in scim_users:
                try:
                    deactivate_scim_user(scim_user)
                except SCIMDeactivationForbidden as e:
                    raise GraphQLError(str(e))
                scim_user.delete()
        else:
            org_member.delete()

        if settings.APP_HOST == "cloud":
            from ee.billing.stripe import update_stripe_subscription_seats

            update_stripe_subscription_seats(member_org)

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=member_org)
        ip_address, user_agent = get_resolver_request_meta(info.context)
        log_audit_event(
            organisation=member_org,
            event_type="D",
            resource_type="member",
            resource_id=member_id_val,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"email": member_email},
            description=f"Deleted organisation member '{member_display_name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return DeleteOrganisationMemberMutation(ok=True)


class UpdateOrganisationMemberRole(graphene.Mutation):
    class Arguments:
        member_id = graphene.ID(required=True)
        role_id = graphene.ID(required=True)

    org_member = graphene.Field(OrganisationMemberType)

    @classmethod
    def mutate(cls, root, info, member_id, role_id):
        org_member = OrganisationMember.objects.get(id=member_id, deleted_at=None)

        if not user_has_permission(
            info.context.user, "update", "Members", org_member.organisation
        ):
            raise GraphQLError("You don't have permission to change member roles")

        if org_member.user == info.context.user:
            raise GraphQLError("You can't change your own role in an organisation")

        if role_has_managed_key(org_member.role, OWNER_ROLE_KEY):
            raise GraphQLError(
                "The organisation owner role cannot be changed. "
                "Use the ownership transfer flow."
            )

        active_user_role = OrganisationMember.objects.get(
            user=info.context.user,
            organisation=org_member.organisation,
            deleted_at=None,
        ).role

        active_user_has_global_access = role_has_global_access(active_user_role)
        current_role_has_global_access = role_has_global_access(org_member.role)

        if current_role_has_global_access and not active_user_has_global_access:
            raise GraphQLError(
                "You cannot change this user's role as you don't have global access"
            )

        new_role = Role.objects.get(organisation=org_member.organisation, id=role_id)

        if role_has_managed_key(new_role, OWNER_ROLE_KEY):
            raise GraphQLError("You cannot set this user as the organisation owner")

        if role_has_global_access(new_role) and not active_user_has_global_access:
            raise GraphQLError(
                f"You cannot assign the '{new_role.name}' role as you don't have "
                "global access"
            )

        # Members who haven't completed their key ceremony (e.g.
        # SCIM-provisioned users pre-first-login) can only hold roles
        # that won't make them a service account handler. Otherwise
        # the next SA creation tries to wrap a keyring for an empty
        # identity_key and breaks. Mirrors the invite safelist.
        if not org_member.identity_key and (
            role_has_global_access(new_role)
            or role_has_permission(new_role, "create", "ServiceAccountTokens")
        ):
            raise GraphQLError(
                "This member hasn't completed account setup yet — "
                "wait until they sign in for the first time before "
                "assigning a role with global access or service "
                "account token permissions."
            )

        # Grant ceiling on role changes only: keeping the current role grants nothing new
        if new_role.id != org_member.role_id:
            assignment_error = role_assignment_error([active_user_role], new_role)
            if assignment_error:
                raise GraphQLError(assignment_error)

        old_role_name = org_member.role.name

        with transaction.atomic():
            org_member.role = new_role
            org_member.save()
            # Tokens the member minted under the old role and cannot use under
            # the new one are retired now, so no later change brings them back.
            retire_unusable_agent_tokens(member=org_member)

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=org_member.organisation)
        ip_address, user_agent = get_resolver_request_meta(info.context)
        log_audit_event(
            organisation=org_member.organisation,
            event_type="U",
            resource_type="member",
            resource_id=org_member.id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"email": getattr(org_member.user, "email", "")},
            old_values={"role": old_role_name},
            new_values={"role": new_role.name},
            description=f"Updated member '{get_member_display_name(org_member)}' role from '{old_role_name}' to '{new_role.name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return UpdateOrganisationMemberRole(org_member=org_member)


class TransferOrganisationOwnershipMutation(graphene.Mutation):
    """
    Transfer organisation ownership from the current owner to another member.
    The new owner must have global access (Admin role) to ensure they have all necessary keys.
    """

    class Arguments:
        organisation_id = graphene.ID(required=True)
        new_owner_id = graphene.ID(required=True)
        billing_email = graphene.String(required=False)

    ok = graphene.Boolean()

    @classmethod
    def mutate(cls, root, info, organisation_id, new_owner_id, billing_email=None):
        if not user_is_org_member(info.context.user, organisation_id):
            raise GraphQLError("You don't have permission to perform this action")

        org = Organisation.objects.get(id=organisation_id)

        # Verify the caller is the current owner
        current_member = OrganisationMember.objects.get(
            user=info.context.user,
            organisation=org,
            deleted_at=None,
        )

        if not role_has_managed_key(current_member.role, OWNER_ROLE_KEY):
            raise GraphQLError("Only the organisation owner can transfer ownership")

        # Get the new owner member
        new_owner_member = OrganisationMember.objects.get(
            id=new_owner_id,
            organisation=org,
            deleted_at=None,
        )

        # Verify the new owner isn't the current owner
        if new_owner_member.id == current_member.id:
            raise GraphQLError("You cannot transfer ownership to yourself")

        # Verify the new owner has global access (Admin role)
        if not role_has_global_access(new_owner_member.role):
            raise GraphQLError(
                "The new owner must have global access (the Admin role) before ownership can be transferred."
            )

        # Verify the new owner has a valid identity_key
        if not new_owner_member.identity_key:
            raise GraphQLError(
                "The new owner does not have a valid identity key. They may need to complete account setup first."
            )

        # Get the Owner and Admin roles
        owner_role = Role.objects.get(
            organisation=org,
            is_default=True,
            managed_key=OWNER_ROLE_KEY,
        )
        admin_role = Role.objects.get(
            organisation=org,
            is_default=True,
            managed_key=ADMIN_ROLE_KEY,
        )

        # Transfer ownership atomically to prevent inconsistent state
        with transaction.atomic():
            # 1. Set new owner's role to Owner
            new_owner_member.role = owner_role
            new_owner_member.save()

            # 2. Update org's identity_key to the new owner's identity_key
            org.identity_key = new_owner_member.identity_key
            org.save()

            # 3. Demote current owner to Admin
            current_member.role = admin_role
            current_member.save()

        # 4. Update Stripe customer email if in cloud mode
        if settings.APP_HOST == "cloud":
            from ee.billing.stripe import update_stripe_customer_email

            # Use provided billing_email or fall back to new owner's email
            email_to_use = billing_email if billing_email else new_owner_member.user.email
            update_stripe_customer_email(org, email_to_use)

        # 5. Send email notifications to both old and new owner
        try:
            send_ownership_transferred_email(org, current_member, new_owner_member)
        except Exception as e:
            print(f"Error sending ownership transfer emails: {e}")

        return TransferOrganisationOwnershipMutation(ok=True)


def _get_owner_member(user, organisation_id):
    try:
        member = OrganisationMember.objects.select_related("role").get(
            user=user, organisation_id=organisation_id, deleted_at=None
        )
    except OrganisationMember.DoesNotExist:
        raise GraphQLError("You don't have access to this organisation")

    if not role_has_managed_key(member.role, OWNER_ROLE_KEY):
        raise GraphQLError(
            "Only the organisation owner can delete or restore the organisation"
        )
    return member


PENDING_INVOICES_MESSAGE = (
    "You have pending invoices. Please pay them before this organisation can be "
    "deleted."
)


def _refuse_if_invoices_pending(organisation):
    try:
        pending = has_pending_invoices(organisation)
    except Exception:
        logger.exception(
            "Failed to check invoices for organisation %s", organisation.id
        )
        raise GraphQLError(
            "Could not check this organisation's invoices. Please try again."
        )
    if pending:
        raise GraphQLError(
            PENDING_INVOICES_MESSAGE, extensions={"code": "PENDING_INVOICES"}
        )


def _log_organisation_event(info, organisation, event_type, description):
    actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(
        info, organisation=organisation
    )
    ip_address, user_agent = get_resolver_request_meta(info.context)
    log_audit_event(
        organisation=organisation,
        event_type=event_type,
        resource_type="org",
        resource_id=organisation.id,
        actor_type=actor_type,
        actor_id=actor_id,
        actor_metadata=actor_metadata,
        resource_metadata={"name": organisation.name},
        description=description,
        ip_address=ip_address,
        user_agent=user_agent,
    )


class DeleteOrganisationMutation(graphene.Mutation):
    """Schedule the organisation for deletion. It is locked straight away and
    purged by a background job once the grace period ends, unless restored."""

    class Arguments:
        organisation_id = graphene.ID(required=True)

    organisation = graphene.Field(OrganisationType)

    @classmethod
    def mutate(cls, root, info, organisation_id):
        member = _get_owner_member(info.context.user, organisation_id)
        # Before the transaction, so the row lock isn't held across a Stripe call.
        _refuse_if_invoices_pending(member.organisation)

        with transaction.atomic():
            org = Organisation.objects.select_for_update().get(id=organisation_id)
            if org.deleted_at is not None:
                raise GraphQLError(
                    "This organisation is already scheduled for deletion."
                )

            org.deleted_at = timezone.now()
            org.purge_blocked_at = None
            org.save(update_fields=["deleted_at", "purge_blocked_at", "updated_at"])

            _log_organisation_event(
                info,
                org,
                "D",
                f"Scheduled organisation '{org.name}' for deletion on "
                f"{deletion_scheduled_for(org):%Y-%m-%d}",
            )
            transaction.on_commit(lambda: enqueue_deletion_requested(org.id))

        return DeleteOrganisationMutation(organisation=org)


class RestoreOrganisationMutation(graphene.Mutation):
    """Cancel a pending deletion before the grace period ends, or later while
    a credential that can't be revoked blocks the purge."""

    # Read by OrgDeletionLockMiddleware: restoring must reach the locked org.
    bypass_org_deletion_lock = True

    class Arguments:
        organisation_id = graphene.ID(required=True)

    organisation = graphene.Field(OrganisationType)

    @classmethod
    def mutate(cls, root, info, organisation_id):
        _get_owner_member(info.context.user, organisation_id)

        with transaction.atomic():
            org = Organisation.objects.select_for_update().get(id=organisation_id)
            if org.deleted_at is None:
                raise GraphQLError("This organisation is not scheduled for deletion.")
            # Past the deadline the purge may already be running. A blocked purge
            # deletes nothing, and clears the block before it does.
            if (
                timezone.now() >= deletion_scheduled_for(org)
                and org.purge_blocked_at is None
            ):
                raise GraphQLError("This organisation can no longer be restored.")

            org.deleted_at = None
            org.purge_blocked_at = None
            org.save(update_fields=["deleted_at", "purge_blocked_at", "updated_at"])
            restart_grace_periods(org)

            _log_organisation_event(
                info, org, "U", f"Restored organisation '{org.name}'"
            )
            transaction.on_commit(lambda: enqueue_organisation_restored(org.id))

        return RestoreOrganisationMutation(organisation=org)
