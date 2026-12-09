from api.models import (
    NetworkAccessPolicy,
    Organisation,
    OrganisationMember,
    Role,
    ServiceAccount,
)
from api.utils.access.permissions import (
    _check_sa_permission,
    user_has_permission,
    user_is_org_member,
    role_grant_violations,
    role_update_grant_violations,
    _check_identity_change,
)
from api.utils.access.roles import (
    keep_stored_agent_permissions,
    normalize_custom_role_permissions,
    validate_custom_role_permissions,
)
from api.utils.agents import retire_unusable_agent_tokens
from api.utils.audit_logging import log_audit_event, get_actor_info_from_graphql
from api.utils.rest import get_resolver_request_meta
from backend.graphene.types import NetworkAccessPolicyType, RoleType, IdentityType
from api.models import Identity
from django.db import transaction
from django.utils import timezone
import graphene
from graphql import GraphQLError


def _role_ceiling_error(user, organisation, permissions, current_role=None):
    """Escalation prevention: a role may only carry permissions its author
    holds. With current_role only the permissions the edit adds are checked.
    Returns an error string, or None if within the ceiling."""
    try:
        org_member = OrganisationMember.objects.get(
            user=user, organisation=organisation, deleted_at=None
        )
    except OrganisationMember.DoesNotExist:
        return "You are not a member of this organisation"

    if current_role is not None:
        violations = role_update_grant_violations(
            org_member.role, current_role, permissions
        )
    else:
        violations = role_grant_violations(org_member.role, permissions)
    if violations:
        return (
            "You cannot grant permissions your own role does not include: "
            f"{', '.join(violations)}"
        )
    return None


