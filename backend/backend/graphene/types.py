from api.services import Providers, ServiceConfig
from api.utils.syncing.auth import decrypt_credential_values, get_credentials
from api.utils.organisation_deletion import deletion_scheduled_for
from api.utils import resource_deletion
from api.utils.access.permissions import (
    user_can_access_app,
    user_can_access_environment,
    user_can_delete_app,
    user_has_permission,
)
from ee.integrations.secrets.dynamic.graphene.queries import resolve_dynamic_secrets
from ee.integrations.secrets.dynamic.graphene.types import DynamicSecretType
from backend.quotas import PLAN_CONFIG
import graphene
from graphene import ObjectType, NonNull
from graphene_django import DjangoObjectType
from api.models import (
    ActivatedPhaseLicense,
    AuditEvent,
    CustomUser,
    DynamicSecret,
    Environment,
    EnvironmentKey,
    EnvironmentKeyGrant,
    EnvironmentSync,
    EnvironmentSyncEvent,
    EnvironmentToken,
    Lockbox,
    NetworkAccessPolicy,
    Organisation,
    OrganisationSSOProvider,
    App,
    OrganisationMember,
    OrganisationMemberInvite,
    PersonalSecret,
    ProviderCredentials,
    Role,
    Secret,
    SecretEvent,
    SecretFolder,
    SecretTag,
    ServiceAccount,
    ServiceAccountHandler,
    ServiceAccountToken,
    ServiceToken,
    UserToken,
    Identity,
    Team,
    TeamMembership,
    TeamAppEnvironment,
    SCIMToken,
    SCIMEvent,
)
from types import SimpleNamespace
from django.db.models import Count
from django.utils import timezone
from api.utils.secret_read_log import event_ref, read_sets, set_key
from api.utils.access.roles import OWNER_ROLE_KEY, get_default_role_template, prune_retired_permissions
from graphql import GraphQLError
from itertools import chain


class SeatsUsed(ObjectType):
    users = graphene.Int()
    service_accounts = graphene.Int()
    total = graphene.Int()


class OrganisationPlanType(ObjectType):
    name = graphene.String()
    max_users = graphene.Int()
    max_apps = graphene.Int()
    max_envs_per_app = graphene.Int()
    seat_limit = graphene.Int()
    seats_used = graphene.Field(SeatsUsed)
    app_count = graphene.Int()


class RoleType(DjangoObjectType):
    name = graphene.String()
    description = graphene.String()
    color = graphene.String()
    permissions = graphene.JSONString()
    is_default = graphene.Boolean()

    class Meta:
        model = Role
        fields = ("id", "name", "description")

    def resolve_permissions(self, info):
        if self.is_default:
            # Strip the internal `meta` block — it's bookkeeping for
            # the default-role templates and not API-surface data.
            return {
                k: v
                for k, v in (get_default_role_template(self) or {}).items()
                if k != "meta"
            }
        return prune_retired_permissions(self.permissions)

    def resolve_description(self, info):
        if self.is_default:
            return (
                (get_default_role_template(self) or {})
                .get("meta", {})
                .get("description", self.description)
            )
        return self.description


class OrganisationSSOProviderType(DjangoObjectType):
    public_config = graphene.JSONString()

    class Meta:
        model = OrganisationSSOProvider
        fields = (
            "id",
            "provider_type",
            "name",
            "enabled",
            "created_at",
            "updated_at",
        )

    created_by = graphene.Field(lambda: OrganisationMemberType)
    updated_by = graphene.Field(lambda: OrganisationMemberType)

    def resolve_public_config(self, info):
        """Return only fields that are explicitly marked public in the
        provider registry. Using an allowlist (not a denylist) means new
        secret-bearing fields added to a provider stay hidden by default
        until a registry change opts them in.
        """
        from api.utils.sso import get_public_config_fields

        allowed = set(get_public_config_fields(self.provider_type))
        return {k: v for k, v in (self.config or {}).items() if k in allowed}

    def resolve_created_by(self, info):
        return self.created_by

    def resolve_updated_by(self, info):
        return self.updated_by


class OrganisationType(DjangoObjectType):
    role = graphene.Field(RoleType)
    member_id = graphene.ID()
    member_scim_managed = graphene.Boolean()
    # Apps the caller is a direct member of. Team-only access is not included.
    individual_app_ids = graphene.List(graphene.NonNull(graphene.ID))
    keyring = graphene.String()
    recovery = graphene.String()
    plan_detail = graphene.Field(OrganisationPlanType)
    sso_providers = graphene.List(OrganisationSSOProviderType)
    deletion_scheduled_for = graphene.DateTime()
    # A credential that can't be revoked holds up the purge. The owner can
    # restore the org, even after the grace period.
    deletion_delayed = graphene.Boolean()

    class Meta:
        model = Organisation
        fields = (
            "id",
            "name",
            "identity_key",
            "created_at",
            "plan",
            "role",
            "member_id",
            "keyring",
            "recovery",
            "pricing_version",
            "require_sso",
            "scim_enabled",
            "deleted_at",
        )

    def resolve_deletion_scheduled_for(self, info):
        return deletion_scheduled_for(self)

    def resolve_deletion_delayed(self, info):
        return self.deleted_at is not None and self.purge_blocked_at is not None

    def resolve_sso_providers(self, info):
        if not user_has_permission(info.context.user, "read", "SSO", self):
            return []
        return self.sso_providers.all()

    @staticmethod
    def _get_member(org, info):
        if not hasattr(org, "_cached_member"):
            org._cached_member = OrganisationMember.objects.get(
                user=info.context.user, organisation=org, deleted_at=None
            )
        return org._cached_member

    def resolve_role(self, info):
        return OrganisationType._get_member(self, info).role

    def resolve_member_id(self, info):
        return OrganisationType._get_member(self, info).id

    def resolve_member_scim_managed(self, info):
        return OrganisationType._get_member(self, info).scimuser_set.exists()

    def resolve_individual_app_ids(self, info):
        member = OrganisationType._get_member(self, info)
        return list(member.apps.filter(is_deleted=False).values_list("id", flat=True))

    def resolve_keyring(self, info):
        return OrganisationType._get_member(self, info).wrapped_keyring

    def resolve_recovery(self, info):
        return OrganisationType._get_member(self, info).wrapped_recovery

    def resolve_identity_key(self, info):
        return OrganisationType._get_member(self, info).identity_key

    def resolve_plan_detail(self, info):

        plan = PLAN_CONFIG[self.plan]

        plan["seats_used"] = {
            "users": (
                OrganisationMember.objects.filter(
                    organisation=self, deleted_at=None
                ).count()
                + OrganisationMemberInvite.objects.filter(
                    organisation=self, valid=True, expires_at__gte=timezone.now()
                ).count()
            ),
            "service_accounts": ServiceAccount.objects.filter(
                organisation=self, deleted_at=None
            ).count(),
        }

        plan["seats_used"]["total"] = (
            plan["seats_used"]["users"] + plan["seats_used"]["service_accounts"]
        )

        plan["app_count"] = App.objects.filter(
            organisation=self, deleted_at=None
        ).count()

        return plan


