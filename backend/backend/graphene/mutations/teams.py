import graphene
from graphql import GraphQLError
from django.db import transaction
from django.utils import timezone
from api.models import (
    App,
    Environment,
    Organisation,
    OrganisationMember,
    Role,
    ServiceAccount,
    Team,
    TeamAppEnvironment,
    TeamMembership,
)
from api.utils.access.permissions import (
    role_assignment_error,
    role_has_global_access,
    user_can_access_app,
    user_can_access_environment,
    user_has_permission,
    user_is_org_member,
    user_is_team_member,
)
from api.utils.audit_logging import (
    audit_team_cascade_sas,
    get_actor_info_from_graphql,
    get_member_display_name,
    log_audit_event,
)
from api.utils.keys import (
    provision_team_environment_keys,
    revoke_team_environment_keys,
)
from api.utils.rest import get_resolver_request_meta
from backend.quotas import can_use_teams
from backend.graphene.types import TeamType, MemberType


def _get_org_member(user, org):
    """Get the requesting user's OrganisationMember."""
    return OrganisationMember.objects.get(user=user, organisation=org, deleted_at=None)


def _check_team_membership(user, team):
    """Verify the user is a member of the team or has global access (Owner/Admin)."""
    if not user_is_team_member(user.userId, team.id):
        raise GraphQLError("You don't have access to this team")


def _is_team_owner(user, team):
    """Check if the user is the owner of the team."""
    if team.owner is None:
        return False
    return team.owner.user_id == user.userId


def _check_override_ceiling(org_member, role):
    """A role override must be within the setter's own grant ceiling."""
    assignment_error = role_assignment_error([org_member.role], role)
    if assignment_error:
        raise GraphQLError(assignment_error)


def _check_env_grant_access(user, org_member, app, env_ids):
    """The server wraps team env keys, so callers may only grant envs they hold."""
    if role_has_global_access(org_member.role):
        return
    for env_id in env_ids:
        if not user_can_access_environment(user.userId, env_id):
            raise GraphQLError(
                f"You don't have access to one or more environments in app '{app.name}'"
            )


