from backend.graphene.mutations.environment import (
    EnvironmentKeyInput,
    validate_member_environment_keys,
)
from api.utils.access.permissions import (
    check_caller_can_grant_environments,
    role_has_global_access,
    user_can_access_app,
    user_can_delete_app,
    user_has_permission,
    user_is_org_member,
)
from api.utils.access.roles import ADMIN_ROLE_KEY, OWNER_ROLE_KEY
import graphene
from graphql import GraphQLError
from api.models import (
    App,
    Environment,
    EnvironmentKey,
    EnvironmentKeyGrant,
    Organisation,
    OrganisationMember,
    Role,
    ServiceAccount,
)
from backend.graphene.types import AppType, DeletedAppType, MemberType
from api.utils.audit_logging import log_audit_event, get_actor_info_from_graphql, get_member_display_name
from api.utils.resource_deletion import (
    ResourceDeletionError,
    delete_app_now,
    deletion_scheduled_for,
    restore_app,
    schedule_app_deletion,
)
from api.tasks.resource_deletion import enqueue_app_purge, enqueue_app_restored
from api.utils.rest import get_resolver_request_meta
import logging

from django.db import transaction
from django.utils import timezone

def _upsert_active_env_key(condition, defaults):
    """Like `update_or_create` but scoped to active rows only — the
    unique constraint allows soft-deleted dupes to coexist with one
    active row, which would trip MultipleObjectsReturned otherwise."""
    try:
        env_key = EnvironmentKey.objects.get(deleted_at__isnull=True, **condition)
        for k, v in defaults.items():
            setattr(env_key, k, v)
        env_key.save()
        return env_key
    except EnvironmentKey.DoesNotExist:
        return EnvironmentKey.objects.create(**condition, **defaults)


def _revoke_individual_keys_for_app(app, user_id=None, service_account_id=None):
    """Drop individual grants on `app`'s envs for the given member;
    soft-delete only keys with no grants left so team access survives."""
    key_filter = {"environment__app": app, "deleted_at__isnull": True}
    if user_id is not None:
        key_filter["user_id"] = user_id
    if service_account_id is not None:
        key_filter["service_account_id"] = service_account_id

    keys = list(EnvironmentKey.objects.filter(**key_filter))
    key_ids = [k.id for k in keys]

    EnvironmentKeyGrant.objects.filter(
        environment_key_id__in=key_ids, grant_type="individual"
    ).delete()

    keys_with_remaining = set(
        EnvironmentKeyGrant.objects.filter(
            environment_key_id__in=key_ids
        ).values_list("environment_key_id", flat=True)
    )
    EnvironmentKey.objects.filter(
        id__in=[kid for kid in key_ids if kid not in keys_with_remaining]
    ).update(deleted_at=timezone.now())