class OrganisationMemberType(DjangoObjectType):
    email = graphene.String()
    username = graphene.String()
    full_name = graphene.String()
    avatar_url = graphene.String()
    role = graphene.Field(RoleType)
    self = graphene.Boolean()
    last_login = graphene.DateTime()
    scim_managed = graphene.Boolean()
    app_memberships = graphene.List(graphene.NonNull(lambda: AppMembershipType))
    tokens = graphene.List(graphene.NonNull(lambda: UserTokenType))
    network_policies = graphene.List(graphene.NonNull(lambda: NetworkAccessPolicyType))

    class Meta:
        model = OrganisationMember
        fields = (
            "id",
            "email",
            "username",
            "full_name",
            "avatar_url",
            "role",
            "identity_key",
            "created_at",
            "updated_at",
        )

    def resolve_email(self, info):
        return self.user.email

    def resolve_username(self, info):
        return self.user.username

    def resolve_full_name(self, info):
        social_acc = self.user.socialaccount_set.first()
        if social_acc:
            name = social_acc.extra_data.get("name")
            if name:
                return name
        if self.user.full_name:
            return self.user.full_name
        # Fall back to SCIM display name
        scim_user = self.scimuser_set.first()
        if scim_user and scim_user.display_name:
            return scim_user.display_name
        return None

    def resolve_avatar_url(self, info):
        social_acc = self.user.socialaccount_set.first()
        if social_acc:
            if social_acc.provider == "google":
                return social_acc.extra_data.get("picture")
            return social_acc.extra_data.get("avatar_url")
        return None

    def resolve_self(self, info):
        return self.user == info.context.user

    def resolve_last_login(self, info):
        return self.user.last_login

    def resolve_scim_managed(self, info):
        return self.scimuser_set.exists()

    def resolve_app_memberships(self, info):
        # Find all EnvironmentKeys for this user
        user_env_keys = EnvironmentKey.objects.filter(
            user=self, deleted_at=None
        ).select_related("environment__app")

        # Get unique app IDs the user has access to
        app_ids = set(key.environment.app.id for key in user_env_keys)
        apps = App.objects.filter(id__in=app_ids)

        # Create a dictionary to store accessible environments per app
        app_envs_map = {app_id: set() for app_id in app_ids}
        for key in user_env_keys:
            app_envs_map[key.environment.app.id].add(key.environment.id)

        # Fetch all environments for all apps in one query
        all_envs = Environment.objects.filter(app_id__in=app_ids).order_by("index")
        envs_by_app = {}
        for env in all_envs:
            envs_by_app.setdefault(env.app_id, []).append(env)

        filtered_apps = []
        for app in apps:
            accessible_environment_ids = app_envs_map.get(app.id, set())
            app.filtered_environments = [
                env
                for env in envs_by_app.get(app.id, [])
                if env.id in accessible_environment_ids
            ]
            filtered_apps.append(app)

        return filtered_apps

    def resolve_tokens(self, info):
        # Check using the new permission name
        can_view_tokens = user_has_permission(
            info.context.user, "read", "MemberPersonalAccessTokens", self.organisation
        )

        if not can_view_tokens and self.user != info.context.user:
            return []

        return UserToken.objects.filter(user=self, deleted_at=None).order_by(
            "-created_at"
        )

    def resolve_network_policies(self, info):
        global_policies = NetworkAccessPolicy.objects.filter(
            organisation=self.organisation, is_global=True
        )
        account_policies = self.network_policies.filter(organisation=self.organisation)

        return list(chain(account_policies, global_policies))


class OrganisationMemberInviteType(DjangoObjectType):
    class Meta:
        model = OrganisationMemberInvite
        fields = (
            "id",
            "invited_by",
            "invited_by_service_account",
            "invitee_email",
            "valid",
            "organisation",
            "apps",
            "role",
            "created_at",
            "updated_at",
            "expires_at",
        )


class ServiceAccountHandlerType(DjangoObjectType):
    class Meta:
        model = ServiceAccountHandler
        fields = "__all__"


class ServiceAccountTokenType(DjangoObjectType):

    last_used = graphene.DateTime()

    class Meta:
        model = ServiceAccountToken
        fields = (
            "id",
            "service_account",
            "name",
            "created_by",
            "created_by_service_account",
            "created_at",
            "updated_at",
            "deleted_at",
            "expires_at",
            "last_used_at",
        )

    def resolve_last_used(self, info):
        # Direct bump from auth is authoritative — every authenticated
        # request writes last_used_at. Short-circuit on that to avoid
        # the indexed-but-still-expensive SecretEvent scan.
        if self.last_used_at is not None:
            return self.last_used_at

        # Tokens that pre-date the last_used_at field have it as null.
        # Fall back to the SecretEvent history and opportunistically
        # backfill so subsequent reads skip the scan entirely.
        latest_event = (
            SecretEvent.objects.filter(service_account_token=self)
            .only("timestamp")
            .order_by("-timestamp")
            .first()
        )
        if latest_event is None:
            return None

        ServiceAccountToken.objects.filter(id=self.id).update(
            last_used_at=latest_event.timestamp
        )
        return latest_event.timestamp


class MemberType(graphene.Enum):
    USER = "user"
    SERVICE = "service"


class ProviderType(graphene.ObjectType):
    id = graphene.String(required=True)
    name = graphene.String(required=True)
    expected_credentials = graphene.List(
        graphene.NonNull(graphene.String), required=True
    )
    optional_credentials = graphene.List(
        graphene.NonNull(graphene.String), required=True
    )
    # Backwards compatibility: Null for providers that don't list them yet; their reads return every
    # value (see ProviderCredentialsType.resolve_credentials).
    non_sensitive_credentials = graphene.List(graphene.NonNull(graphene.String))
    endpoint_credentials = graphene.List(graphene.NonNull(graphene.String))
    auth_scheme = graphene.String()


class IdentityProviderType(graphene.ObjectType):
    id = graphene.String(required=True)
    name = graphene.String(required=True)
    description = graphene.String(required=True)
    icon_id = graphene.String(required=True)


class ServiceType(ObjectType):
    id = graphene.String()
    name = graphene.String()
    resource_type = graphene.String()
    provider = graphene.Field(ProviderType)


class EnvironmentSyncEventType(DjangoObjectType):
    class Meta:
        model = EnvironmentSyncEvent
        fields = ("id", "env_sync", "status", "created_at", "completed_at", "meta")


class EnvironmentSyncType(DjangoObjectType):
    service_info = graphene.Field(ServiceType)
    history = graphene.List(NonNull(EnvironmentSyncEventType), required=True)

    class Meta:
        model = EnvironmentSync
        fields = (
            "id",
            "environment",
            "path",
            "service_info",
            "options",
            "is_active",
            "created_at",
            "last_sync",
            "status",
            "authentication",
            "history",
        )

    def resolve_service_info(self, info):
        service_config = ServiceConfig.get_service_config(self.service.lower())
        return service_config

    def resolve_history(self, info):
        return EnvironmentSyncEvent.objects.filter(env_sync=self).order_by(
            "-created_at"
        )