class CreateCustomRoleMutation(graphene.Mutation):
    class Arguments:
        name = graphene.String()
        color = graphene.String()
        description = graphene.String()
        permissions = graphene.JSONString()
        organisation_id = graphene.ID(required=True)

    role = graphene.Field(RoleType)

    @classmethod
    def mutate(cls, root, info, name, description, color, permissions, organisation_id):
        user = info.context.user
        org = Organisation.objects.get(id=organisation_id)

        if org.plan == Organisation.FREE_PLAN:
            raise GraphQLError(
                "Custom roles are not available on your organisation's plan"
            )

        if not user_has_permission(user, "create", "Roles", org):
            raise GraphQLError(
                "You don't have the permissions required to create Roles in this organisation"
            )

        permissions = normalize_custom_role_permissions(permissions)
        permission_error = validate_custom_role_permissions(
            permissions, allow_false_global_access=True
        )
        if permission_error:
            raise GraphQLError(permission_error)

        ceiling_error = _role_ceiling_error(user, org, permissions)
        if ceiling_error:
            raise GraphQLError(ceiling_error)

        if Role.objects.filter(organisation=org, name__iexact=name).exists():
            raise GraphQLError("A role with this name already exists!")

        role = Role.objects.create(
            organisation=org,
            name=name,
            description=description,
            color=color,
            permissions=permissions,
        )

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=org)
        ip_address, user_agent = get_resolver_request_meta(info.context)
        log_audit_event(
            organisation=org,
            event_type="C",
            resource_type="role",
            resource_id=role.id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": name},
            description=f"Created role '{name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return CreateCustomRoleMutation(role=role)


class UpdateCustomRoleMutation(graphene.Mutation):
    class Arguments:
        id = graphene.ID(required=True)
        name = graphene.String()
        description = graphene.String()
        color = graphene.String()
        permissions = graphene.JSONString()

    role = graphene.Field(RoleType)

    @classmethod
    def mutate(cls, root, info, id, name, description, color, permissions):
        user = info.context.user
        # Every check that doesn't need the locked row runs first, so an
        # unauthorised caller can never lock a row in someone else's org.
        role = Role.objects.get(id=id)
        organisation = role.organisation

        if not user_has_permission(user, "update", "Roles", organisation):
            raise GraphQLError(
                "You don't have the permissions required to update Roles in this organisation"
            )

        if role.is_default:
            raise GraphQLError("Default roles cannot be modified.")

        if organisation.plan == Organisation.FREE_PLAN:
            raise GraphQLError(
                "Custom roles are not available on your organisation's plan"
            )

        permissions = normalize_custom_role_permissions(permissions)
        permission_error = validate_custom_role_permissions(
            permissions, allow_false_global_access=True
        )
        if permission_error:
            raise GraphQLError(permission_error)

        # Row lock: the delta ceiling must compare against the policy being replaced.
        with transaction.atomic():
            role = Role.objects.select_for_update().get(
                id=id, organisation=organisation
            )
            permissions = keep_stored_agent_permissions(permissions, role)

            ceiling_error = _role_ceiling_error(
                user, organisation, permissions, current_role=role
            )
            if ceiling_error:
                raise GraphQLError(ceiling_error)

            if (
                Role.objects.filter(organisation=organisation, name__iexact=name)
                .exclude(id=id)
                .exists()
            ):
                raise GraphQLError("A role with this name already exists!")

            old_values = {"name": role.name, "description": role.description, "color": role.color}

            role.name = name
            role.description = description
            role.color = color
            role.permissions = permissions
            role.save()
            # Agent tokens its holders can no longer use are retired with the
            # change, so giving the permission back does not revive them.
            retire_unusable_agent_tokens(role=role)

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=organisation)
        ip_address, user_agent = get_resolver_request_meta(info.context)
        log_audit_event(
            organisation=organisation,
            event_type="U",
            resource_type="role",
            resource_id=role.id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": name},
            old_values=old_values,
            new_values={"name": name, "description": description, "color": color},
            description=f"Updated role '{name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return UpdateCustomRoleMutation(role=role)


class DeleteCustomRoleMutation(graphene.Mutation):
    # SSO middleware reads this to resolve org from the bare `id`
    # kwarg (output is `ok`, no model implicit in return type).
    org_resource_model = "Role"

    class Arguments:
        id = graphene.ID(required=True)

    ok = graphene.Boolean()

    @classmethod
    def mutate(cls, root, info, id):
        user = info.context.user
        role = Role.objects.get(id=id)

        if not user_has_permission(user, "delete", "Roles", role.organisation):
            raise GraphQLError(
                "You don't have the permissions required to delete Roles in this organisation"
            )
        if OrganisationMember.objects.filter(role=role, deleted_at=None).exists():
            raise GraphQLError(
                "Members of your organisation are currently assigned to this role, so it cannot be deleted."
            )

        if role.is_default:
            raise GraphQLError("This is a default role and cannot be deleted!")

        role_name = role.name
        role_id = role.id
        role_org = role.organisation

        role.delete()

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=role_org)
        ip_address, user_agent = get_resolver_request_meta(info.context)
        log_audit_event(
            organisation=role_org,
            event_type="D",
            resource_type="role",
            resource_id=role_id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": role_name},
            description=f"Deleted role '{role_name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return DeleteCustomRoleMutation(ok=True)


class CreateNetworkAccessPolicyMutation(graphene.Mutation):
    class Arguments:
        name = graphene.String()
        allowed_ips = graphene.String(required=True)
        is_global = graphene.Boolean(required=True)
        organisation_id = graphene.ID(required=True)

    network_access_policy = graphene.Field(NetworkAccessPolicyType)

    @classmethod
    def mutate(cls, root, info, name, allowed_ips, is_global, organisation_id):
        user = info.context.user
        org = Organisation.objects.get(id=organisation_id)

        if not user_has_permission(user, "create", "NetworkAccessPolicies", org):
            raise GraphQLError(
                "You don't have the permissions required to create Network Access Policies in this organisation"
            )
        org_member = OrganisationMember.objects.get(
            organisation=org, user=user, deleted_at=None
        )

        policy = NetworkAccessPolicy.objects.create(
            organisation=org,
            name=name,
            allowed_ips=allowed_ips,
            is_global=is_global,
            created_by=org_member,
            updated_by=org_member,
        )

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=org)
        ip_address, user_agent = get_resolver_request_meta(info.context)
        log_audit_event(
            organisation=org,
            event_type="C",
            resource_type="policy",
            resource_id=policy.id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": name},
            description=f"Created network access policy '{name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return CreateNetworkAccessPolicyMutation(network_access_policy=policy)


class UpdatePolicyInput(graphene.InputObjectType):
    id = graphene.ID(required=True)
    name = graphene.String()
    allowed_ips = graphene.String()
    is_global = graphene.Boolean()


class UpdateNetworkAccessPolicyMutation(graphene.Mutation):
    class Arguments:
        policy_inputs = graphene.List(UpdatePolicyInput)

    network_access_policy = graphene.Field(NetworkAccessPolicyType)

    @classmethod
    def mutate(cls, root, info, policy_inputs):
        user = info.context.user

        ip_address, user_agent = get_resolver_request_meta(info.context)

        for policy_input in policy_inputs:
            policy = NetworkAccessPolicy.objects.get(id=policy_input.id)
            org_member = OrganisationMember.objects.get(
                organisation=policy.organisation, user=user, deleted_at=None
            )
            if not user_has_permission(
                user, "update", "NetworkAccessPolicies", policy.organisation
            ):
                raise GraphQLError(
                    "You don't have the permissions required to update Network Access Policies in this organisation"
                )

            # Resolve actor inside the loop — each policy belongs to a
            # specific org and the same user may be a member of multiple.
            actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(
                info, organisation=policy.organisation
            )

            old_values = {"name": policy.name, "allowed_ips": policy.allowed_ips, "is_global": policy.is_global}

            if policy_input.name is not None:
                policy.name = policy_input.name

            if policy_input.allowed_ips is not None:
                policy.allowed_ips = policy_input.allowed_ips

            if policy_input.is_global is not None:
                policy.is_global = policy_input.is_global

            policy.updated_by = org_member

            policy.save()

            log_audit_event(
                organisation=policy.organisation,
                event_type="U",
                resource_type="policy",
                resource_id=policy.id,
                actor_type=actor_type,
                actor_id=actor_id,
                actor_metadata=actor_metadata,
                resource_metadata={"name": policy.name},
                old_values=old_values,
                new_values={"name": policy.name, "allowed_ips": policy.allowed_ips, "is_global": policy.is_global},
                description=f"Updated network access policy '{policy.name}'",
                ip_address=ip_address,
                user_agent=user_agent,
            )

        return UpdateNetworkAccessPolicyMutation(network_access_policy=policy)


class DeleteNetworkAccessPolicyMutation(graphene.Mutation):
    # SSO middleware reads this to resolve org from the bare `id`
    # kwarg (output is `ok`, no model implicit in return type).
    org_resource_model = "NetworkAccessPolicy"

    class Arguments:
        id = graphene.ID(required=True)

    ok = graphene.Boolean()

    @classmethod
    def mutate(cls, root, info, id):
        user = info.context.user
        policy = NetworkAccessPolicy.objects.get(id=id)

        if not user_has_permission(
            user, "delete", "NetworkAccessPolicies", policy.organisation
        ):
            raise GraphQLError(
                "You don't have the permissions required to delete Network Access Policies in this organisation"
            )

        policy_name = policy.name
        policy_id = policy.id
        policy_org = policy.organisation

        policy.delete()

        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(info, organisation=policy_org)
        ip_address, user_agent = get_resolver_request_meta(info.context)
        log_audit_event(
            organisation=policy_org,
            event_type="D",
            resource_type="policy",
            resource_id=policy_id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_metadata=actor_metadata,
            resource_metadata={"name": policy_name},
            description=f"Deleted network access policy '{policy_name}'",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return DeleteNetworkAccessPolicyMutation(ok=True)


class CreateIdentityMutation(graphene.Mutation):
    class Arguments:
        organisation_id = graphene.ID(required=True)
        provider = graphene.String(required=True)
        name = graphene.String(required=True)
        description = graphene.String(required=False)
        trusted_principals = graphene.String(required=True)
        signature_ttl_seconds = graphene.Int(required=False)
        sts_endpoint = graphene.String(required=False)
        tenant_id = graphene.String(required=False)
        resource = graphene.String(required=False)
        token_name_pattern = graphene.String(required=False)
        default_ttl_seconds = graphene.Int(required=True)
        max_ttl_seconds = graphene.Int(required=True)

    identity = graphene.Field(IdentityType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        organisation_id,
        provider,
        name,
        trusted_principals,
        default_ttl_seconds,
        max_ttl_seconds,
        description=None,
        signature_ttl_seconds=60,
        sts_endpoint="https://sts.amazonaws.com",
        tenant_id=None,
        resource=None,
        token_name_pattern=None,
    ):
        user = info.context.user
        org = Organisation.objects.get(id=organisation_id)

        if not user_has_permission(user, "create", "ExternalIdentities", org):
            raise GraphQLError(
                "You don't have the permissions required to create identities in this organisation"
            )

        if default_ttl_seconds is not None and max_ttl_seconds is not None:
            if int(default_ttl_seconds) > int(max_ttl_seconds):
                raise GraphQLError(
                    "Default token expiry must be less than or equal to maximum token expiry"
                )

        # Store provider-specific configuration in a generic config field
        # Convert comma-separated trusted_principals to list for consistency
        trusted_list = [p.strip() for p in trusted_principals.split(",") if p.strip()]

        if provider == "azure_entra":
            if not tenant_id:
                raise GraphQLError("Tenant ID is required for Azure identity")
            if not resource:
                raise GraphQLError("Resource is required for Azure identity")

            from api.utils.identity.azure import validate_tenant_id
            try:
                validate_tenant_id(tenant_id)
            except ValueError as e:
                raise GraphQLError(str(e))

            from uuid import UUID
            for sp_id in trusted_list:
                try:
                    UUID(sp_id)
                except ValueError:
                    raise GraphQLError(f"Invalid service principal ID format: '{sp_id}'. Must be a valid UUID.")

            config = {
                "tenantId": tenant_id,
                "resource": resource,
                "allowedServicePrincipalIds": trusted_list,
            }
        else:
            from api.utils.network import validate_url_is_safe
            validate_url_is_safe(sts_endpoint)

            config = {
                "trustedPrincipals": trusted_list,
                "signatureTtlSeconds": signature_ttl_seconds,
                "stsEndpoint": sts_endpoint,
            }

        identity = Identity.objects.create(
            organisation=org,
            provider=provider,
            name=name,
            description=description,
            config=config,
            token_name_pattern=token_name_pattern,
            default_ttl_seconds=default_ttl_seconds,
            max_ttl_seconds=max_ttl_seconds,
        )

        return CreateIdentityMutation(identity=identity)


class UpdateIdentityMutation(graphene.Mutation):
    class Arguments:
        id = graphene.ID(required=True)
        name = graphene.String(required=False)
        description = graphene.String(required=False)
        trusted_principals = graphene.String(required=False)
        signature_ttl_seconds = graphene.Int(required=False)
        sts_endpoint = graphene.String(required=False)
        tenant_id = graphene.String(required=False)
        resource = graphene.String(required=False)
        token_name_pattern = graphene.String(required=False)
        default_ttl_seconds = graphene.Int(required=False)
        max_ttl_seconds = graphene.Int(required=False)

    identity = graphene.Field(IdentityType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        id,
        name=None,
        description=None,
        trusted_principals=None,
        signature_ttl_seconds=None,
        sts_endpoint=None,
        tenant_id=None,
        resource=None,
        token_name_pattern=None,
        default_ttl_seconds=None,
        max_ttl_seconds=None,
    ):
        user = info.context.user
        identity = Identity.objects.get(id=id, deleted_at=None)

        org = identity.organisation
        if not user_has_permission(user, "update", "ExternalIdentities", org):
            raise GraphQLError(
                "You don't have the permissions required to update identities in this organisation"
            )

        _check_identity_change(user, identity)

        # Update basic fields using dictionary unpacking
        basic_updates = {
            k: v
            for k, v in {
                "name": name,
                "description": description,
                "token_name_pattern": token_name_pattern,
                "default_ttl_seconds": default_ttl_seconds,
                "max_ttl_seconds": max_ttl_seconds,
            }.items()
            if v is not None
        }
        for field, value in basic_updates.items():
            setattr(identity, field, value)

        # Update provider-specific config atomically
        config_updates = {}
        is_azure = (identity.provider or "").lower() == "azure_entra"

        if trusted_principals is not None:
            trusted_list = [
                p.strip() for p in trusted_principals.split(",") if p.strip()
            ]
            if is_azure:
                from uuid import UUID
                for sp_id in trusted_list:
                    try:
                        UUID(sp_id)
                    except ValueError:
                        raise GraphQLError(f"Invalid service principal ID format: '{sp_id}'. Must be a valid UUID.")
                config_updates["allowedServicePrincipalIds"] = trusted_list
            else:
                config_updates["trustedPrincipals"] = trusted_list

        if is_azure:
            if tenant_id is not None:
                from api.utils.identity.azure import validate_tenant_id
                try:
                    validate_tenant_id(tenant_id)
                except ValueError as e:
                    raise GraphQLError(str(e))
                config_updates["tenantId"] = tenant_id
            if resource is not None:
                config_updates["resource"] = resource
        else:
            if signature_ttl_seconds is not None:
                config_updates["signatureTtlSeconds"] = signature_ttl_seconds
            if sts_endpoint is not None:
                from api.utils.network import validate_url_is_safe

                validate_url_is_safe(sts_endpoint)
                config_updates["stsEndpoint"] = sts_endpoint

        if config_updates:
            identity.config = {**(identity.config or {}), **config_updates}

        if (
            identity.default_ttl_seconds is not None
            and identity.max_ttl_seconds is not None
        ):
            if int(identity.default_ttl_seconds) > int(identity.max_ttl_seconds):
                raise GraphQLError(
                    "Default token expiry must be less than or equal to maximum token expiry"
                )

        identity.save()

        return UpdateIdentityMutation(identity=identity)


class DeleteIdentityMutation(graphene.Mutation):
    # SSO middleware reads this to resolve org from the bare `id`
    # kwarg (output is `ok`, no model implicit in return type).
    org_resource_model = "Identity"

    class Arguments:
        id = graphene.ID(required=True)

    ok = graphene.Boolean()

    @classmethod
    def mutate(cls, root, info, id):
        user = info.context.user
        identity = Identity.objects.get(id=id, deleted_at=None)

        org = identity.organisation
        if not user_has_permission(user, "delete", "ExternalIdentities", org):
            raise GraphQLError(
                "You don't have the permissions required to delete identities in this organisation"
            )

        identity.deleted_at = timezone.now()
        identity.save()

        return DeleteIdentityMutation(ok=True)


class AccountTypeEnum(graphene.Enum):
    USER = "user"
    SERVICE = "service"


class AccountPolicyInput(graphene.InputObjectType):
    account_type = AccountTypeEnum(required=True)
    account_id = graphene.ID(required=True)
    policy_ids = graphene.List(graphene.ID)


POLICY_ASSIGNMENT_DENIED = "You don't have the permissions required to update Network Access Policy assignments in this organisation"


class UpdateAccountNetworkAccessPolicies(graphene.Mutation):
    class Arguments:
        account_inputs = graphene.List(AccountPolicyInput)
        organisation_id = graphene.ID(required=True)

    ok = graphene.Boolean()

    @classmethod
    def mutate(cls, root, info, account_inputs, organisation_id):
        user = info.context.user

        if not user_is_org_member(user.userId, organisation_id):
            raise GraphQLError(POLICY_ASSIGNMENT_DENIED)

        org = Organisation.objects.get(id=organisation_id)
        can_update_members = user_has_permission(user, "update", "Members", org)
        actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(
            info, organisation=org
        )
        ip_address, user_agent = get_resolver_request_meta(info.context)

        # Validate every input before writing so a rejected request changes nothing
        updates = []
        for account_input in account_inputs:
            account_filter = {
                "organisation_id": organisation_id,
                "id": account_input.account_id,
            }

            # Assigning policies updates the account, so it needs the update
            # permission for that kind of account.
            if account_input.account_type == AccountTypeEnum.USER:
                if not can_update_members:
                    raise GraphQLError(POLICY_ASSIGNMENT_DENIED)
                account = OrganisationMember.objects.get(**account_filter)
            else:
                account = ServiceAccount.objects.get(**account_filter)
                _check_sa_permission(user, account, "update", "ServiceAccounts")

            policy_ids = set(account_input.policy_ids or [])
            policies = list(
                NetworkAccessPolicy.objects.filter(
                    organisation_id=organisation_id, id__in=policy_ids
                )
            )
            if len(policies) != len(policy_ids):
                raise GraphQLError(
                    "Some network access policy IDs do not belong to this organisation"
                )

            updates.append((account_input, account, policies))

        for account_input, account, policies in updates:
            account.network_policies.set(policies)

            resource_type = "member" if account_input.account_type == AccountTypeEnum.USER else "sa"
            log_audit_event(
                organisation=org,
                event_type="A",
                resource_type=resource_type,
                resource_id=account_input.account_id,
                actor_type=actor_type,
                actor_id=actor_id,
                actor_metadata=actor_metadata,
                resource_metadata={"account_type": account_input.account_type.value},
                new_values={"policy_ids": list(account_input.policy_ids) if account_input.policy_ids else []},
                description=f"Updated network access policies for {resource_type} '{account_input.account_id}'",
                ip_address=ip_address,
                user_agent=user_agent,
            )

        return UpdateAccountNetworkAccessPolicies(ok=True)