class CreateAppMutation(graphene.Mutation):
    class Arguments:
        id = graphene.ID(required=True)
        organisation_id = graphene.ID(required=True)
        name = graphene.String(required=True)
        # Accepted only for clients cached before the KMS retirement. These
        # optional inputs are ignored and are never persisted or published.
        identity_key = graphene.String(deprecation_reason="Legacy KMS is retired; ignored.")
        app_token = graphene.String(deprecation_reason="Legacy KMS is retired; ignored.")
        app_seed = graphene.String(deprecation_reason="Legacy KMS is retired; ignored.")
        wrapped_key_share = graphene.String(deprecation_reason="Legacy KMS is retired; ignored.")
        app_version = graphene.Int(deprecation_reason="Legacy KMS is retired; ignored.")

    app = graphene.Field(AppType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        id,
        organisation_id,
        name,
        identity_key=None,
        app_token=None,
        app_seed=None,
        wrapped_key_share=None,
        app_version=None,
    ):
        user = info.context.user
        org = Organisation.objects.get(id=organisation_id)
        if not user_is_org_member(user.userId, organisation_id):
            raise GraphQLError("You don't have access to this organisation")

        if not user_has_permission(info.context.user, "create", "Apps", org):
            raise GraphQLError("You don't have permission to create Apps")

        if not name or name.strip() == "":
            raise GraphQLError("App name cannot be blank")

        if len(name) > 64:
            raise GraphQLError("App name cannot exceed 64 characters")

        app = App.objects.create(
            id=id,
            organisation=org,
            name=name,
        )

        org_member = OrganisationMember.objects.get(
            organisation=org, user=info.context.user, deleted_at=None
        )
        org_member.apps.add(app)

        admin_roles = Role.objects.filter(
            organisation_id=organisation_id,
            is_default=True,
            managed_key__in=(OWNER_ROLE_KEY, ADMIN_ROLE_KEY),
        )

        org_admins = org.users.filter(role__in=admin_roles)
        for admin in org_admins:
            admin.apps.add(app)

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=org)
        ip_address, user_agent = get_resolver_request_meta(info.context)
        log_audit_event(
            organisation=org,
            event_type="C",
            resource_type="app",
            resource_id=app.id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": name},
            description=f"Created app '{name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return CreateAppMutation(app=app)


class UpdateAppInfoMutation(graphene.Mutation):
    class Arguments:
        id = graphene.ID(required=True)
        name = graphene.String(required=False)
        description = graphene.String(required=False)

    app = graphene.Field(AppType)

    @classmethod
    def mutate(cls, root, info, id, name=None, description=None):
        user = info.context.user
        app = App.objects.get(id=id)

        if not user_can_access_app(user.userId, app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_has_permission(
            info.context.user, "update", "Apps", app.organisation
        ):
            raise GraphQLError("You don't have permission to update Apps")

        old_name = app.name
        old_description = app.description

        if name is not None:
            # Validate name is not blank
            if not name or name.strip() == "":
                raise GraphQLError("App name cannot be blank")

            # Validate name length
            if len(name) > 64:
                raise GraphQLError("App name cannot exceed 64 characters")

            app.name = name

        if description is not None:
            if len(description) > 10000:
                raise GraphQLError("App description cannot exceed 10,000 characters")

            app.description = description

        app.save()

        old_values = {}
        new_values = {}
        if name is not None and name != old_name:
            old_values["name"] = old_name
            new_values["name"] = name
        if description is not None and description != old_description:
            old_values["description"] = old_description
            new_values["description"] = description

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=app.organisation)
        ip_address, user_agent = get_resolver_request_meta(info.context)
        log_audit_event(
            organisation=app.organisation,
            event_type="U",
            resource_type="app",
            resource_id=app.id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": app.name},
            old_values=old_values or None,
            new_values=new_values or None,
            description=f"Updated app '{app.name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return UpdateAppInfoMutation(app=app)


logger = logging.getLogger(__name__)


def _log_app_deletion_requested(info, app):
    """Audit a delete request. The purge is later logged as this actor's."""
    if app.skip_grace_period:
        description = f"Requested immediate deletion of app '{app.name}'"
    else:
        description = (
            f"Scheduled app '{app.name}' for deletion on "
            f"{deletion_scheduled_for(app):%Y-%m-%d %H:%M} UTC"
        )

    actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(
        info, organisation=app.organisation
    )
    ip_address, user_agent = get_resolver_request_meta(info.context)
    log_audit_event(
        organisation=app.organisation,
        event_type="D",
        resource_type="app",
        resource_id=app.id,
        actor_type=actor_type,
        actor_id=actor_id,
        actor_metadata=actor_metadata,
        resource_metadata={"name": app.name},
        description=description,
        ip_address=ip_address,
        user_agent=user_agent,
    )


class DeleteAppMutation(graphene.Mutation):
    """Schedule the app for deletion. It is locked straight away and purged by
    a background job once the grace period ends, unless restored. With
    `immediately`, there is no grace period and no restore."""

    # SSO middleware reads this to resolve org from the bare `id`
    # kwarg (output is `ok`, no model implicit in return type).
    org_resource_model = "App"

    class Arguments:
        id = graphene.ID(required=True)
        immediately = graphene.Boolean(default_value=False)

    ok = graphene.Boolean()
    app = graphene.Field(DeletedAppType)

    @classmethod
    def mutate(cls, root, info, id, immediately=False):
        user = info.context.user
        app = App.objects.get(id=id)

        if not user_can_access_app(user.userId, app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_has_permission(
            info.context.user, "delete", "Apps", app.organisation
        ):
            raise GraphQLError("You don't have permission to delete Apps")

        try:
            schedule_app_deletion(app, immediately=bool(immediately))
        except ResourceDeletionError as e:
            raise GraphQLError(str(e))

        _log_app_deletion_requested(info, app)
        if app.skip_grace_period:
            transaction.on_commit(lambda: enqueue_app_purge(app.id))

        return DeleteAppMutation(ok=True, app=app)


class DeleteAppNowMutation(graphene.Mutation):
    """Delete an app that is scheduled for deletion without waiting for the
    rest of its grace period. It can no longer be restored."""

    org_resource_model = "App"

    class Arguments:
        id = graphene.ID(required=True)

    app = graphene.Field(DeletedAppType)

    @classmethod
    def mutate(cls, root, info, id):
        user = info.context.user
        # all_objects: an app pending deletion is hidden from App.objects.
        app = App.all_objects.get(id=id)

        if not user_can_access_app(user.userId, app.id, include_deleted=True):
            raise GraphQLError("You don't have access to this app")

        if not user_can_delete_app(user, app):
            raise GraphQLError("You don't have permission to delete Apps")

        try:
            app = delete_app_now(app.id)
        except ResourceDeletionError as e:
            raise GraphQLError(str(e))

        _log_app_deletion_requested(info, app)
        transaction.on_commit(lambda: enqueue_app_purge(app.id))

        return DeleteAppNowMutation(app=app)


class RestoreAppMutation(graphene.Mutation):
    """Cancel an app's pending deletion before the grace period ends, or later
    while a credential that can't be revoked blocks the purge."""

    org_resource_model = "App"

    class Arguments:
        id = graphene.ID(required=True)

    app = graphene.Field(AppType)

    @classmethod
    def mutate(cls, root, info, id):
        user = info.context.user
        # all_objects: an app pending deletion is hidden from App.objects.
        app = App.all_objects.get(id=id)

        if not user_can_access_app(user.userId, app.id, include_deleted=True):
            raise GraphQLError("You don't have access to this app")

        # Whoever may delete an app may undo the deletion.
        if not user_can_delete_app(user, app):
            raise GraphQLError("You don't have permission to restore Apps")

        try:
            # In one transaction with queuing its follow-up. If that can't be
            # queued, the restore is rolled back and can be tried again,
            # rather than left without its syncs and rotations.
            with transaction.atomic():
                app = restore_app(app.id)
                try:
                    enqueue_app_restored(app.id)
                except Exception:
                    logger.exception("Failed to queue the restore of app %s", app.id)
                    raise ResourceDeletionError(
                        "This app could not be restored right now. Try again "
                        "in a few minutes."
                    )
        except ResourceDeletionError as e:
            raise GraphQLError(str(e))

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(
            info, organisation=app.organisation
        )
        ip_address, user_agent = get_resolver_request_meta(info.context)
        log_audit_event(
            organisation=app.organisation,
            event_type="U",
            resource_type="app",
            resource_id=app.id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": app.name},
            description=f"Restored app '{app.name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return RestoreAppMutation(app=app)


class AppMemberInputType(graphene.InputObjectType):
    member_id = graphene.ID(required=True)
    member_type = MemberType(required=False, default_value=MemberType.USER)
    env_keys = graphene.List(EnvironmentKeyInput, required=True)


class BulkAddAppMembersMutation(graphene.Mutation):
    class Arguments:
        app_id = graphene.ID(required=True)
        members = graphene.List(AppMemberInputType, required=True)

    app = graphene.Field(AppType)

    @classmethod
    def mutate(cls, root, info, app_id, members):
        user = info.context.user
        app = App.objects.get(id=app_id)

        if not user_can_access_app(user.userId, app.id):
            raise GraphQLError("You don't have access to this app")

        validated_members = []
        for member_input in members:
            member_id = member_input.member_id
            member_type = member_input.member_type

            if member_type == MemberType.AGENT:
                raise GraphQLError("Agents cannot be app members")
            if member_type not in (MemberType.USER, MemberType.SERVICE):
                raise GraphQLError("Invalid member type")

            if member_type == MemberType.USER:
                permission_key = "Members"
            else:
                permission_key = "ServiceAccounts"

            if not user_has_permission(
                user, "create", permission_key, app.organisation, True, app=app
            ):
                raise GraphQLError(
                    f"You don't have permission to add {member_type.lower()}s to this App"
                )

            if member_type == MemberType.USER:
                member = OrganisationMember.objects.get(
                    id=member_id,
                    organisation=app.organisation,
                    deleted_at=None,
                )
            else:
                member = ServiceAccount.objects.get(
                    id=member_id,
                    organisation=app.organisation,
                    deleted_at=None,
                )

            validated_env_keys = validate_member_environment_keys(
                app, member, member_input.env_keys
            )
            validated_members.append(
                (member_input, member_type, member, validated_env_keys)
            )

        check_caller_can_grant_environments(
            user,
            app.organisation,
            [env for _, _, _, vks in validated_members for _, env in vks],
        )

        # Preflight the entire batch before entering one all-or-nothing write.
        with transaction.atomic():
            for _, member_type, member, validated_env_keys in validated_members:
                if member_type == MemberType.USER:
                    app.members.add(member)
                else:
                    app.service_accounts.add(member)

                for key, environment in validated_env_keys:
                    defaults = {
                        "wrapped_seed": key.wrapped_seed,
                        "wrapped_salt": key.wrapped_salt,
                        "identity_key": key.identity_key,
                    }

                    condition = {
                        "environment": environment,
                        "user": member if member_type == MemberType.USER else None,
                        "service_account": (
                            member if member_type == MemberType.SERVICE else None
                        ),
                    }

                    env_key = _upsert_active_env_key(condition, defaults)
                    # Track the grant so removing an unrelated team grant
                    # later doesn't orphan-delete this key.
                    EnvironmentKeyGrant.objects.get_or_create(
                        environment_key=env_key,
                        grant_type="individual",
                        team=None,
                    )

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(
            info, organisation=app.organisation
        )
        ip_address, user_agent = get_resolver_request_meta(info.context)

        # Build per-member details with names and env scopes
        members_detail = []
        for member_input, member_type, member, validated_env_keys in validated_members:
            mid = member_input.member_id
            env_names = sorted(
                environment.name for _, environment in validated_env_keys
            )
            if member_type == MemberType.USER:
                member_name = get_member_display_name(member)
            else:
                member_name = member.name
            members_detail.append(
                {
                    "id": str(mid),
                    "name": member_name,
                    "type": (
                        member_type.value
                        if hasattr(member_type, "value")
                        else str(member_type)
                    ),
                    "env_scope": env_names,
                }
            )

        log_audit_event(
            organisation=app.organisation,
            event_type="A",
            resource_type="app",
            resource_id=app.id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": app.name},
            new_values={"members_added": members_detail},
            description=(
                f"Added {members_detail[0]['name']} to app '{app.name}'"
                if len(members_detail) == 1
                else f"Added {len(members_detail)} members to app '{app.name}'"
            ),
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return BulkAddAppMembersMutation(app=app)


class AddAppMemberMutation(graphene.Mutation):
    class Arguments:
        member_id = graphene.ID()
        app_id = graphene.ID()
        env_keys = graphene.List(EnvironmentKeyInput)
        member_type = MemberType(required=False)

    app = graphene.Field(AppType)

    @classmethod
    def mutate(
        cls, root, info, member_id, app_id, env_keys, member_type=MemberType.USER
    ):
        if member_type == MemberType.AGENT:
            raise GraphQLError("Agents cannot be app members")
        if member_type not in (MemberType.USER, MemberType.SERVICE):
            raise GraphQLError("Invalid member type")

        user = info.context.user
        app = App.objects.get(id=app_id)

        if member_type == MemberType.USER:
            permission_key = "Members"
        else:
            permission_key = "ServiceAccounts"

        if not user_has_permission(
            info.context.user, "create", permission_key, app.organisation, True, app=app
        ):
            raise GraphQLError("You don't have permission to add members to this App")

        if not user_can_access_app(user.userId, app.id):
            raise GraphQLError("You don't have access to this app")

        if member_type == MemberType.USER:
            member = OrganisationMember.objects.get(
                id=member_id,
                organisation=app.organisation,
                deleted_at=None,
            )
        else:
            member = ServiceAccount.objects.get(
                id=member_id,
                organisation=app.organisation,
                deleted_at=None,
            )

        validated_env_keys = validate_member_environment_keys(app, member, env_keys)

        check_caller_can_grant_environments(
            user, app.organisation, [env for _, env in validated_env_keys]
        )

        # Atomic so a mid-loop failure can't leave the M2M row
        # without env keys — that combo would short-circuit
        # _check_app_permission past any team role override.
        with transaction.atomic():
            if member_type == MemberType.USER:
                app.members.add(member)
            else:
                app.service_accounts.add(member)

            for key, environment in validated_env_keys:
                defaults = {
                    "wrapped_seed": key.wrapped_seed,
                    "wrapped_salt": key.wrapped_salt,
                    "identity_key": key.identity_key,
                }

                condition = {
                    "environment": environment,
                    "user": member if member_type == MemberType.USER else None,
                    "service_account": (
                        member if member_type == MemberType.SERVICE else None
                    ),
                }

                env_key = _upsert_active_env_key(condition, defaults)
                # Track the grant so removing an unrelated team grant
                # later doesn't orphan-delete this key.
                EnvironmentKeyGrant.objects.get_or_create(
                    environment_key=env_key,
                    grant_type="individual",
                    team=None,
                )

        # Resolve member name and initial env scope for audit log
        if member_type == MemberType.USER:
            member_name = get_member_display_name(member)
        else:
            member_name = member.name

        env_names = sorted(environment.name for _, environment in validated_env_keys)

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=app.organisation)
        ip_address, user_agent = get_resolver_request_meta(info.context)
        log_audit_event(
            organisation=app.organisation,
            event_type="A",
            resource_type="app",
            resource_id=app.id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": app.name},
            new_values={
                "members_added": [{
                    "id": str(member_id),
                    "name": member_name,
                    "type": member_type.value if hasattr(member_type, 'value') else str(member_type),
                    "env_scope": env_names,
                }],
            },
            description=f"Added {member_name} to app '{app.name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return AddAppMemberMutation(app=app)


class RemoveAppMemberMutation(graphene.Mutation):
    class Arguments:
        member_id = graphene.ID()
        app_id = graphene.ID()
        member_type = MemberType(required=False)  # Add member_type argument

    app = graphene.Field(AppType)

    @classmethod
    def mutate(cls, root, info, member_id, app_id, member_type=MemberType.USER):
        if member_type == MemberType.AGENT:
            raise GraphQLError("Agents cannot be app members")
        if member_type not in (MemberType.USER, MemberType.SERVICE):
            raise GraphQLError("Invalid member type")

        user = info.context.user
        app = App.objects.get(id=app_id)

        if member_type == MemberType.USER:
            permission_key = "Members"
        else:
            permission_key = "ServiceAccounts"

        if not user_has_permission(
            info.context.user, "delete", permission_key, app.organisation, True, app=app
        ):
            raise GraphQLError(
                f"You don't have permission to remove {permission_key} from this App"
            )

        if not user_can_access_app(user.userId, app.id):
            raise GraphQLError("You don't have access to this app")

        member = None
        if member_type == MemberType.USER:
            member = OrganisationMember.objects.get(id=member_id)
        elif member_type == MemberType.SERVICE:
            member = ServiceAccount.objects.get(id=member_id)

        if not member:
            raise GraphQLError("Invalid member type or ID")

        if member_type == MemberType.USER and role_has_global_access(member.role):
            raise GraphQLError(
                "Access cannot be changed for members with a global access role."
            )

        # Capture member name and env scope before removal
        if member_type == MemberType.USER:
            member_name = get_member_display_name(member)
            env_scope_qs = EnvironmentKey.objects.filter(environment__app=app, user_id=member_id)
        else:
            member_name = member.name
            env_scope_qs = EnvironmentKey.objects.filter(environment__app=app, service_account_id=member_id)

        env_names = sorted(
            Environment.objects.filter(
                id__in=env_scope_qs.values_list("environment_id", flat=True)
            ).values_list("name", flat=True)
        )

        if member_type == MemberType.USER:
            if member not in app.members.all():
                raise GraphQLError("This user is not a member of this app")

            app.members.remove(member)
            _revoke_individual_keys_for_app(app, user_id=member_id)

        elif member_type == MemberType.SERVICE:
            if member not in app.service_accounts.all():
                raise GraphQLError("This service account is not a member of this app")

            app.service_accounts.remove(member)
            _revoke_individual_keys_for_app(app, service_account_id=member_id)

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=app.organisation)
        ip_address, user_agent = get_resolver_request_meta(info.context)
        log_audit_event(
            organisation=app.organisation,
            event_type="A",
            resource_type="app",
            resource_id=app.id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": app.name},
            old_values={
                "members_removed": [{
                    "id": str(member_id),
                    "name": member_name,
                    "type": member_type.value if hasattr(member_type, 'value') else str(member_type),
                    "env_scope": env_names,
                }],
            },
            description=f"Removed {member_name} from app '{app.name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return RemoveAppMemberMutation(app=app)