class SecretFolderType(DjangoObjectType):
    folder_count = graphene.Int()
    secret_count = graphene.Int()

    class Meta:
        model = SecretFolder
        fields = (
            "id",
            "environment",
            "path",
            "name",
            "created_at",
            "updated_at",
        )

    def resolve_folder_count(self, info):
        # Set where EnvironmentType.resolve_folders counted for its whole list at once
        if hasattr(self, "_child_counts"):
            return self._child_counts[0]
        return SecretFolder.objects.filter(folder=self, deleted_at=None).count()

    def resolve_secret_count(self, info):
        if hasattr(self, "_child_counts"):
            return self._child_counts[1]
        return (
            Secret.objects.filter(folder=self, deleted_at=None).count()
            + DynamicSecret.objects.filter(folder=self, deleted_at=None).count()
        )


class SecretPathCountType(ObjectType):
    path = graphene.String(required=True)
    secret_count = graphene.Int(required=True)


def attach_keys_when_read(events):
    """Give each read the key its version's write event holds, in one query."""
    reads = [
        event
        for event in events
        if event.event_type == SecretEvent.READ and not event.key and event.secret_id
    ]
    if not reads:
        return
    # By time, so the latest write wins if two share a version
    keys = {
        (secret_id, version): key
        for secret_id, version, key in SecretEvent.objects.filter(
            secret_id__in={event.secret_id for event in reads},
            version__in={event.version for event in reads},
            event_type__in=[SecretEvent.CREATE, SecretEvent.UPDATE],
        )
        .order_by("timestamp")
        .values_list("secret_id", "version", "key")
    }
    for event in reads:
        event._key_when_read = keys.get((event.secret_id, event.version))


class SecretEventType(DjangoObjectType):
    actor_deleted = graphene.Boolean()

    class Meta:
        model = SecretEvent
        fields = (
            "id",
            "secret",
            "key",
            "value",
            "version",
            "tags",
            "comment",
            "event_type",
            "timestamp",
            "user",
            "service_token",
            "service_account",
            "service_account_token",
            "ip_address",
            "user_agent",
            "environment",
            "path",
            "type",
        )

    def resolve_key(self, info):
        # Reads keep no copy: the key they read if attached, else the current key
        return (
            self.key
            or getattr(self, "_key_when_read", None)
            or (self.secret.key if self.secret_id else "")
        )

    def resolve_value(self, info):
        # Use event's own `type` — `secret` is null for rotating-secret reads.
        if self.type == "sealed":
            return ""
        return self.value

    def resolve_user(self, info):
        # use the precomputed permission flag; return None if not allowed
        if getattr(info.context, "can_view_members", False):
            return self.user
        return None

    def resolve_actor_deleted(self, info):
        # A hard-deleted account SET_NULLs the actor FKs. The client can't
        # infer "deleted" from a null user: resolve_user also nulls for
        # viewers without member-read, and engine rotation events have no
        # actor by design — so distinguish those cases here.
        has_actor = (
            self.user_id
            or self.service_token_id
            or self.service_account_id
            or self.service_account_token_id
        )
        if has_actor:
            return False
        is_engine_event = (
            self.secret_id is None or self.secret.rotating_secret_id is not None
        )
        return not is_engine_event

    def resolve_service_account(self, info):
        if self.service_account_token_id and getattr(
            self, "service_account_token", None
        ):
            return self.service_account_token.service_account
        return self.service_account


class ReadLogEntry:
    """A fetch from the read log, for the logs list it shares with
    SecretEvent rows. A fetch of one secret carries that secret, so it reads
    like the per-secret row it used to be. A fetch of several carries only
    their count: `read_event_secrets` loads the list when it is asked for."""

    event_type = SecretEvent.READ
    key = ""
    value = ""
    comment = ""
    service_token = None

    def __init__(self, event):
        self.event = event
        self.id = event_ref(event)
        self.timestamp = event.timestamp
        self.ip_address = event.ip_address
        self.user_agent = event.user_agent
        self.environment = event.environment
        self.secret_count = event.secret_count
        self.user = event.user
        self.service_account = event.service_account
        self.service_account_token = event.service_account_token
        # No foreign keys: an actor deleted since is an id with no row
        self.actor_deleted = (event.user_id is not None and event.user is None) or (
            event.service_account_id is not None and event.service_account is None
        )
        self.secret = None
        self.secret_id = None
        self.version = None
        self.path = None


def read_log_entries(events):
    """ReadLogEntry for each read event, with the secret of every
    single-secret fetch attached, in three queries however many there are."""
    entries = [ReadLogEntry(event) for event in events]
    single = [entry for entry in entries if entry.secret_count == 1]
    if single:
        sets = read_sets([entry.event for entry in single])
        for entry in single:
            secret_ids, versions = sets.get(set_key(entry.event), ([], []))
            if secret_ids:
                entry.secret_id, entry.version = secret_ids[0], versions[0]
        secrets = Secret.objects.in_bulk(
            [entry.secret_id for entry in single if entry.secret_id]
        )
        for entry in single:
            # None if the secret has been hard-deleted since
            entry.secret = secrets.get(entry.secret_id)
            if entry.secret is not None:
                entry.path = entry.secret.path
    return entries


def read_event_secrets(event):
    """The secrets a fetch returned, each with the key it had at the version
    that was read. None if the list is no longer stored."""
    stored = read_sets([event]).get(set_key(event))
    if stored is None:
        return None
    secret_ids, versions = stored
    secrets = Secret.objects.in_bulk(secret_ids)
    reads = [
        SimpleNamespace(
            event_type=SecretEvent.READ, key="", secret_id=secret_id, version=version
        )
        for secret_id, version in zip(secret_ids, versions)
    ]
    attach_keys_when_read(reads)
    found = []
    for read in reads:
        secret = secrets.get(read.secret_id)
        found.append(
            ReadEventSecretType(
                id=read.secret_id,
                version=read.version,
                # The key at that version, else the current one
                key=getattr(read, "_key_when_read", None)
                or (secret.key if secret is not None else ""),
                path=secret.path if secret is not None else None,
                # Hard-deleted: only the id is left
                deleted=secret is None,
            )
        )
    return found


class ReadEventSecretType(ObjectType):
    """A secret that a fetch returned."""

    id = graphene.ID(required=True)
    key = graphene.String(required=True)
    path = graphene.String()
    version = graphene.Int(required=True)
    deleted = graphene.Boolean(required=True)


def _secret_event_type_enum():
    field = SecretEventType._meta.fields["event_type"].type
    return getattr(field, "of_type", field)