class CreateTeamMutation(graphene.Mutation):
    class Arguments:
        organisation_id = graphene.ID(required=True)
        name = graphene.String(required=True)
        description = graphene.String(required=False)
        member_role_id = graphene.ID(required=False)
        service_account_role_id = graphene.ID(required=False)

    team = graphene.Field(TeamType)

    @classmethod
    @transaction.atomic
    def mutate(
        cls,
        root,
        info,
        organisation_id,
        name,
        description=None,
        member_role_id=None,
        service_account_role_id=None,
    ):
        user = info.context.user
        org = Organisation.objects.get(id=organisation_id)

        if not user_is_org_member(user.userId, organisation_id):
            raise GraphQLError("You don't have access to this organisation")

        if not user_has_permission(user, "create", "Teams", org):
            raise GraphQLError("You don't have permission to create Teams")

        if not can_use_teams(org):
            raise GraphQLError(
                "Teams require a Pro or Enterprise plan. Please upgrade to use this feature."
            )

        if not name or not name.strip():
            raise GraphQLError("Team name cannot be blank")
        if len(name) > 64:
            raise GraphQLError("Team name cannot exceed 64 characters")

        if description is not None and len(description) > 500:
            raise GraphQLError("Team description cannot exceed 500 characters")

        member_role = None
        if member_role_id:
            member_role = Role.objects.get(id=member_role_id, organisation=org)

        sa_role = None
        if service_account_role_id:
            sa_role = Role.objects.get(id=service_account_role_id, organisation=org)

        org_member = _get_org_member(user, org)

        for override in (member_role, sa_role):
            if override is not None:
                _check_override_ceiling(org_member, override)

        team = Team.objects.create(
            name=name.strip(),
            description=description,
            organisation=org,
            member_role=member_role,
            service_account_role=sa_role,
            owner=org_member,
            created_by=org_member,
        )

        # Auto-add the creator as a team member
        TeamMembership.objects.create(team=team, org_member=org_member)

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=org)
        ip_address, user_agent = get_resolver_request_meta(info.context)
        new_values = {"name": team.name}
        if team.description:
            new_values["description"] = team.description
        if member_role is not None:
            new_values["member_role"] = member_role.name
        if sa_role is not None:
            new_values["service_account_role"] = sa_role.name
        log_audit_event(
            organisation=org,
            event_type="C",
            resource_type="team",
            resource_id=team.id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": team.name},
            new_values=new_values,
            description=f"Created team '{team.name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return CreateTeamMutation(team=team)


class UpdateTeamMutation(graphene.Mutation):
    class Arguments:
        team_id = graphene.ID(required=True)
        name = graphene.String(required=False)
        description = graphene.String(required=False)
        member_role_id = graphene.ID(required=False)
        service_account_role_id = graphene.ID(required=False)

    team = graphene.Field(TeamType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        team_id,
        name=None,
        description=None,
        member_role_id=None,
        service_account_role_id=None,
    ):
        user = info.context.user
        team = Team.objects.get(id=team_id, deleted_at__isnull=True)
        org = team.organisation

        if not user_is_org_member(user.userId, org.id):
            raise GraphQLError("You don't have access to this organisation")

        if not user_has_permission(user, "update", "Teams", org):
            raise GraphQLError("You don't have permission to update Teams")

        _check_team_membership(user, team)

        if team.is_scim_managed and (name is not None or description is not None):
            raise GraphQLError(
                "Name and description of SCIM-managed teams cannot be changed from the console"
            )

        org_member = _get_org_member(user, org)

        old_values = {}
        new_values = {}

        if name is not None:
            if not name or not name.strip():
                raise GraphQLError("Team name cannot be blank")
            if len(name) > 64:
                raise GraphQLError("Team name cannot exceed 64 characters")
            stripped = name.strip()
            if stripped != team.name:
                old_values["name"] = team.name
                new_values["name"] = stripped
            team.name = stripped

        if description is not None:
            if len(description) > 500:
                raise GraphQLError("Team description cannot exceed 500 characters")
            if description != (team.description or ""):
                old_values["description"] = team.description or ""
                new_values["description"] = description
            team.description = description

        if member_role_id is not None:
            new_role = (
                None
                if member_role_id == ""
                else Role.objects.get(id=member_role_id, organisation=org)
            )
            if (team.member_role_id or None) != (new_role.id if new_role else None):
                if new_role is not None:
                    _check_override_ceiling(org_member, new_role)
                old_values["member_role"] = (
                    team.member_role.name if team.member_role else None
                )
                new_values["member_role"] = new_role.name if new_role else None
            team.member_role = new_role

        if service_account_role_id is not None:
            new_sa_role = (
                None
                if service_account_role_id == ""
                else Role.objects.get(id=service_account_role_id, organisation=org)
            )
            if (team.service_account_role_id or None) != (
                new_sa_role.id if new_sa_role else None
            ):
                if new_sa_role is not None:
                    _check_override_ceiling(org_member, new_sa_role)
                old_values["service_account_role"] = (
                    team.service_account_role.name
                    if team.service_account_role
                    else None
                )
                new_values["service_account_role"] = (
                    new_sa_role.name if new_sa_role else None
                )
            team.service_account_role = new_sa_role

        team.save()

        if old_values or new_values:
            actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=org)
            ip_address, user_agent = get_resolver_request_meta(info.context)
            log_audit_event(
                organisation=org,
                event_type="U",
                resource_type="team",
                resource_id=team.id,
                actor_type=actor_type,
                actor_id=actor_id,
                actor_metadata=actor_metadata,
                resource_metadata={"name": team.name},
                old_values=old_values or None,
                new_values=new_values or None,
                description=f"Updated team '{team.name}'",
                ip_address=ip_address,
                user_agent=user_agent,
            )

        return UpdateTeamMutation(team=team)


class TransferTeamOwnershipMutation(graphene.Mutation):
    class Arguments:
        team_id = graphene.ID(required=True)
        new_owner_id = graphene.ID(required=True)

    team = graphene.Field(TeamType)

    @classmethod
    def mutate(cls, root, info, team_id, new_owner_id):
        user = info.context.user
        team = Team.objects.get(id=team_id, deleted_at__isnull=True)
        org = team.organisation

        if not user_is_org_member(user.userId, org.id):
            raise GraphQLError("You don't have access to this organisation")

        org_member = _get_org_member(user, org)

        # Only the current team owner or global access users can transfer ownership
        is_owner = team.owner_id is not None and team.owner_id == org_member.id
        if not is_owner and not role_has_global_access(org_member.role):
            raise GraphQLError(
                "Only the team owner or organisation admins can transfer team ownership"
            )

        # Validate the new owner is a team member
        new_owner = OrganisationMember.objects.get(
            id=new_owner_id, organisation=org, deleted_at=None
        )
        if not TeamMembership.objects.filter(team=team, org_member=new_owner).exists():
            raise GraphQLError("The new owner must be a member of the team")

        prev_owner = team.owner
        team.owner = new_owner
        team.save()

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=org)
        ip_address, user_agent = get_resolver_request_meta(info.context)
        new_owner_name = get_member_display_name(new_owner)
        prev_owner_name = (
            get_member_display_name(prev_owner) if prev_owner is not None else None
        )
        log_audit_event(
            organisation=org,
            event_type="U",
            resource_type="team",
            resource_id=team.id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": team.name},
            old_values={
                "owner": (
                    {"id": str(prev_owner.id), "name": prev_owner_name}
                    if prev_owner is not None
                    else None
                )
            },
            new_values={
                "owner": {"id": str(new_owner.id), "name": new_owner_name}
            },
            description=f"Transferred ownership of team '{team.name}' to {new_owner_name}",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return TransferTeamOwnershipMutation(team=team)


class DeleteTeamMutation(graphene.Mutation):
    class Arguments:
        team_id = graphene.ID(required=True)

    ok = graphene.Boolean()

    @classmethod
    @transaction.atomic
    def mutate(cls, root, info, team_id):
        user = info.context.user
        team = Team.objects.get(id=team_id, deleted_at__isnull=True)
        org = team.organisation

        if not user_is_org_member(user.userId, org.id):
            raise GraphQLError("You don't have access to this organisation")

        if not user_has_permission(user, "delete", "Teams", org):
            raise GraphQLError("You don't have permission to delete Teams")

        if team.is_scim_managed:
            raise GraphQLError(
                "This team is managed by SCIM and cannot be manually deleted"
            )

        _check_team_membership(user, team)

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=org)
        ip_address, user_agent = get_resolver_request_meta(info.context)

        audit_team_cascade_sas(
            team, actor_type, actor_id, actor_metadata, ip_address, user_agent
        )

        # Revoke all team environment key grants
        revoke_team_environment_keys(team)

        # Soft-delete team-owned service accounts and their tokens
        now = timezone.now()
        # sa.delete() applies the soft-delete cascade (tokens +
        # EnvironmentKey wiping) defined on the model.
        for sa in ServiceAccount.objects.filter(team=team, deleted_at__isnull=True):
            sa.delete()

        team_name = team.name
        team_id_str = str(team.id)
        team.deleted_at = timezone.now()
        team.save()

        log_audit_event(
            organisation=org,
            event_type="D",
            resource_type="team",
            resource_id=team_id_str,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": team_name},
            description=f"Deleted team '{team_name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return DeleteTeamMutation(ok=True)


class AddTeamMembersMutation(graphene.Mutation):
    class Arguments:
        team_id = graphene.ID(required=True)
        member_ids = graphene.List(graphene.NonNull(graphene.ID), required=True)
        member_type = MemberType(required=False, default_value=MemberType.USER)

    team = graphene.Field(TeamType)

    @classmethod
    @transaction.atomic
    def mutate(cls, root, info, team_id, member_ids, member_type=MemberType.USER):
        if member_type == MemberType.AGENT:
            raise GraphQLError("Agents cannot be team members")

        user = info.context.user
        team = Team.objects.get(id=team_id, deleted_at__isnull=True)
        org = team.organisation

        if not user_is_org_member(user.userId, org.id):
            raise GraphQLError("You don't have access to this organisation")

        if not user_has_permission(user, "update", "Teams", org):
            raise GraphQLError("You don't have permission to manage Teams")

        _check_team_membership(user, team)

        if team.is_scim_managed and member_type == MemberType.USER:
            raise GraphQLError(
                "This team is managed by SCIM. Members cannot be manually added."
            )

        new_memberships = []
        added_detail = []
        for mid in member_ids:
            if member_type == MemberType.USER:
                member = OrganisationMember.objects.get(
                    id=mid, organisation=org, deleted_at=None
                )
                if TeamMembership.objects.filter(team=team, org_member=member).exists():
                    continue
                tm = TeamMembership.objects.create(team=team, org_member=member)
                added_detail.append(
                    {
                        "id": str(member.id),
                        "name": get_member_display_name(member),
                        "type": "user",
                    }
                )
            else:
                sa = ServiceAccount.objects.get(
                    id=mid, organisation=org, deleted_at=None
                )
                # Block attaching a team-owned SA to a different team —
                # would silently grant the owning team's handlers access
                # to this team's secrets via the SA's tokens, a cross-team
                # exfiltration channel that bypasses the team's auditing.
                if sa.team_id is not None and sa.team_id != team.id:
                    raise GraphQLError(
                        "This service account is owned by another team and cannot be added."
                    )
                if TeamMembership.objects.filter(
                    team=team, service_account=sa
                ).exists():
                    continue
                tm = TeamMembership.objects.create(team=team, service_account=sa)
                added_detail.append(
                    {"id": str(sa.id), "name": sa.name, "type": "service"}
                )
            new_memberships.append(tm)

        # Provision environment keys for new members on all team apps
        if new_memberships:
            app_ids = (
                TeamAppEnvironment.objects.filter(team=team)
                .values_list("app_id", flat=True)
                .distinct()
            )
            # A filter, not a get per ID: apps pending deletion are left out.
            for app in App.objects.filter(id__in=app_ids, sse_enabled=True):
                provision_team_environment_keys(team, app, members=new_memberships)

        if added_detail:
            actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=org)
            ip_address, user_agent = get_resolver_request_meta(info.context)
            if len(added_detail) == 1:
                desc = (
                    f"Added {added_detail[0]['name']} to team '{team.name}'"
                )
            else:
                desc = f"Added {len(added_detail)} members to team '{team.name}'"
            log_audit_event(
                organisation=org,
                event_type="U",
                resource_type="team",
                resource_id=team.id,
                actor_type=actor_type,
                actor_id=actor_id,
                actor_metadata=actor_metadata,
                resource_metadata={"name": team.name},
                new_values={"members_added": added_detail},
                description=desc,
                ip_address=ip_address,
                user_agent=user_agent,
            )

        return AddTeamMembersMutation(team=team)