class SecretLogEntryType(ObjectType):
    """A line of an app's secret logs: a SecretEvent row (a create, update or
    delete, or a read logged per secret), or a fetch from the read log
    (ReadLogEntry), which can cover many secrets. Field for field what
    SecretEventType gives the logs page, plus the count."""

    id = graphene.String(required=True)
    # Null when the entry covers several secrets, or its secret is gone
    secret = graphene.Field(lambda: SecretType)
    environment = graphene.Field(lambda: EnvironmentType, required=True)
    path = graphene.String()
    user = graphene.Field(lambda: OrganisationMemberType)
    service_token = graphene.Field(lambda: LegacyServiceTokenActorType)
    service_account = graphene.Field(lambda: ServiceAccountType)
    service_account_token = graphene.Field(lambda: ServiceAccountTokenType)
    # Empty when the entry covers several secrets
    key = graphene.String(required=True)
    value = graphene.String(required=True)
    version = graphene.Int()
    comment = graphene.String(required=True)
    event_type = graphene.Field(_secret_event_type_enum, required=True)
    timestamp = graphene.DateTime(required=True)
    ip_address = graphene.String()
    user_agent = graphene.String()
    actor_deleted = graphene.Boolean()
    # How many secrets the entry covers. 1 for a SecretEvent row.
    secret_count = graphene.Int(required=True)

    def resolve_key(self, info):
        if isinstance(self, ReadLogEntry) and self.secret is None:
            return getattr(self, "_key_when_read", None) or ""
        return SecretEventType.resolve_key(self, info)

    def resolve_value(self, info):
        if isinstance(self, ReadLogEntry):
            return ""
        return SecretEventType.resolve_value(self, info)

    def resolve_user(self, info):
        return SecretEventType.resolve_user(self, info)

    def resolve_actor_deleted(self, info):
        if isinstance(self, ReadLogEntry):
            return self.actor_deleted
        return SecretEventType.resolve_actor_deleted(self, info)

    def resolve_service_account(self, info):
        if isinstance(self, ReadLogEntry):
            return self.service_account
        return SecretEventType.resolve_service_account(self, info)

    def resolve_secret_count(self, info):
        return getattr(self, "secret_count", 1)


class OrgKeyringInput(graphene.InputObjectType):
    """A single org membership's keyring re-wrapped under a new device key
    (used by the email-change ceremony, where the account-global device-key
    salt changes)."""

    org_id = graphene.ID(required=True)
    identity_key = graphene.String(required=True)
    wrapped_keyring = graphene.String(required=True)
    wrapped_recovery = graphene.String(required=True)


class AccountDeletionItemType(graphene.ObjectType):
    kind = graphene.String(required=True)
    organisation_id = graphene.ID()
    organisation_name = graphene.String()
    detail = graphene.String()


class AccountDeletionReadinessType(graphene.ObjectType):
    can_delete = graphene.Boolean(required=True)
    requires_reauth = graphene.Boolean(required=True)
    blockers = graphene.List(AccountDeletionItemType)


class LinkedIdentityType(graphene.ObjectType):
    """A social/SSO identity linked to the session user's account."""

    id = graphene.ID(required=True)
    provider = graphene.String(required=True)
    provider_name = graphene.String(required=True)
    uid = graphene.String(required=True)
    email = graphene.String()
    name = graphene.String()
    avatar_url = graphene.String()
    created_at = graphene.DateTime()
    last_used_at = graphene.DateTime()
    is_last_method = graphene.Boolean(required=True)
    managed_by_org = graphene.Boolean(required=True)
    blocked_reason = graphene.String()
    blocked_org_name = graphene.String()
    organisation_name = graphene.String()


class AvailableInstanceProviderType(graphene.ObjectType):
    slug = graphene.String(required=True)
    provider_id = graphene.String(required=True)


class AvailableOrgProviderType(graphene.ObjectType):
    id = graphene.ID(required=True)
    provider = graphene.String(required=True)
    provider_id = graphene.String(required=True)
    provider_name = graphene.String(required=True)
    organisation_name = graphene.String(required=True)


class AccountIdentitiesType(graphene.ObjectType):
    identities = graphene.List(LinkedIdentityType)
    has_usable_password = graphene.Boolean(required=True)
    available_instance_providers = graphene.List(AvailableInstanceProviderType)
    available_org_providers = graphene.List(AvailableOrgProviderType)


class PasskeyType(graphene.ObjectType):
    id = graphene.ID(required=True)
    name = graphene.String(required=True)
    # base64url; the client signals removed credentials to the provider.
    credential_id = graphene.String(required=True)
    created_at = graphene.DateTime()
    last_used_at = graphene.DateTime()
    synced = graphene.Boolean(required=True)
    # synced | security_key | device
    kind = graphene.String(required=True)
    aaguid = graphene.String()
    authenticator_name = graphene.String()
    transports = graphene.List(graphene.NonNull(graphene.String), required=True)
    backed_up = graphene.Boolean(required=True)
    prf_enabled = graphene.Boolean(required=True)
    # A uint32 on the wire: beyond GraphQL's Int.
    sign_count = graphene.Float(required=True)
    public_key = graphene.JSONString()

    def resolve_synced(self, info):
        return self.backup_eligible

    def resolve_kind(self, info):
        from api.utils.passkeys import passkey_kind

        return passkey_kind(self.backup_eligible, self.transports)

    def resolve_authenticator_name(self, info):
        from api.utils.passkeys import authenticator_name

        return authenticator_name(self.aaguid)

    def resolve_transports(self, info):
        return self.transports or []

    def resolve_public_key(self, info):
        from api.utils.passkeys import public_key_jwk

        return public_key_jwk(self.public_key)


class PasskeyCandidateType(graphene.ObjectType):
    """A verified but not yet stored passkey, for the user to review."""

    credential_id = graphene.String(required=True)
    suggested_name = graphene.String(required=True)
    kind = graphene.String(required=True)
    aaguid = graphene.String()
    authenticator_name = graphene.String()
    transports = graphene.List(graphene.NonNull(graphene.String), required=True)
    synced = graphene.Boolean(required=True)
    prf_enabled = graphene.Boolean(required=True)
    public_key = graphene.JSONString()


class MfaStatusType(graphene.ObjectType):
    enabled = graphene.Boolean(required=True)
    totp_enabled = graphene.Boolean(required=True)
    activated_at = graphene.DateTime()
    recovery_codes_remaining = graphene.Int(required=True)
    passkeys = graphene.List(graphene.NonNull(PasskeyType), required=True)
    passkey_rp_id = graphene.String(required=True)


class PersonalSecretType(DjangoObjectType):
    class Meta:
        model = PersonalSecret
        fields = (
            "id",
            "secret",
            "user",
            "value",
            "is_active",
            "created_at",
            "updated_at",
        )