class RemoveTeamMemberMutation(graphene.Mutation):
    class Arguments:
        team_id = graphene.ID(required=True)
        member_id = graphene.ID(required=True)
        member_type = MemberType(required=False, default_value=MemberType.USER)

    team = graphene.Field(TeamType)

    @classmethod
    @transaction.atomic
    def mutate(cls, root, info, team_id, member_id, member_type=MemberType.USER):
        if member_type == MemberType.AGENT:
            raise GraphQLError("Agents cannot be team members")

        user = info.context.user
        team = Team.objects.get(id=team_id, deleted_at__isnull=True)
        org = team.organisation

        if not user_is_org_member(user.userId, org.id):
            raise GraphQLError("You don't have access to this organisation")

        if not user_has_permission(user, "update", "Teams", org):
            raise GraphQLError("You don't have permission to manage Teams")

        _check_team_membership(user, team)

        if team.is_scim_managed and member_type == MemberType.USER:
            raise GraphQLError(
                "This team is managed by SCIM. Members cannot be manually removed."
            )

        if member_type == MemberType.USER:
            member = OrganisationMember.objects.get(id=member_id, deleted_at=None)
            membership = TeamMembership.objects.get(team=team, org_member=member)
            revoke_team_environment_keys(team, member=member)
            removed_detail = {
                "id": str(member.id),
                "name": get_member_display_name(member),
                "type": "user",
            }
        else:
            member = ServiceAccount.objects.get(id=member_id, deleted_at=None)
            # Block removing a team-owned SA from its owning team
            if member.team_id == team.id:
                raise GraphQLError(
                    "This service account is owned by this team and cannot be removed."
                )
            membership = TeamMembership.objects.get(team=team, service_account=member)
            revoke_team_environment_keys(team, member=member)
            removed_detail = {
                "id": str(member.id),
                "name": member.name,
                "type": "service",
            }

        membership.delete()

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=org)
        ip_address, user_agent = get_resolver_request_meta(info.context)
        log_audit_event(
            organisation=org,
            event_type="U",
            resource_type="team",
            resource_id=team.id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": team.name},
            old_values={"members_removed": [removed_detail]},
            description=f"Removed {removed_detail['name']} from team '{team.name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return RemoveTeamMemberMutation(team=team)


class AppEnvironmentInput(graphene.InputObjectType):
    app_id = graphene.ID(required=True)
    env_ids = graphene.List(graphene.NonNull(graphene.ID), required=True)


class AddTeamAppsMutation(graphene.Mutation):
    class Arguments:
        team_id = graphene.ID(required=True)
        app_envs = graphene.List(graphene.NonNull(AppEnvironmentInput), required=True)

    team = graphene.Field(TeamType)

    @classmethod
    @transaction.atomic
    def mutate(cls, root, info, team_id, app_envs):
        user = info.context.user
        team = Team.objects.get(id=team_id, deleted_at__isnull=True)
        org = team.organisation

        if not user_is_org_member(user.userId, org.id):
            raise GraphQLError("You don't have access to this organisation")

        if not user_has_permission(user, "update", "Teams", org):
            raise GraphQLError("You don't have permission to manage Teams")

        _check_team_membership(user, team)

        org_member = _get_org_member(user, org)

        apps_added = []
        for app_env in app_envs:
            app = App.objects.get(id=app_env.app_id, organisation=org)

            # Check app-level Teams permission (team creators always have access)
            if not _is_team_owner(user, team) and not user_has_permission(
                user, "create", "Teams", org, is_app_resource=True, app=app
            ):
                raise GraphQLError(
                    f"You don't have permission to add teams to app '{app.name}'"
                )

            # Actor must have access to the app
            if not user_can_access_app(user.userId, app.id):
                raise GraphQLError(f"You don't have access to app '{app.name}'")

            # Team access requires SSE
            if not app.sse_enabled:
                raise GraphQLError(
                    f"App '{app.name}' does not have server-side encryption enabled. "
                    "Team-based access requires SSE."
                )

            environments = [
                Environment.objects.get(id=env_id, app=app)
                for env_id in app_env.env_ids
            ]
            _check_env_grant_access(
                user, org_member, app, [env.id for env in environments]
            )

            env_names = []
            for env in environments:
                TeamAppEnvironment.objects.get_or_create(
                    team=team, app=app, environment=env
                )
                env_names.append(env.name)

            # Provision keys for all team members
            provision_team_environment_keys(team, app)

            apps_added.append(
                {
                    "id": str(app.id),
                    "name": app.name,
                    "env_scope": sorted(env_names),
                }
            )

        if apps_added:
            actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=org)
            ip_address, user_agent = get_resolver_request_meta(info.context)
            if len(apps_added) == 1:
                desc = (
                    f"Granted team '{team.name}' access to app "
                    f"'{apps_added[0]['name']}'"
                )
            else:
                desc = (
                    f"Granted team '{team.name}' access to {len(apps_added)} apps"
                )
            log_audit_event(
                organisation=org,
                event_type="U",
                resource_type="team",
                resource_id=team.id,
                actor_type=actor_type,
                actor_id=actor_id,
                actor_metadata=actor_metadata,
                resource_metadata={"name": team.name},
                new_values={"apps_added": apps_added},
                description=desc,
                ip_address=ip_address,
                user_agent=user_agent,
            )

        return AddTeamAppsMutation(team=team)


class RemoveTeamAppMutation(graphene.Mutation):
    class Arguments:
        team_id = graphene.ID(required=True)
        app_id = graphene.ID(required=True)

    team = graphene.Field(TeamType)

    @classmethod
    @transaction.atomic
    def mutate(cls, root, info, team_id, app_id):
        user = info.context.user
        team = Team.objects.get(id=team_id, deleted_at__isnull=True)
        org = team.organisation

        if not user_is_org_member(user.userId, org.id):
            raise GraphQLError("You don't have access to this organisation")

        if not user_has_permission(user, "update", "Teams", org):
            raise GraphQLError("You don't have permission to manage Teams")

        _check_team_membership(user, team)

        app = App.objects.get(id=app_id, organisation=org)

        # Check app-level Teams permission (team creators always have access)
        if not _is_team_owner(user, team) and not user_has_permission(
            user, "delete", "Teams", org, is_app_resource=True, app=app
        ):
            raise GraphQLError(
                "You don't have permission to remove teams from this app"
            )

        prev_env_names = sorted(
            TeamAppEnvironment.objects.filter(team=team, app=app).values_list(
                "environment__name", flat=True
            )
        )

        # Revoke grants before removing the app-env links
        revoke_team_environment_keys(team, app=app)

        TeamAppEnvironment.objects.filter(team=team, app=app).delete()

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=org)
        ip_address, user_agent = get_resolver_request_meta(info.context)
        log_audit_event(
            organisation=org,
            event_type="U",
            resource_type="team",
            resource_id=team.id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": team.name},
            old_values={
                "apps_removed": [
                    {
                        "id": str(app.id),
                        "name": app.name,
                        "env_scope": prev_env_names,
                    }
                ]
            },
            description=f"Revoked team '{team.name}' access to app '{app.name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return RemoveTeamAppMutation(team=team)


class UpdateTeamAppEnvironmentsMutation(graphene.Mutation):
    class Arguments:
        team_id = graphene.ID(required=True)
        app_id = graphene.ID(required=True)
        env_ids = graphene.List(graphene.NonNull(graphene.ID), required=True)

    team = graphene.Field(TeamType)

    @classmethod
    @transaction.atomic
    def mutate(cls, root, info, team_id, app_id, env_ids):
        user = info.context.user
        team = Team.objects.get(id=team_id, deleted_at__isnull=True)
        org = team.organisation

        if not user_is_org_member(user.userId, org.id):
            raise GraphQLError("You don't have access to this organisation")

        if not user_has_permission(user, "update", "Teams", org):
            raise GraphQLError("You don't have permission to manage Teams")

        _check_team_membership(user, team)

        app = App.objects.get(id=app_id, organisation=org)

        # Check app-level Teams permission (team creators always have access)
        if not _is_team_owner(user, team) and not user_has_permission(
            user, "update", "Teams", org, is_app_resource=True, app=app
        ):
            raise GraphQLError(
                "You don't have permission to manage team environments for this app"
            )

        if not user_can_access_app(user.userId, app.id):
            raise GraphQLError("You don't have access to this app")

        if not app.sse_enabled:
            raise GraphQLError("Team-based access requires server-side encryption.")

        # Determine which environments to add/remove. Those pending deletion
        # count as current: they can't be in the new scope, and access
        # dropped here must not come back with a restore.
        current_env_ids = set(
            TeamAppEnvironment.objects.filter(team=team, app=app).values_list(
                "environment_id", flat=True
            )
        )
        new_env_ids = set(env_ids)

        # Validate all new env_ids belong to this app
        valid_env_ids = set(
            Environment.objects.filter(id__in=new_env_ids, app=app).values_list(
                "id", flat=True
            )
        )
        invalid = new_env_ids - valid_env_ids
        if invalid:
            raise GraphQLError("Some environment IDs do not belong to this app")

        _check_env_grant_access(user, _get_org_member(user, org), app, valid_env_ids)

        to_remove = current_env_ids - new_env_ids
        to_add = new_env_ids - current_env_ids

        old_env_names = sorted(
            Environment.all_objects.filter(id__in=current_env_ids).values_list(
                "name", flat=True
            )
        )

        # Remove environments no longer in scope
        if to_remove:
            envs_to_remove = Environment.all_objects.filter(id__in=to_remove)
            revoke_team_environment_keys(team, app=app, environments=envs_to_remove)
            TeamAppEnvironment.objects.filter(
                team=team, app=app, environment_id__in=to_remove
            ).delete()

        # Add new environments
        for env_id in to_add:
            env = Environment.objects.get(id=env_id, app=app)
            TeamAppEnvironment.objects.get_or_create(
                team=team, app=app, environment=env
            )

        # Provision keys for newly added environments
        if to_add:
            provision_team_environment_keys(team, app)

        if to_add or to_remove:
            new_env_names = sorted(
                Environment.objects.filter(id__in=new_env_ids).values_list(
                    "name", flat=True
                )
            )
            actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=org)
            ip_address, user_agent = get_resolver_request_meta(info.context)
            log_audit_event(
                organisation=org,
                event_type="U",
                resource_type="team",
                resource_id=team.id,
                actor_type=actor_type,
                actor_id=actor_id,
                actor_metadata=actor_metadata,
                resource_metadata={"name": team.name},
                old_values={
                    "app": {"id": str(app.id), "name": app.name},
                    "env_scope": old_env_names,
                },
                new_values={
                    "app": {"id": str(app.id), "name": app.name},
                    "env_scope": new_env_names,
                },
                description=(
                    f"Updated team '{team.name}' environment access "
                    f"for app '{app.name}'"
                ),
                ip_address=ip_address,
                user_agent=user_agent,
            )

        return UpdateTeamAppEnvironmentsMutation(team=team)