class SecretType(DjangoObjectType):
    history = graphene.List(SecretEventType)
    override = graphene.Field(PersonalSecretType)
    rotating_secret_id = graphene.String()

    class Meta:
        model = Secret
        fields = (
            "id",
            "key",
            "value",
            "folder",
            "path",
            "version",
            "tags",
            "comment",
            "type",
            "created_at",
            "updated_at",
            "history",
            "override",
            "environment",
        )
        # interfaces = (relay.Node, )

    def resolve_value(self, info):
        if self.type == "sealed":
            return ""
        return self.value

    def resolve_rotating_secret_id(self, info):
        return self.rotating_secret_id

    def resolve_history(self, info):
        user = info.context.user

        # Compute can_view_members only once per request
        organisation = self.environment.app.organisation
        can_view_members = user_has_permission(
            user, "read", "Members", organisation, True, app=self.environment.app
        ) or user_has_permission(user, "read", "Members", organisation, False)
        setattr(info.context, "can_view_members", can_view_members)

        # select_related("secret") so resolve_actor_deleted's rotating-secret
        # check doesn't fire a per-event query.
        qs = (
            SecretEvent.objects.filter(
                secret_id=self.id,
                event_type__in=[SecretEvent.CREATE, SecretEvent.UPDATE],
            )
            .select_related("secret")
            .order_by("timestamp")
        )

        return qs

    def resolve_override(self, info):
        if info.context.user:
            # Set where EnvironmentType.resolve_secrets looked its whole list up at once
            if hasattr(self, "_caller_override"):
                return self._caller_override

            org = self.environment.app.organisation
            org_member = OrganisationMember.objects.get(
                organisation=org, user=info.context.user, deleted_at=None
            )

            try:
                override = PersonalSecret.objects.get(secret=self, user=org_member)

                if override is not None:
                    return override
            except:
                return None


def _caller_overrides(environment, organisation, user):
    """The caller's overrides in `environment` by secret id; None leaves each secret to look its own up."""
    try:
        org_member = OrganisationMember.objects.get(
            organisation=organisation, user=user, deleted_at=None
        )
    except Exception:
        return None

    overrides = {}
    for override in PersonalSecret.objects.filter(
        user=org_member, secret__environment=environment
    ):
        # More than one for a secret reads as none, as the single lookup's failure does
        overrides[override.secret_id] = (
            None if override.secret_id in overrides else override
        )
    return overrides


def _environment_pending_deletion(environment):
    """EnvironmentType's resolvers trust whichever query returned the
    environment, so those that give out its keys check this."""
    return environment.deleted_at is not None or environment.app.deleted_at is not None


class EnvironmentType(DjangoObjectType):
    folders = graphene.NonNull(
        graphene.List(SecretFolderType), path=graphene.String(required=False)
    )
    secrets = graphene.NonNull(
        graphene.List(SecretType), path=graphene.String(required=False)
    )
    dynamic_secrets = graphene.NonNull(
        graphene.List(DynamicSecretType), path=graphene.String(required=False)
    )
    folder_count = graphene.Int()
    secret_count = graphene.Int()
    members = graphene.NonNull(graphene.List(OrganisationMemberType))
    syncs = graphene.NonNull(graphene.List(EnvironmentSyncType))
    wrapped_seed = graphene.String(required=False)
    wrapped_salt = graphene.String(required=False)

    class Meta:
        model = Environment
        fields = (
            "id",
            "name",
            "app",
            "env_type",
            "color",
            "index",
            "identity_key",
            "wrapped_seed",
            "wrapped_salt",
            "created_at",
            "updated_at",
        )

    def resolve_secrets(self, info, path=None):

        org = self.app.organisation
        if not user_has_permission(
            info.context.user, "read", "Secrets", org, True, app=self.app
        ) or not user_has_permission(
            info.context.user, "read", "Environments", org, True, app=self.app
        ):
            raise GraphQLError("You don't have access to read secrets")

        if not user_can_access_environment(info.context.user.userId, self.id):
            raise GraphQLError("You don't have access to this environment")

        filter = {"environment": self, "deleted_at": None}

        if path is not None:
            filter["path"] = path

        secrets = list(
            Secret.objects.filter(**filter)
            .prefetch_related("tags")
            .order_by("-created_at")
        )

        # Polled for every secret of every environment: per-secret lookups are done once for the list
        overrides = _caller_overrides(self, org, info.context.user)
        for secret in secrets:
            secret.environment = self
            if overrides is not None:
                secret._caller_override = overrides.get(secret.id)

        return secrets

    def resolve_dynamic_secrets(self, info, path=None):
        # Reuse the existing resolver from queries.py
        return resolve_dynamic_secrets(root=None, info=info, env_id=self.id, path=path)

    def resolve_folders(self, info, path=None):
        if not user_can_access_environment(info.context.user.userId, self.id):
            raise GraphQLError("You don't have access to this environment")

        filter = {"environment": self, "deleted_at": None}

        if path:
            filter["path"] = path

        folders = list(SecretFolder.objects.filter(**filter).order_by("created_at"))

        if folders:
            # folderCount and secretCount: three queries for the list, not three per folder
            subfolders, secrets, dynamic_secrets = (
                dict(
                    model.objects.filter(folder__in=folders, deleted_at=None)
                    .values_list("folder_id")
                    .annotate(count=Count("id"))
                )
                for model in (SecretFolder, Secret, DynamicSecret)
            )
            for folder in folders:
                folder._child_counts = (
                    subfolders.get(folder.id, 0),
                    secrets.get(folder.id, 0) + dynamic_secrets.get(folder.id, 0),
                )

        return folders

    def resolve_folder_count(self, info):
        if self.deleted_at is not None:
            return None
        return SecretFolder.objects.filter(environment=self, deleted_at=None).count()

    def resolve_secret_count(self, info):
        if self.deleted_at is not None:
            return None
        return (
            Secret.objects.filter(environment=self, deleted_at=None).count()
            + DynamicSecret.objects.filter(environment=self, deleted_at=None).count()
        )

    def resolve_wrapped_seed(self, info):
        if _environment_pending_deletion(self):
            return None

        org_member = OrganisationMember.objects.get(
            user=info.context.user, organisation=self.app.organisation, deleted_at=None
        )

        try:
            user_env_key = EnvironmentKey.objects.get(
                environment=self, user=org_member, deleted_at=None
            )
            return user_env_key.wrapped_seed
        except EnvironmentKey.DoesNotExist:
            return None

    def resolve_wrapped_salt(self, info):
        if _environment_pending_deletion(self):
            return None

        org_member = OrganisationMember.objects.get(
            user=info.context.user, organisation=self.app.organisation, deleted_at=None
        )

        try:
            user_env_key = EnvironmentKey.objects.get(
                environment=self, user=org_member, deleted_at=None
            )
            return user_env_key.wrapped_salt
        except EnvironmentKey.DoesNotExist:
            return None

    def resolve_members(self, info):
        if self.deleted_at is not None:
            return []

        return [
            env_key.user
            for env_key in EnvironmentKey.objects.filter(
                environment=self, deleted_at=None, user__deleted_at=None
            ).select_related("user")
        ]

    def resolve_syncs(self, info):
        if self.deleted_at is not None:
            return []

        user = info.context.user

        # Memoized per request: list queries resolve this for every environment.
        access = getattr(info.context, "_sync_read_access", None)
        if access is None:
            env_ids = EnvironmentKey.objects.filter(
                user__user_id=user.userId,
                user__deleted_at=None,
                deleted_at=None,
            ).values_list("environment_id", flat=True)
            access = {"env_ids": set(env_ids), "apps": {}}
            setattr(info.context, "_sync_read_access", access)

        # Reachable via other members' app memberships, so check the caller.
        if self.id not in access["env_ids"]:
            return []

        if self.app_id not in access["apps"]:
            access["apps"][self.app_id] = user_has_permission(
                user, "read", "Integrations", self.app.organisation, True, app=self.app
            )
        if not access["apps"][self.app_id]:
            return []

        return EnvironmentSync.objects.filter(environment=self, deleted_at=None)


class AppType(DjangoObjectType):
    environments = graphene.NonNull(graphene.List(EnvironmentType))
    members = graphene.NonNull(graphene.List(OrganisationMemberType))
    service_accounts = graphene.NonNull(graphene.List(lambda: ServiceAccountType))
    # Old clients include these fields in ordinary app queries. Keep inert
    # compatibility fields so a rolling upgrade does not fail the whole query;
    # never resolve them from the retained legacy database columns.
    identity_key = graphene.String(required=True, deprecation_reason="Legacy KMS is retired; always empty.")
    app_token = graphene.String(required=True, deprecation_reason="Legacy KMS is retired; always empty.")
    app_seed = graphene.String(required=True, deprecation_reason="Legacy KMS is retired; always empty.")
    wrapped_key_share = graphene.String(required=True, deprecation_reason="Legacy KMS is retired; always empty.")
    app_version = graphene.Int(required=True, deprecation_reason="Legacy KMS is retired; always 1.")

    class Meta:
        model = App
        fields = (
            "id",
            "name",
            "description",
            "created_at",
            "updated_at",
            "sse_enabled",
            "service_accounts",
        )

    def resolve_identity_key(self, info):
        return ""

    def resolve_app_token(self, info):
        return ""

    def resolve_app_seed(self, info):
        return ""

    def resolve_wrapped_key_share(self, info):
        return ""

    def resolve_app_version(self, info):
        return 1

    def resolve_environments(self, info):

        if hasattr(self, "filtered_environments"):
            return self.filtered_environments

        org_member = OrganisationMember.objects.get(
            organisation=self.organisation,
            user_id=info.context.user.userId,
            deleted_at=None,
        )

        accessible_env_ids = set(
            EnvironmentKey.objects.filter(
                user=org_member,
                environment__app=self,
                deleted_at__isnull=True,
            ).values_list("environment_id", flat=True)
        )

        return [
            env
            for env in Environment.objects.filter(app=self).order_by("index")
            if env.id in accessible_env_ids
        ]

    def resolve_updated_at(self, info):
        app_updated_at = self.updated_at

        # Get the latest updated_at from environments
        environments = self.environments.all()
        latest_environment_updated_at = None
        if environments.exists():
            latest_environment_updated_at = max(env.updated_at for env in environments)

        # Return the most recent updated_at between app and its environments
        return (
            max(app_updated_at, latest_environment_updated_at)
            if latest_environment_updated_at
            else app_updated_at
        )

    def resolve_members(self, info):
        return self.members.filter(deleted_at=None)

    def resolve_service_accounts(self, info):
        return self.service_accounts.filter(deleted_at=None)


class AppMembershipType(DjangoObjectType):
    environments = graphene.NonNull(graphene.List(EnvironmentType))

    class Meta:
        model = App
        fields = (
            "id",
            "name",
            "sse_enabled",
        )

    def resolve_environments(self, info):
        # Only return filtered environments if set
        return getattr(self, "filtered_environments", [])


class DeletedAppType(ObjectType):
    """An app pending deletion: what listing and restoring it needs, and
    nothing of its contents."""

    id = graphene.ID(required=True)
    name = graphene.String(required=True)
    deleted_at = graphene.DateTime(required=True)
    deletion_scheduled_for = graphene.DateTime(required=True)
    # A credential that can't be revoked holds up the purge. It can be
    # restored, even after the grace period.
    deletion_delayed = graphene.Boolean(required=True)
    # False once the grace period has ended and the purge may have begun.
    can_restore = graphene.Boolean(required=True)
    # Whether the caller may restore it or delete it now. Their role for the
    # app can come from a team, so it differs from one app to the next.
    viewer_can_delete = graphene.Boolean(required=True)

    def resolve_deletion_scheduled_for(self, info):
        return resource_deletion.deletion_scheduled_for(self)

    def resolve_deletion_delayed(self, info):
        return self.purge_blocked_at is not None

    def resolve_can_restore(self, info):
        return resource_deletion.can_restore(self)

    def resolve_viewer_can_delete(self, info):
        return user_can_delete_app(info.context.user, self)


class DeletedEnvironmentType(ObjectType):
    """An environment pending deletion: what listing and restoring it needs,
    and nothing of its contents."""

    id = graphene.ID(required=True)
    name = graphene.String(required=True)
    env_type = graphene.String(required=True)
    # Its place among the app's environments, which it keeps while pending.
    index = graphene.Int(required=True)
    deleted_at = graphene.DateTime(required=True)
    deletion_scheduled_for = graphene.DateTime(required=True)
    # A credential that can't be revoked holds up the purge. It can be
    # restored, even after the grace period.
    deletion_delayed = graphene.Boolean(required=True)
    # False once the grace period has ended and the purge may have begun.
    can_restore = graphene.Boolean(required=True)

    def resolve_deletion_scheduled_for(self, info):
        return resource_deletion.deletion_scheduled_for(self)

    def resolve_deletion_delayed(self, info):
        return self.purge_blocked_at is not None

    def resolve_can_restore(self, info):
        return resource_deletion.can_restore(self)


class ServiceAccountType(DjangoObjectType):

    server_side_key_management_enabled = graphene.Boolean()
    handlers = graphene.List(ServiceAccountHandlerType)
    tokens = graphene.List(ServiceAccountTokenType)
    app_memberships = graphene.List(graphene.NonNull(AppMembershipType))
    network_policies = graphene.List(graphene.NonNull(lambda: NetworkAccessPolicyType))
    identities = graphene.List(graphene.NonNull(lambda: IdentityType))
    team = graphene.Field(lambda: TeamType)
    access_beyond_caller = graphene.List(graphene.NonNull(graphene.String))

    class Meta:
        model = ServiceAccount
        fields = (
            "id",
            "name",
            "role",
            "identity_key",
            "created_at",
            "updated_at",
            "deleted_at",
            "team",
        )

    def resolve_server_side_key_management_enabled(self, info):
        return (
            self.server_wrapped_keyring is not None
            and self.server_wrapped_recovery is not None
        )

    def resolve_access_beyond_caller(self, info):
        """What the account holds beyond the caller: "permissions" (its role),
        "environments", both, or nothing. When it is not empty the caller
        can't create tokens for the account or attach identities to it; the
        console uses it to say why up front."""
        from api.utils.access.permissions import (
            BEYOND_ENVIRONMENTS,
            BEYOND_PERMISSIONS,
            service_account_access_beyond,
        )

        org_member = OrganisationMember.objects.filter(
            user=info.context.user, organisation=self.organisation, deleted_at=None
        ).first()
        if org_member is None:
            return [BEYOND_PERMISSIONS, BEYOND_ENVIRONMENTS]
        return service_account_access_beyond(self, org_member)

    def resolve_handlers(self, info):
        # Gate so non-team-members can't enumerate team-owned SA
        # handlers via teams.members.serviceAccount.
        from api.utils.access.permissions import _check_sa_permission
        try:
            _check_sa_permission(
                info.context.user, self, "read", "ServiceAccounts"
            )
        except GraphQLError:
            return []
        return ServiceAccountHandler.objects.filter(service_account=self)

    def resolve_tokens(self, info):
        # Resolving the SA (e.g. via Teams.read) must not imply listing its token metadata.
        from api.utils.access.permissions import _check_sa_permission
        try:
            _check_sa_permission(
                info.context.user, self, "read", "ServiceAccountTokens"
            )
        except GraphQLError:
            return []
        return ServiceAccountToken.objects.filter(service_account=self, deleted_at=None)

    def resolve_app_memberships(self, info):
        # Fetch all apps that this service account is related to
        apps = list(self.apps.all())
        app_ids = [app.id for app in apps]

        accessible_env_ids = set(
            EnvironmentKey.objects.filter(
                service_account=self,
                environment__app_id__in=app_ids,
                deleted_at__isnull=True,
            ).values_list("environment_id", flat=True)
        )

        all_envs = Environment.objects.filter(app_id__in=app_ids).order_by("index")
        envs_by_app = {}
        for env in all_envs:
            envs_by_app.setdefault(env.app_id, []).append(env)

        for app in apps:
            app.filtered_environments = [
                env
                for env in envs_by_app.get(app.id, [])
                if env.id in accessible_env_ids
            ]

        return apps

    def resolve_network_policies(self, info):
        global_policies = NetworkAccessPolicy.objects.filter(
            organisation=self.organisation, is_global=True
        )
        account_policies = self.network_policies.filter(organisation=self.organisation)

        return list(chain(account_policies, global_policies))

    def resolve_identities(self, info):
        return self.identities.filter(deleted_at=None)


class EnvironmentKeyGrantType(DjangoObjectType):
    """One key can carry multiple grants (individual + team)."""

    class Meta:
        model = EnvironmentKeyGrant
        fields = (
            "id",
            "grant_type",
            "team",
            "created_at",
        )


class EnvironmentKeyType(DjangoObjectType):
    grants = graphene.List(graphene.NonNull(EnvironmentKeyGrantType))

    class Meta:
        model = EnvironmentKey
        fields = (
            "id",
            "identity_key",
            "wrapped_seed",
            "wrapped_salt",
            "created_at",
            "updated_at",
            "environment",
        )

    def resolve_grants(self, info):
        return self.grants.all()


class EnvironmentTokenType(DjangoObjectType):
    class Meta:
        model = EnvironmentToken
        fields = (
            "id",
            "name",
            "identity_key",
            "token",
            "wrapped_key_share",
            "created_at",
            "updated_at",
        )


class ProviderCredentialsType(DjangoObjectType):
    sync_count = graphene.Int()
    provider = graphene.Field(ProviderType)
    # Nullable: resolve_credentials withholds the value for users without
    # IntegrationCredentials read — non-null would turn that into a hard
    # error that nulls the surrounding payload.
    credentials = graphene.JSONString()

    class Meta:
        model = ProviderCredentials
        fields = (
            "id",
            "name",
            "provider",
            "credentials",
            "created_at",
            "updated_at",
            "sync_count",
        )

    def resolve_sync_count(self, info):
        """Count the sync jobs and the Logstreams that will be disrupted if a third-party credential is deleted."""
        from api.models import LogStream

        return (
            EnvironmentSync.objects.filter(
                authentication_id=self.id, deleted_at=None
            ).count()
            + LogStream.objects.filter(
                authentication_id=self.id, deleted_at=None
            ).count()
        )

    def resolve_provider(self, info):
        return Providers.get_provider_config(self.provider)

    def resolve_credentials(self, info):
        """Only non-sensitive values, for providers that list them."""
        if not user_has_permission(
            info.context.user, "read", "IntegrationCredentials", self.organisation
        ):
            return None
        provider = Providers.get_provider_config(self.provider)
        # Providers that don't list their non-sensitive fields yet still
        # return every value.
        if "non_sensitive_credentials" not in provider:
            return get_credentials(self.id)
        return decrypt_credential_values(
            self.credentials, provider["non_sensitive_credentials"]
        )


class UserTokenType(DjangoObjectType):
    created_by = graphene.Field(lambda: OrganisationMemberType)

    class Meta:
        model = UserToken
        fields = (
            "id",
            "name",
            "identity_key",
            "token",
            "wrapped_key_share",
            "created_at",
            "updated_at",
            "expires_at",
            "created_by",
        )

    def resolve_created_by(self, info):
        # Check using the new permission name
        can_view_creator = user_has_permission(
            info.context.user,
            "read",
            "MemberPersonalAccessTokens",
            self.user.organisation,
        )

        if not can_view_creator and self.user.user != info.context.user:
            return None

        return self.user


class LegacyServiceTokenActorType(DjangoObjectType):
    """Read-only attribution for retained historical secret events.

    Legacy tokens no longer authenticate. Do not expose their persisted
    bearer or encryption material through an event's actor relationship.
    """

    class Meta:
        model = ServiceToken
        fields = ("id", "name")


class SecretTagType(DjangoObjectType):
    class Meta:
        model = SecretTag
        fields = ("id", "name", "color")




class SecretLogsResponseType(ObjectType):
    logs = graphene.List(SecretLogEntryType)
    count = graphene.Int()


class AuditEventType(DjangoObjectType):
    actor_deleted = graphene.Boolean()

    class Meta:
        model = AuditEvent
        fields = (
            "id",
            "event_type",
            "resource_type",
            "resource_id",
            "actor_type",
            "actor_id",
            "actor_metadata",
            "resource_metadata",
            "old_values",
            "new_values",
            "description",
            "ip_address",
            "user_agent",
            "timestamp",
        )

    def resolve_actor_deleted(self, info):
        # Only account deletion hard-deletes member rows (org removal
        # soft-deletes). Don't infer "deleted" from the metadata email
        # client-side: a freed address can be re-registered and would
        # misattribute old events.
        if self.actor_type != "user" or not self.actor_id:
            return False
        exists = getattr(self, "actor_member_exists", None)
        if exists is None:
            exists = OrganisationMember.objects.filter(id=self.actor_id).exists()
        return not exists


class AuditLogsResponseType(ObjectType):
    logs = graphene.List(AuditEventType)
    count = graphene.Int()


class LockboxType(DjangoObjectType):
    class Meta:
        model = Lockbox
        fields = "__all__"


class PlanTier(graphene.Enum):
    PRO_PLAN = "PRO"
    ENTERPRISE_PLAN = "ENTERPRISE"


class PhaseLicenseType(graphene.ObjectType):

    id = graphene.String()
    customer_name = graphene.String()
    organisation_name = graphene.String()
    plan = graphene.Field(PlanTier)
    seats = graphene.Int()
    tokens = graphene.Int()
    issued_at = graphene.Date()
    expires_at = graphene.Date()
    environment = graphene.String()
    license_type = graphene.String()
    signature_date = graphene.String()
    issuing_authority = graphene.String()
    is_activated = graphene.Boolean()
    organisation_owner = graphene.Field(OrganisationMemberType)

    def resolve_is_activated(self, info):
        return ActivatedPhaseLicense.objects.filter(id=self.id).exists()

    def resolve_organisation_owner(self, info):
        activated_license = ActivatedPhaseLicense.objects.filter(id=self.id).first()
        if activated_license:
            return OrganisationMember.objects.get(
                organisation=activated_license.organisation,
                role__is_default=True,
                role__managed_key=OWNER_ROLE_KEY,
            )


class ActivatedPhaseLicenseType(DjangoObjectType):
    class Meta:
        model = ActivatedPhaseLicense
        fields = "__all__"


class NetworkAccessPolicyType(DjangoObjectType):
    class Meta:
        model = NetworkAccessPolicy
        # Listed explicitly: "__all__" also exports the reverse relations to
        # the accounts a policy is attached to.
        fields = (
            "id",
            "name",
            "allowed_ips",
            "is_global",
            "created_at",
            "created_by",
            "updated_at",
            "updated_by",
        )


class AWSValidationResultType(graphene.ObjectType):
    valid = graphene.Boolean(required=True)
    message = graphene.String(required=True)
    method = graphene.String()
    error = graphene.String()
    assumed_role_arn = graphene.String()


class AwsIamConfigType(graphene.ObjectType):
    trusted_principals = graphene.List(graphene.String)
    signature_ttl_seconds = graphene.Int()
    sts_endpoint = graphene.String()


class AzureEntraConfigType(graphene.ObjectType):
    tenant_id = graphene.String()
    resource = graphene.String()
    allowed_service_principal_ids = graphene.List(graphene.String)


class IdentityConfigUnion(graphene.Union):
    class Meta:
        types = (AwsIamConfigType, AzureEntraConfigType)


class IdentityType(DjangoObjectType):
    config = graphene.Field(IdentityConfigUnion)

    class Meta:
        model = Identity
        fields = "__all__"

    def resolve_config(self, info):
        """Map provider-specific config into typed objects"""
        provider = (self.provider or "").lower()
        cfg = self.config or {}

        if provider == "aws_iam":
            try:
                ttl = int(cfg.get("signatureTtlSeconds", 60))
            except Exception:
                ttl = 60
            return AwsIamConfigType(
                trusted_principals=self.get_trusted_list(),
                signature_ttl_seconds=ttl,
                sts_endpoint=cfg.get("stsEndpoint"),
            )

        if provider == "azure_entra":
            return AzureEntraConfigType(
                tenant_id=cfg.get("tenantId"),
                resource=cfg.get("resource"),
                allowed_service_principal_ids=self.get_trusted_list(),
            )

        return None


class TeamAppEnvironmentType(DjangoObjectType):
    class Meta:
        model = TeamAppEnvironment
        fields = ("id", "app", "environment", "created_at")


class TeamMembershipType(DjangoObjectType):
    email = graphene.String()
    full_name = graphene.String()
    avatar_url = graphene.String()

    class Meta:
        model = TeamMembership
        fields = ("id", "org_member", "service_account", "created_at")

    def resolve_email(self, info):
        if self.org_member:
            return self.org_member.user.email
        if self.service_account:
            return self.service_account.name
        return None

    def resolve_full_name(self, info):
        if self.org_member:
            social_acc = self.org_member.user.socialaccount_set.first()
            if social_acc:
                return social_acc.extra_data.get("name")
        return None

    def resolve_avatar_url(self, info):
        if self.org_member:
            social_acc = self.org_member.user.socialaccount_set.first()
            if social_acc:
                if social_acc.provider == "google":
                    return social_acc.extra_data.get("picture")
                return social_acc.extra_data.get("avatar_url")
        return None


class TeamType(DjangoObjectType):
    members = graphene.List(graphene.NonNull(TeamMembershipType))
    apps = graphene.List(graphene.NonNull(AppType))
    app_environments = graphene.List(graphene.NonNull(TeamAppEnvironmentType))
    member_count = graphene.Int()

    class Meta:
        model = Team
        fields = (
            "id",
            "name",
            "description",
            "member_role",
            "service_account_role",
            "is_scim_managed",
            "owner",
            "created_by",
            "created_at",
            "updated_at",
        )

    def resolve_members(self, info):
        return self.memberships.select_related(
            "org_member__user", "service_account"
        ).exclude(
            org_member__isnull=False, org_member__deleted_at__isnull=False,
        ).exclude(
            service_account__isnull=False, service_account__deleted_at__isnull=False,
        )

    def resolve_apps(self, info):
        # Gate to apps the caller can access, including through teams.
        user_id = info.context.user.userId
        # An app reached only through an environment pending deletion is
        # still the team's: its members open it to restore that environment.
        app_ids = self.app_environments.values_list("app_id", flat=True).distinct()
        return [
            app
            for app in App.objects.filter(id__in=app_ids, is_deleted=False)
            if user_can_access_app(user_id, app.id)
        ]

    def resolve_app_environments(self, info):
        # Same gate as resolve_apps — don't leak the team→env matrix
        # for apps the caller can't see.
        user_id = info.context.user.userId
        accessible_app_ids = {
            app_id
            for app_id in self.app_environments.values_list(
                "app_id", flat=True
            ).distinct()
            if user_can_access_app(user_id, app_id)
        }
        return self.app_environments.select_related(
            "app", "environment"
        ).filter(
            app_id__in=accessible_app_ids, environment__deleted_at__isnull=True
        )

    def resolve_member_count(self, info):
        return self.memberships.exclude(
            org_member__isnull=False, org_member__deleted_at__isnull=False,
        ).exclude(
            service_account__isnull=False, service_account__deleted_at__isnull=False,
        ).count()


class SCIMTokenType(DjangoObjectType):
    class Meta:
        model = SCIMToken
        fields = (
            "id",
            "name",
            "token_prefix",
            "created_by",
            "created_at",
            "expires_at",
            "last_used_at",
            "is_active",
        )


class SCIMEventType(DjangoObjectType):
    class Meta:
        model = SCIMEvent
        fields = (
            "id",
            "scim_token",
            "event_type",
            "status",
            "resource_type",
            "resource_id",
            "resource_name",
            "detail",
            "request_method",
            "request_path",
            "request_body",
            "response_status",
            "response_body",
            "ip_address",
            "user_agent",
            "timestamp",
        )


class SCIMEventsResponseType(ObjectType):
    events = graphene.List(SCIMEventType)
    count = graphene.Int()
