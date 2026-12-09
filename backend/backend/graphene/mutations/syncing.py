import hmac
import json
import re
from copy import deepcopy
from uuid import uuid4

from api.tasks.syncing import trigger_sync_tasks
from api.utils.crypto import decrypt_asymmetric, encrypt_asymmetric, get_server_keypair
from api.utils.secrets import normalize_path_string
from api.utils.syncing.azure.key_vault import validate_vault_uri
from api.utils.syncing.gcp.auth import (
    ISSUER_PATTERN,
    KEY_ID_PATTERN,
    GCPAuthError,
    exchange_token,
    generate_workload_identity_key,
    normalize_workload_identity_provider,
    open_workload_identity,
    public_jwks,
    seal_workload_identity,
    workload_identity_subject,
)
from api.utils.syncing.gcp.secret_manager import (
    validate_kms_key_name,
    validate_location,
    validate_prefix,
    validate_project_id,
    validate_secret_id,
)

from api.utils.syncing.coolify.main import COOLIFY_UUID_PATTERN
from api.utils.syncing.gitlab.main import (
    get_gitlab_host,
    get_sync_gitlab_host,
    gitlab_sync_conflict,
    normalize_environment_scope,
)
from api.utils.syncing.render.main import RenderResourceType
import graphene
from django.core.exceptions import ValidationError
from django.db import transaction
from graphql import GraphQLError
from api.utils.agent_credentials import (
    CredentialResolutionError,
    credential_sets_endpoint,
    resolve_encrypted_connection_config,
)
from api.utils.access.permissions import (
    user_can_access_app,
    user_can_access_environment,
    user_has_permission,
    user_is_org_member,
)
from api.utils.agent_access import end_allows_on_moved_hosts
from api.utils.agent_runtime import connection_workflow_ids, move_config_generation
from api.utils.audit_logging import log_audit_event, get_actor_info_from_graphql
from api.utils.rest import get_resolver_request_meta
from backend.graphene.queries.syncing import require_credential_network_access
from backend.graphene.types import AppType, EnvironmentSyncType, ProviderCredentialsType
from .environment import EnvironmentKeyInput
from api.models import (
    AgentConnection,
    App,
    AuditEvent,
    Environment,
    EnvironmentSync,
    Organisation,
    OrganisationMember,
    ProviderCredentials,
    ServerEnvironmentKey,
)
from api.services import Providers, ServiceConfig
from api.utils.agent_config import ConfigRegistryError, get_config_registry
from api.utils.syncing.auth import (
    decrypt_credential_values,
    get_sealed_credential_keys,
)


class RailwayResourceInput(graphene.InputObjectType):
    id = graphene.ID(required=True)
    name = graphene.String(required=True)


class InitEnvSync(graphene.Mutation):
    class Arguments:
        app_id = graphene.ID()
        env_keys = graphene.List(EnvironmentKeyInput)

    app = graphene.Field(AppType)

    @classmethod
    def mutate(cls, root, info, app_id, env_keys):
        user = info.context.user
        app = App.objects.get(id=app_id)

        if not user_can_access_app(user.userId, app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_has_permission(
            user, "update", "EncryptionMode", app.organisation, True, app=app
        ):
            raise GraphQLError(
                "You don't have permission to change the encryption mode of this App"
            )

        app_environments = {
            str(env.id): env for env in Environment.objects.filter(app=app)
        }
        if not app_environments:
            raise GraphQLError("This App has no environments")

        # One restored after this would have no server key.
        if Environment.all_objects.filter(app=app, deleted_at__isnull=False).exists():
            raise GraphQLError(
                "This App has an environment that is scheduled for deletion. "
                "Restore it, delete it now, or wait until it has been deleted, to "
                "enable SSE."
            )

        for env in app_environments.values():
            if not user_can_access_environment(user.userId, env.id):
                raise GraphQLError(
                    "You cannot enable SSE as you don't have access to all environments in this App"
                )

        env_keys = list(env_keys or [])
        requested_env_ids = [str(key.env_id) for key in env_keys]
        if len(requested_env_ids) != len(set(requested_env_ids)):
            raise GraphQLError("Duplicate environment IDs are not allowed")
        if not set(requested_env_ids) <= set(app_environments):
            raise GraphQLError("Some environment IDs do not belong to this app")
        if set(requested_env_ids) != set(app_environments):
            raise GraphQLError(
                "Server keys must be supplied for every environment of this App"
            )

        with transaction.atomic():
            was_enabled = app.sse_enabled
            app.sse_enabled = True
            app.save()

            for key in env_keys:
                environment = app_environments[str(key.env_id)]
                # filter().first() instead of update_or_create: legacy dupes
                # from the old unconditional create() would trip
                # MultipleObjectsReturned.
                server_key = ServerEnvironmentKey.objects.filter(
                    environment=environment
                ).first()
                if server_key is None:
                    server_key = ServerEnvironmentKey(environment=environment)
                server_key.wrapped_seed = key.wrapped_seed
                server_key.wrapped_salt = key.wrapped_salt
                server_key.identity_key = key.identity_key
                server_key.deleted_at = None
                server_key.save()

        # Only audit the actual transition, not idempotent re-enables.
        if not was_enabled:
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
                old_values={"sse_enabled": False},
                new_values={"sse_enabled": True},
                description=f"Enabled server-side encryption on app '{app.name}'",
                ip_address=ip_address,
                user_agent=user_agent,
            )

        return InitEnvSync(app=app)


def check_gitlab_host_change(syncs, gitlab_host, user):
    """
    Raise if moving these GitLab syncs to the GitLab instance at gitlab_host, by
    changing their credentials, would make one of them conflict with another sync
    (see gitlab_sync_conflict). Syncs that stay on the same instance, e.g. to use a new token, aren't
    checked, and neither are the moved syncs against each other: they stay together.
    """

    moved_sync_ids = [sync.id for sync in syncs]
    for sync in syncs:
        if get_sync_gitlab_host(sync) == gitlab_host:
            continue

        other_syncs = (
            EnvironmentSync.objects.filter(
                environment__app__organisation=sync.environment.app.organisation,
                service=sync.service,
                deleted_at=None,
            )
            .exclude(id__in=moved_sync_ids)
            .select_related("authentication", "environment")
        )
        conflict = gitlab_sync_conflict(
            sync.options, gitlab_host, sync.environment.app_id, other_syncs
        )
        if conflict:
            # Only name syncs of Apps the member can access
            if not user_can_access_app(user.userId, sync.environment.app_id):
                raise GraphQLError(
                    "These credentials are for another GitLab instance, where a sync "
                    "that uses them would conflict with another sync."
                )
            raise GraphQLError(
                f"These credentials are for another GitLab instance, where the sync of "
                f"{sync.environment.app.name} ({sync.environment.name}) to "
                f"{sync.options.get('resource_path')} would conflict with another "
                f"sync. {conflict}"
            )


def validate_credential_values(provider_id, credentials, organisation_id=None):
    """Server-side validation of provider-specific credential fields.

    The Datadog site composes into intake/API URLs (an SSRF surface) and a
    bad value only surfaces at ship time — enforce the allowlist here, not
    just in the console picker. Values arrive encrypted with the server
    public key, so validation decrypts the field it checks.

    For PostgreSQL it returns the Agent Connection config the credential
    implies (host, port, database).
    """
    if provider_id == Providers.GCP["id"]:
        validate_gcp_credential_values(credentials, organisation_id)
        return
    if provider_id == "postgres":
        try:
            config = resolve_encrypted_connection_config("postgres", credentials)
            return get_config_registry().validate_service_config("postgres", config)
        except CredentialResolutionError as exc:
            raise GraphQLError(
                "PostgreSQL credential is incomplete or invalid"
            ) from exc
        except ConfigRegistryError as exc:
            raise GraphQLError(str(exc)) from exc
    if provider_id == Providers.GITLAB["id"]:
        _reject_gitlab_host_userinfo(credentials)
        return
    if provider_id != "datadog":
        return
    from api.services import DATADOG_SITES, normalize_datadog_site
    from api.utils.crypto import decrypt_asymmetric, get_server_keypair

    encrypted_site = (credentials or {}).get("site")
    if not encrypted_site:
        raise GraphQLError("A Datadog site is required")
    pk, sk = get_server_keypair()
    try:
        site = decrypt_asymmetric(encrypted_site, sk.hex(), pk.hex())
    except Exception:
        raise GraphQLError("Could not read the Datadog site value")
    if normalize_datadog_site(site) not in DATADOG_SITES:
        raise GraphQLError(
            "Unknown Datadog site. Choose one of the supported Datadog regions."
        )


def _reject_gitlab_host_userinfo(credentials):
    """Refuse a GitLab host that carries a username or password: the host is
    shown to everyone who can read the credential."""

    try:
        host = decrypt_credential_values(credentials, ["gitlab_host"]).get(
            "gitlab_host"
        )
    except Exception:
        raise GraphQLError("Could not read the GitLab host value")
    # Everything before the path, whichever way a URL parser would split it.
    host = re.sub(r"^[A-Za-z][A-Za-z0-9+.-]*://", "", (host or "").strip())
    authority = re.split(r"[/?#]", host, maxsplit=1)[0]
    if "@" in authority:
        raise GraphQLError(
            "The GitLab host must not include a username or password. Remove "
            "them from the host and save again."
        )


def validate_gcp_credential_values(credentials, organisation_id):
    """Check a Google Cloud credential, in its stored form, before it's saved
    or verified.

    Besides a well-formed provider name, the signing identity must hang
    together for this organisation: the subject names the org and key ID, and
    the stored JWKS is the private key's public half. Where the identity came
    from is settled before this: gcp_credentials_from_identity for a new
    credential, the stored one for an update. Returns the decrypted values.
    """
    credentials = credentials or {}
    fields = Providers.GCP["expected_credentials"]
    missing = [field for field in fields if not credentials.get(field)]
    if missing:
        raise GraphQLError(
            f"Missing Google Cloud credential fields: {', '.join(missing)}"
        )
    pk, sk = get_server_keypair()
    try:
        values = {
            field: decrypt_asymmetric(credentials[field], sk.hex(), pk.hex())
            for field in fields
        }
    except Exception:
        raise GraphQLError(
            "Could not read these Google Cloud credentials. Reload the page and try again."
        )
    try:
        normalize_workload_identity_provider(values["workload_identity_provider"])
    except ValueError as e:
        raise GraphQLError(str(e))
    # These values are rendered into setup scripts and sent to Google, so
    # only the exact shapes Phase mints are accepted.
    if not KEY_ID_PATTERN.fullmatch(values["key_id"]) or not ISSUER_PATTERN.fullmatch(
        values["issuer"]
    ):
        raise GraphQLError(
            "This Google Cloud identity wasn't created by Phase. Create a new credential."
        )
    if values["subject"] != workload_identity_subject(
        organisation_id, values["key_id"]
    ):
        raise GraphQLError(
            "This Google Cloud identity belongs to a different organisation. "
            "Create a new credential."
        )
    try:
        key_matches = public_jwks(
            values["private_key"], values["key_id"]
        ) == json.loads(values["jwks"])
    except (ValueError, TypeError, AttributeError):
        key_matches = False
    if not key_matches:
        raise GraphQLError(
            "This credential's signing key doesn't match its public key. "
            "Create a new credential."
        )
    return values


def gcp_credentials_from_identity(credentials, organisation_id):
    """The stored form of a new Google Cloud credential, from the identity
    package generateGcpWorkloadIdentityKey returned and the provider name.

    The package is the only way in for a signing identity, and the server
    seals its fields itself, so a credential can't hold a key made anywhere
    else, or made for another organisation.
    """
    credentials = credentials or {}
    try:
        identity = open_workload_identity(
            credentials.get("sealed_identity"), organisation_id
        )
    except GCPAuthError as e:
        raise GraphQLError(str(e))
    pk, _ = get_server_keypair()
    return {
        "workload_identity_provider": credentials.get("workload_identity_provider"),
        **{
            field: encrypt_asymmetric(value, pk.hex())
            for field, value in identity.items()
        },
    }


class GCPWorkloadIdentityKeyType(graphene.ObjectType):
    issuer = graphene.String()
    subject = graphene.String()
    key_id = graphene.String()
    # The JWKS the customer uploads to their Workload Identity provider.
    jwks = graphene.String()
    # The whole identity, private key included, in a package only this server
    # can open. Saving or verifying the credential hands it back.
    sealed_identity = graphene.String()


class GenerateGCPWorkloadIdentityKey(graphene.Mutation):
    """Mint the signing identity for a new Google Cloud credential.

    Nothing is stored here. The identity goes to the browser in a package only
    this server can open, and comes back with createProviderCredentials, so
    the private key is never readable there.
    """

    class Arguments:
        organisation_id = graphene.ID(required=True)

    key = graphene.Field(GCPWorkloadIdentityKeyType)

    @classmethod
    def mutate(cls, root, info, organisation_id):
        org = Organisation.objects.get(id=organisation_id)
        if not user_has_permission(
            info.context.user, "create", "IntegrationCredentials", org
        ):
            raise GraphQLError(
                "You don't have permission to create Integration Credentials"
            )

        try:
            identity = generate_workload_identity_key(org.id)
        except GCPAuthError as e:
            raise GraphQLError(str(e))

        jwks = json.dumps(identity["jwks"], indent=2)
        return GenerateGCPWorkloadIdentityKey(
            key=GCPWorkloadIdentityKeyType(
                issuer=identity["issuer"],
                subject=identity["subject"],
                key_id=identity["key_id"],
                jwks=jwks,
                sealed_identity=seal_workload_identity(
                    org.id, {**identity, "jwks": jwks}
                ),
            )
        )


class ValidateGCPWorkloadIdentity(graphene.Mutation):
    """Exchange a token with Google using credentials that aren't saved yet:
    the identity package and provider name createProviderCredentials takes.

    Google doesn't check an uploaded JWKS, so this is where a wrong key,
    issuer, subject or provider name first shows up.
    """

    class Arguments:
        organisation_id = graphene.ID(required=True)
        credentials = graphene.JSONString(required=True)

    valid = graphene.Boolean()
    error = graphene.String()

    @classmethod
    def mutate(cls, root, info, organisation_id, credentials):
        org = Organisation.objects.get(id=organisation_id)
        user = info.context.user
        if not (
            user_has_permission(user, "create", "IntegrationCredentials", org)
            or user_has_permission(user, "update", "IntegrationCredentials", org)
        ):
            raise GraphQLError(
                "You don't have permission to validate Integration Credentials"
            )

        try:
            decrypted = validate_gcp_credential_values(
                gcp_credentials_from_identity(credentials, org.id), org.id
            )
        except GraphQLError as e:
            return ValidateGCPWorkloadIdentity(valid=False, error=e.message)

        try:
            exchange_token(decrypted, interactive=True)
        except GCPAuthError as e:
            return ValidateGCPWorkloadIdentity(valid=False, error=str(e))
        return ValidateGCPWorkloadIdentity(valid=True, error=None)


def _credential_labels(keys):
    """Field names as the console labels them, e.g. VAULT SECRET ID."""
    return ", ".join(key.replace("_", " ").upper() for key in keys)


def _reject_undeclared_credential_keys(provider_id, credentials):
    """Readers branch on key presence (e.g. role_arn), so reject undeclared keys."""
    try:
        provider = Providers.get_provider_config(provider_id)
    except ValueError as exc:
        raise GraphQLError("Unsupported integration provider") from exc
    declared = set(provider["expected_credentials"] + provider["optional_credentials"])
    undeclared = sorted(set(credentials) - declared)
    if undeclared:
        raise GraphQLError(
            f"Unknown credential fields: {_credential_labels(undeclared)}"
        )


class CreateProviderCredentials(graphene.Mutation):
    class Arguments:
        org_id = graphene.ID()
        provider = graphene.String()
        name = graphene.String()
        credentials = graphene.JSONString()

    credential = graphene.Field(ProviderCredentialsType)

    @classmethod
    def mutate(cls, root, info, org_id, provider, name, credentials):

        org = Organisation.objects.get(id=org_id)

        if not user_has_permission(
            info.context.user, "create", "IntegrationCredentials", org
        ):
            raise GraphQLError(
                "You don't have permission to create Integration Credentials"
            )

        name = (name or "").strip()
        if not name or len(name) > 64:
            raise GraphQLError("Credential name must be between 1 and 64 characters")
        if not isinstance(credentials, dict):
            raise GraphQLError("Credentials must be an object")

        if provider == Providers.GCP["id"]:
            credentials = gcp_credentials_from_identity(credentials, org.id)
        _reject_undeclared_credential_keys(provider, credentials)
        validate_credential_values(provider, credentials, org.id)

        credential = ProviderCredentials.objects.create(
            organisation=org, name=name, provider=provider, credentials=credentials
        )

        return CreateProviderCredentials(credential=credential)


class UpdateProviderCredentials(graphene.Mutation):
    class Arguments:
        credential_id = graphene.ID(required=True)
        expected_revision = graphene.String(required=True)
        name = graphene.String(required=True)
        credentials = graphene.JSONString(required=True)

    credential = graphene.Field(ProviderCredentialsType)

    @classmethod
    def mutate(
        cls, root, info, credential_id, expected_revision, name, credentials
    ):
        name = (name or "").strip()
        if not name or len(name) > 64:
            raise GraphQLError("Credential name must be between 1 and 64 characters")
        if not isinstance(credentials, dict):
            raise GraphQLError("Credentials must be an object")

        with transaction.atomic():
            try:
                credential = ProviderCredentials.objects.select_for_update().get(
                    id=credential_id, deleted_at__isnull=True
                )
            except ProviderCredentials.DoesNotExist as exc:
                raise GraphQLError("Integration Credential not found") from exc
            if not user_has_permission(
                info.context.user,
                "update",
                "IntegrationCredentials",
                credential.organisation,
            ):
                raise GraphQLError(
                    "You don't have permission to update Integration Credentials"
                )
            require_credential_network_access(info, credential)
            if not hmac.compare_digest(
                str(credential.revision), str(expected_revision or "")
            ):
                raise GraphQLError(
                    "Integration Credential revision changed; refresh and try again"
                )

            if credential.provider == Providers.GCP["id"]:
                # Only the provider name can change. Phase made the signing
                # identity, so no request can set any part of it: this runs
                # before anything else looks at the submitted values.
                credentials = {
                    **credential.credentials,
                    "workload_identity_provider": (credentials or {}).get(
                        "workload_identity_provider"
                    ),
                }
            _reject_undeclared_credential_keys(credential.provider, credentials)

            # An optional value left out keeps what is stored, so replacing only
            # the secret cannot move the endpoint. A blank one clears it.
            provider_config = Providers.get_provider_config(credential.provider)
            credentials = {
                **{
                    key: credential.credentials[key]
                    for key in provider_config["optional_credentials"]
                    if key in provider_config["non_sensitive_credentials"]
                    and key in credential.credentials
                },
                **credentials,
            }

            # Sealed values never reach the client, so omitting one keeps the
            # stored value. Moving an endpoint requires re-entering them, or an
            # editor could point a stored secret at a server they control.
            omitted = [
                key
                for key in provider_config["expected_credentials"]
                + provider_config["optional_credentials"]
                if key not in provider_config["non_sensitive_credentials"]
                and key in credential.credentials
                and key not in credentials
            ]
            kept = [
                key
                for key in get_sealed_credential_keys(credential)
                if key not in credentials
            ]
            if kept:
                endpoints = Providers.get_provider_config(credential.provider)[
                    "endpoint_credentials"
                ]
                stored_endpoints = decrypt_credential_values(
                    credential.credentials, endpoints
                )
                next_endpoints = decrypt_credential_values(credentials, endpoints)
                # The console sends a blank optional endpoint as ""
                moved_endpoints = [
                    key
                    for key in endpoints
                    if (stored_endpoints.get(key) or "")
                    != (next_endpoints.get(key) or "")
                ]
                if moved_endpoints:
                    raise GraphQLError(
                        f"Re-enter {_credential_labels(kept)} to change "
                        f"{_credential_labels(moved_endpoints)}"
                    )
            credentials = {
                **{key: credential.credentials[key] for key in omitted},
                **credentials,
            }

            connection_config = validate_credential_values(
                credential.provider, credentials, credential.organisation_id
            )

            if credential.provider == Providers.GITLAB["id"]:
                check_gitlab_host_change(
                    EnvironmentSync.objects.filter(
                        authentication=credential,
                        service=ServiceConfig.GITLAB_CI["id"],
                        deleted_at=None,
                    ).select_related("authentication", "environment__app"),
                    get_gitlab_host(credentials),
                    info.context.user,
                )

            bound_connections = list(
                credential.agent_connections.select_for_update(of=("self",)).filter(
                    deleted_at__isnull=True,
                )
            )
            if (
                connection_config is None
                and bound_connections
                and credential_sets_endpoint(credential.provider)
            ):
                # A GitHub or GitLab credential may name any endpoint a sync
                # accepts. Once an Agent Connection uses it, the endpoint has
                # to be one a Connection can take its hosts from. The service
                # of such a provider has the provider's own name.
                try:
                    connection_config = get_config_registry().validate_service_config(
                        credential.provider,
                        resolve_encrypted_connection_config(
                            credential.provider, credentials
                        ),
                    )
                except (CredentialResolutionError, ConfigRegistryError) as exc:
                    raise GraphQLError(
                        f"This credential is used by an Agent Connection. {exc}"
                    ) from exc
            # A Connection of a service whose hosts come from its credential
            # (PostgreSQL, GitHub, GitLab) copies them, so it moves with the
            # credential.
            moved = [
                connection
                for connection in bound_connections
                if connection_config is not None
                and connection.config != connection_config
            ]
            if moved:
                editor = OrganisationMember.objects.get(
                    organisation=credential.organisation,
                    user=info.context.user,
                    deleted_at__isnull=True,
                )

            credential.name = name
            credential.credentials = credentials
            credential.save()

            previous_configs = {}
            ended_allows = {}
            for connection in moved:
                previous_configs[connection.id] = deepcopy(connection.config or {})
                if (connection.config or {}).get("hosts") != connection_config.get(
                    "hosts"
                ):
                    connection.host_rules_version = str(uuid4())
                    connection.host_rules_approved_version = ""
                    connection.host_rules_approved_by = None
                    connection.host_rules_authored_by = editor
                elif (
                    connection_config.get("hosts")
                    and connection.host_rules_authored_by_id is None
                ):
                    # The author's account is gone; the editor keeps the hosts.
                    connection.host_rules_authored_by = editor
                connection.config = connection_config
                connection.updated_by = editor
                try:
                    connection.full_clean()
                except ValidationError as exc:
                    raise GraphQLError("; ".join(exc.messages)) from exc
                connection.save()
                ended_allows[connection.id] = end_allows_on_moved_hosts(
                    connection, previous_configs[connection.id]
                )

            # Every Workflow that uses the credential fetches it again,
            # whether or not its Connection moved.
            workflow_ids = connection_workflow_ids(
                item.id
                for item in bound_connections
                if item.state == AgentConnection.ACTIVE
            )
            # Event ingest locks a Workflow before its Connection.
            transaction.on_commit(lambda: move_config_generation(workflow_ids))

        if moved:
            actor_type, actor_id, actor_metadata = get_actor_info_from_graphql(
                info, organisation=credential.organisation
            )
            ip_address, user_agent = get_resolver_request_meta(info.context)
            for connection in moved:
                log_audit_event(
                    organisation=credential.organisation,
                    event_type=AuditEvent.UPDATE,
                    resource_type=AuditEvent.AGENT_CONNECTION,
                    resource_id=str(connection.id),
                    actor_type=actor_type,
                    actor_id=actor_id,
                    actor_metadata=actor_metadata,
                    resource_metadata={
                        "service_type": connection.service_type,
                        "credential_id": str(credential.id),
                        **ended_allows[connection.id],
                    },
                    old_values={"config": previous_configs[connection.id]},
                    new_values={"config": connection.config},
                    description=(
                        f"Moved Agent Connection '{connection.name}' with its "
                        f"credential '{credential.name}'"
                    ),
                    ip_address=ip_address,
                    user_agent=user_agent,
                )

        return UpdateProviderCredentials(credential=credential)


class DeleteProviderCredentials(graphene.Mutation):
    class Arguments:
        credential_id = graphene.ID()

    ok = graphene.Boolean()

    @classmethod
    def mutate(cls, root, info, credential_id):
        with transaction.atomic():
            try:
                credential = ProviderCredentials.objects.select_for_update().get(
                    id=credential_id, deleted_at=None
                )
            except ProviderCredentials.DoesNotExist as exc:
                raise GraphQLError("Integration Credential not found") from exc

            if not user_has_permission(
                info.context.user,
                "delete",
                "IntegrationCredentials",
                credential.organisation,
            ):
                raise GraphQLError(
                    "You don't have permission to delete Integration Credentials"
                )
            require_credential_network_access(info, credential)

            if credential.agent_connections.filter(deleted_at=None).exists():
                raise GraphQLError(
                    "This credential is used by an Agent Connection and cannot be deleted"
                )

            credential.delete()

        return DeleteProviderCredentials(ok=True)


class CreateCloudflarePagesSync(graphene.Mutation):
    class Arguments:
        env_id = graphene.ID()
        path = graphene.String()
        credential_id = graphene.ID()
        project_name = graphene.String()
        deployment_id = graphene.ID()
        project_env = graphene.String()

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        env_id,
        path,
        credential_id,
        project_name,
        deployment_id,
        project_env,
    ):
        service_id = "cloudflare_pages"
        service_config = ServiceConfig.get_service_config(service_id)

        env = Environment.objects.get(id=env_id)

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )

        if not env.app.sse_enabled:
            raise GraphQLError("Syncing is not enabled for this environment!")

        if not user_can_access_app(info.context.user.userId, env.app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_can_access_environment(info.context.user.userId, env.id):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "create",
            "Integrations",
            env.app.organisation,
            True,
            app=env.app,
        ):
            raise GraphQLError("You don't have permission to create Integrations")

        sync_options = {
            "project_name": project_name,
            "deployment_id": deployment_id,
            "environment": project_env,
        }

        existing_syncs = EnvironmentSync.objects.filter(
            environment__app_id=env.app.id, service=service_id, deleted_at=None
        )

        for es in existing_syncs:
            if es.options == sync_options:
                raise GraphQLError(
                    "A sync already exists for this Cloudflare Pages deployment!"
                )

        sync = EnvironmentSync.objects.create(
            environment=env,
            path=normalize_path_string(path),
            service=service_id,
            options=sync_options,
            authentication_id=credential_id,
        )

        trigger_sync_tasks(sync)

        return CreateCloudflarePagesSync(sync=sync)


class CreateAWSSecretsManagerSync(graphene.Mutation):
    class Arguments:
        env_id = graphene.ID()
        path = graphene.String()
        credential_id = graphene.ID()
        secret_name = graphene.String()
        kms_id = graphene.String(required=False)

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(cls, root, info, env_id, path, credential_id, secret_name, kms_id=None):
        service_id = "aws_secrets_manager"

        env = Environment.objects.get(id=env_id)

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )

        if not env.app.sse_enabled:
            raise GraphQLError("Syncing is not enabled for this environment!")

        if not user_can_access_app(info.context.user.userId, env.app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_can_access_environment(info.context.user.userId, env.id):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "create",
            "Integrations",
            env.app.organisation,
            True,
            app=env.app,
        ):
            raise GraphQLError("You don't have permission to create Integrations")

        sync_options = {}

        sync_options["secret_name"] = secret_name

        if kms_id:
            sync_options["kms_id"] = kms_id

        existing_syncs = EnvironmentSync.objects.filter(
            environment__app_id=env.app.id,
            service=service_id,
            authentication_id=credential_id,
            deleted_at=None,
        )

        for es in existing_syncs:
            if es.options == sync_options:
                raise GraphQLError("This app is already synced with this AWS Secret!")

        sync = EnvironmentSync.objects.create(
            environment=env,
            path=normalize_path_string(path),
            service=service_id,
            options=sync_options,
            authentication_id=credential_id,
        )

        trigger_sync_tasks(sync)

        return CreateAWSSecretsManagerSync(sync=sync)


class CreateGitHubActionsSync(graphene.Mutation):
    class Arguments:
        env_id = graphene.ID()
        path = graphene.String()
        credential_id = graphene.ID()
        repo_name = graphene.String(required=False)
        owner = graphene.String()
        environment_name = graphene.String(required=False)
        org_sync = graphene.Boolean(required=False)
        repo_visibility = graphene.String(required=False)

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        env_id,
        path,
        credential_id,
        repo_name=None,
        owner=None,
        environment_name=None,
        org_sync=False,
        repo_visibility="all",
    ):
        service_id = "github_actions"
        service_config = ServiceConfig.get_service_config(service_id)

        env = Environment.objects.get(id=env_id)

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )

        if not env.app.sse_enabled:
            raise GraphQLError("Syncing is not enabled for this environment!")

        if not user_can_access_app(info.context.user.userId, env.app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_can_access_environment(info.context.user.userId, env.id):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "create",
            "Integrations",
            env.app.organisation,
            True,
            app=env.app,
        ):
            raise GraphQLError("You don't have permission to create Integrations")

        if org_sync:
            sync_options = {
                "org": owner,
                "org_sync": True,
                "visibility": repo_visibility or "all",
            }
        else:
            if not repo_name:
                raise GraphQLError("Repository name is required for repository syncs")
            sync_options = {"repo_name": repo_name, "owner": owner}
            if environment_name:
                sync_options["environment_name"] = environment_name

        existing_syncs = EnvironmentSync.objects.filter(
            environment__app_id=env.app.id, service=service_id, deleted_at=None
        )

        for es in existing_syncs:
            # Block duplicate org syncs to the same org regardless of visibility
            if (
                org_sync
                and es.options.get("org") == owner
                and es.options.get("org_sync")
            ):
                raise GraphQLError(
                    "A sync already exists for this GitHub organization!"
                )
            # Repo syncs must match all options to be considered duplicate
            if not org_sync and es.options == sync_options:
                raise GraphQLError("A sync already exists for this GitHub repo!")

        sync = EnvironmentSync.objects.create(
            environment=env,
            path=normalize_path_string(path),
            service=service_id,
            options=sync_options,
            authentication_id=credential_id,
        )

        trigger_sync_tasks(sync)

        return CreateGitHubActionsSync(sync=sync)


class CreateGitHubDependabotSync(graphene.Mutation):
    class Arguments:
        env_id = graphene.ID()
        path = graphene.String()
        credential_id = graphene.ID()
        repo_name = graphene.String(required=False)
        owner = graphene.String()
        org_sync = graphene.Boolean(required=False)
        repo_visibility = graphene.String(required=False)

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        env_id,
        path,
        credential_id,
        repo_name=None,
        owner=None,
        org_sync=False,
        repo_visibility="all",
    ):
        service_id = "github_dependabot"

        env = Environment.objects.get(id=env_id)

        if not owner:
            raise GraphQLError("Owner is required for GitHub Dependabot syncs")

        if not env.app.sse_enabled:
            raise GraphQLError("Syncing is not enabled for this environment!")

        if not user_can_access_app(info.context.user.userId, env.app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_can_access_environment(info.context.user.userId, env.id):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "create",
            "Integrations",
            env.app.organisation,
            True,
            app=env.app,
        ):
            raise GraphQLError("You don't have permission to create Integrations")

        if org_sync:
            sync_options = {
                "org": owner,
                "org_sync": True,
                "visibility": repo_visibility or "all",
            }
        else:
            if not repo_name:
                raise GraphQLError("Repository name is required for repository syncs")
            sync_options = {"repo_name": repo_name, "owner": owner}

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )

        existing_syncs = EnvironmentSync.objects.filter(
            environment__app_id=env.app.id, service=service_id, deleted_at=None
        )

        for es in existing_syncs:
            if (
                org_sync
                and es.options.get("org") == owner
                and es.options.get("org_sync")
                and es.options.get("visibility", "all")
                == sync_options.get("visibility", "all")
            ):
                raise GraphQLError(
                    "A sync already exists for this GitHub organization!"
                )
            if not org_sync and es.options == sync_options:
                raise GraphQLError("A sync already exists for this GitHub repo!")

        sync = EnvironmentSync.objects.create(
            environment=env,
            path=normalize_path_string(path),
            service=service_id,
            options=sync_options,
            authentication_id=credential_id,
        )

        trigger_sync_tasks(sync)

        return CreateGitHubDependabotSync(sync=sync)


class CreateVaultSync(graphene.Mutation):
    class Arguments:
        env_id = graphene.ID()
        path = graphene.String()
        credential_id = graphene.ID()
        engine = graphene.String()
        vault_path = graphene.String()

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(cls, root, info, env_id, path, credential_id, engine, vault_path):
        service_id = "hashicorp_vault"
        service_config = ServiceConfig.get_service_config(service_id)

        env = Environment.objects.get(id=env_id)

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )

        if not env.app.sse_enabled:
            raise GraphQLError("Syncing is not enabled for this environment!")

        if not user_can_access_app(info.context.user.userId, env.app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_can_access_environment(info.context.user.userId, env.id):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "create",
            "Integrations",
            env.app.organisation,
            True,
            app=env.app,
        ):
            raise GraphQLError("You don't have permission to create Integrations")

        sync_options = {"engine": engine, "path": vault_path}

        existing_syncs = EnvironmentSync.objects.filter(
            environment__app_id=env.app.id, service=service_id, deleted_at=None
        )

        for es in existing_syncs:
            if es.options == sync_options:
                raise GraphQLError("A sync already exists for this Vault path!")

        sync = EnvironmentSync.objects.create(
            environment=env,
            path=normalize_path_string(path),
            service=service_id,
            options=sync_options,
            authentication_id=credential_id,
        )

        trigger_sync_tasks(sync)

        return CreateVaultSync(sync=sync)


class CreateNomadSync(graphene.Mutation):
    class Arguments:
        env_id = graphene.ID()
        path = graphene.String()
        credential_id = graphene.ID()
        nomad_path = graphene.String()
        nomad_namespace = graphene.String()

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(
        cls, root, info, env_id, path, credential_id, nomad_path, nomad_namespace
    ):
        service_id = "hashicorp_nomad"
        service_config = ServiceConfig.get_service_config(service_id)

        env = Environment.objects.get(id=env_id)

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )

        if not env.app.sse_enabled:
            raise GraphQLError("Syncing is not enabled for this environment!")

        if not user_can_access_app(info.context.user.userId, env.app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_can_access_environment(info.context.user.userId, env.id):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "create",
            "Integrations",
            env.app.organisation,
            True,
            app=env.app,
        ):
            raise GraphQLError("You don't have permission to create Integrations")

        sync_options = {"path": nomad_path, "namespace": nomad_namespace}

        existing_syncs = EnvironmentSync.objects.filter(
            environment__app_id=env.app.id, service=service_id, deleted_at=None
        )

        for es in existing_syncs:
            if es.options == sync_options:
                raise GraphQLError("A sync already exists for this Nomad path!")

        sync = EnvironmentSync.objects.create(
            environment=env,
            path=normalize_path_string(path),
            service=service_id,
            options=sync_options,
            authentication_id=credential_id,
        )

        trigger_sync_tasks(sync)

        return CreateNomadSync(sync=sync)


class CreateGitLabCISync(graphene.Mutation):
    class Arguments:
        env_id = graphene.ID()
        path = graphene.String()
        credential_id = graphene.ID()
        resource_path = graphene.String()
        resource_id = graphene.String()
        is_group = graphene.Boolean()
        masked = graphene.Boolean()
        protected = graphene.Boolean()
        environment_scope = graphene.String(required=False)

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        env_id,
        path,
        credential_id,
        resource_path,
        resource_id,
        is_group,
        masked,
        protected,
        environment_scope=None,
    ):
        service_id = "gitlab_ci"
        service_config = ServiceConfig.get_service_config(service_id)

        env = Environment.objects.get(id=env_id)

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )

        if not env.app.sse_enabled:
            raise GraphQLError("Syncing is not enabled for this environment!")

        if not user_can_access_app(info.context.user.userId, env.app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_can_access_environment(info.context.user.userId, env.id):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "create",
            "Integrations",
            env.app.organisation,
            True,
            app=env.app,
        ):
            raise GraphQLError("You don't have permission to create Integrations")

        try:
            environment_scope = normalize_environment_scope(environment_scope)
        except ValueError as ex:
            raise GraphQLError(str(ex))

        sync_options = {
            "resource_path": resource_path,
            "resource_id": resource_id,
            "is_group": is_group,
            "masked": masked,
            "protected": protected,
            "environment_scope": environment_scope,
        }

        existing_syncs = EnvironmentSync.objects.filter(
            environment__app__organisation=env.app.organisation,
            service=service_id,
            deleted_at=None,
        )

        if existing_syncs:
            conflict = gitlab_sync_conflict(
                sync_options,
                get_gitlab_host(authentication.credentials),
                env.app.id,
                existing_syncs,
            )
            if conflict:
                raise GraphQLError(conflict)

        sync = EnvironmentSync.objects.create(
            environment=env,
            path=normalize_path_string(path),
            service=service_id,
            options=sync_options,
            authentication_id=credential_id,
        )

        trigger_sync_tasks(sync)

        return CreateGitLabCISync(sync=sync)


class CreateRailwaySync(graphene.Mutation):
    class Arguments:
        env_id = graphene.ID()
        path = graphene.String()
        credential_id = graphene.ID()
        railway_project = graphene.Argument(RailwayResourceInput)
        railway_environment = graphene.Argument(RailwayResourceInput)
        railway_service = graphene.Argument(RailwayResourceInput, required=False)

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        env_id,
        path,
        credential_id,
        railway_project,
        railway_environment,
        railway_service=None,
    ):
        service_id = "railway"
        service_config = ServiceConfig.get_service_config(service_id)

        env = Environment.objects.get(id=env_id)

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )

        if not env.app.sse_enabled:
            raise GraphQLError("Syncing is not enabled for this environment!")

        if not user_can_access_app(info.context.user.userId, env.app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_can_access_environment(info.context.user.userId, env.id):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "create",
            "Integrations",
            env.app.organisation,
            True,
            app=env.app,
        ):
            raise GraphQLError("You don't have permission to create Integrations")

        sync_options = {
            "project": {"id": railway_project.id, "name": railway_project.name},
            "environment": {
                "id": railway_environment.id,
                "name": railway_environment.name,
            },
        }

        if railway_service:
            sync_options["service"] = {
                "id": railway_service.id,
                "name": railway_service.name,
            }

        existing_syncs = EnvironmentSync.objects.filter(
            environment__app_id=env.app.id, service=service_id, deleted_at=None
        )

        for es in existing_syncs:
            if es.options == sync_options:
                raise GraphQLError(
                    f"A sync already exists for this Railway environment!"
                )

        sync = EnvironmentSync.objects.create(
            environment=env,
            path=normalize_path_string(path),
            service=service_id,
            options=sync_options,
            authentication_id=credential_id,
        )

        trigger_sync_tasks(sync)

        return CreateRailwaySync(sync=sync)


class CreateSupabaseSync(graphene.Mutation):
    class Arguments:
        env_id = graphene.ID()
        path = graphene.String()
        credential_id = graphene.ID()
        project_ref = graphene.String()
        project_name = graphene.String()

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        env_id,
        path,
        credential_id,
        project_ref,
        project_name,
    ):
        service_id = "supabase_edge_functions"
        service_config = ServiceConfig.get_service_config(service_id)

        env = Environment.objects.get(id=env_id)

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )

        if not env.app.sse_enabled:
            raise GraphQLError("Syncing is not enabled for this environment!")

        if not user_can_access_app(info.context.user.userId, env.app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_can_access_environment(info.context.user.userId, env.id):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "create",
            "Integrations",
            env.app.organisation,
            True,
            app=env.app,
        ):
            raise GraphQLError("You don't have permission to create Integrations")

        sync_options = {
            "project_ref": project_ref,
            "project_name": project_name,
        }

        existing_syncs = EnvironmentSync.objects.filter(
            environment__app_id=env.app.id, service=service_id, deleted_at=None
        )

        # Compare by ref only — project_name is display metadata
        for es in existing_syncs:
            if es.options.get("project_ref") == project_ref:
                raise GraphQLError("A sync already exists for this Supabase project!")

        sync = EnvironmentSync.objects.create(
            environment=env,
            path=normalize_path_string(path),
            service=service_id,
            options=sync_options,
            authentication_id=credential_id,
        )

        trigger_sync_tasks(sync)

        return CreateSupabaseSync(sync=sync)


class CreateCoolifySync(graphene.Mutation):
    class Arguments:
        env_id = graphene.ID()
        path = graphene.String()
        credential_id = graphene.ID()
        application_uuid = graphene.String()
        application_name = graphene.String()
        sync_preview = graphene.Boolean(required=False)

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        env_id,
        path,
        credential_id,
        application_uuid,
        application_name,
        sync_preview=False,
    ):
        service_id = "coolify"

        # It goes into the API path, so only a bare Coolify id is accepted
        if not isinstance(application_uuid, str) or not COOLIFY_UUID_PATTERN.fullmatch(
            application_uuid
        ):
            raise GraphQLError("Invalid Coolify application id")
        service_config = ServiceConfig.get_service_config(service_id)

        env = Environment.objects.get(id=env_id)

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )

        if not env.app.sse_enabled:
            raise GraphQLError("Syncing is not enabled for this environment!")

        if not user_can_access_app(info.context.user.userId, env.app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_can_access_environment(info.context.user.userId, env.id):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "create",
            "Integrations",
            env.app.organisation,
            True,
            app=env.app,
        ):
            raise GraphQLError("You don't have permission to create Integrations")

        sync_options = {
            "application_uuid": application_uuid,
            "application_name": application_name,
            "sync_preview": bool(sync_preview),
        }

        # Checked org-wide, not per app: two syncs to one application would
        # delete each other's variables.
        existing_syncs = EnvironmentSync.objects.filter(
            environment__app__organisation=env.app.organisation,
            service=service_id,
            deleted_at=None,
        )

        # Compare by uuid only — application_name is display metadata
        for es in existing_syncs:
            if es.options.get("application_uuid") == application_uuid:
                raise GraphQLError(
                    "A sync already exists for this Coolify application!"
                )

        sync = EnvironmentSync.objects.create(
            environment=env,
            path=normalize_path_string(path),
            service=service_id,
            options=sync_options,
            authentication_id=credential_id,
        )

        trigger_sync_tasks(sync)

        return CreateCoolifySync(sync=sync)


class CreateVercelSync(graphene.Mutation):
    class Arguments:
        env_id = graphene.ID()
        path = graphene.String()
        credential_id = graphene.ID()
        team_id = graphene.String()
        team_name = graphene.String()
        project_id = graphene.String()
        project_name = graphene.String()
        environment = graphene.String()
        secret_type = graphene.String()

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        env_id,
        path,
        credential_id,
        team_id,
        team_name,
        project_id,
        project_name,
        environment="production",
        secret_type="encrypted",
    ):
        service_id = "vercel"

        env = Environment.objects.get(id=env_id)

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )

        if not env.app.sse_enabled:
            raise GraphQLError("Syncing is not enabled for this environment!")

        if not user_can_access_app(info.context.user.userId, env.app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_can_access_environment(info.context.user.userId, env.id):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "create",
            "Integrations",
            env.app.organisation,
            True,
            app=env.app,
        ):
            raise GraphQLError("You don't have permission to create Integrations")

        sync_options = {
            "project": {"id": project_id, "name": project_name},
            "team": {"id": team_id, "name": team_name},
            "environment": environment,
            "secret_type": secret_type,
        }

        existing_syncs = EnvironmentSync.objects.filter(
            environment__app_id=env.app.id, service=service_id, deleted_at=None
        )

        for es in existing_syncs:
            if es.options == sync_options:
                raise GraphQLError("A sync already exists for this Vercel project!")

        sync = EnvironmentSync.objects.create(
            environment=env,
            path=normalize_path_string(path),
            service=service_id,
            options=sync_options,
            authentication_id=credential_id,
        )

        trigger_sync_tasks(sync)

        return CreateVercelSync(sync=sync)


class CreateAzureKeyVaultSync(graphene.Mutation):
    class Arguments:
        env_id = graphene.ID()
        path = graphene.String()
        credential_id = graphene.ID()
        vault_uri = graphene.String()
        sync_mode = graphene.String()
        secret_name = graphene.String(required=False)

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(
        cls, root, info, env_id, path, credential_id, vault_uri, sync_mode, secret_name=None
    ):
        service_id = "azure_key_vault"

        # Validate sync_mode
        if sync_mode not in ("individual", "blob"):
            raise GraphQLError("Invalid sync mode. Must be 'individual' or 'blob'.")

        # Validate and normalize vault_uri
        try:
            vault_uri = validate_vault_uri(vault_uri)
        except ValueError as e:
            raise GraphQLError(str(e))

        env = Environment.objects.get(id=env_id)

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )

        if not env.app.sse_enabled:
            raise GraphQLError("Syncing is not enabled for this environment!")

        if not user_can_access_app(info.context.user.userId, env.app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_can_access_environment(info.context.user.userId, env.id):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "create",
            "Integrations",
            env.app.organisation,
            True,
            app=env.app,
        ):
            raise GraphQLError("You don't have permission to create Integrations")

        if sync_mode == "blob" and not secret_name:
            raise GraphQLError("Secret name is required for blob sync mode")

        if secret_name and not re.match(r'^[a-zA-Z0-9-]+$', secret_name):
            raise GraphQLError("Secret name can only contain alphanumeric characters and hyphens")

        sync_options = {
            "vault_uri": vault_uri,
            "sync_mode": sync_mode,
        }

        if sync_mode == "blob":
            sync_options["secret_name"] = secret_name

        existing_syncs = EnvironmentSync.objects.filter(
            environment__app_id=env.app.id,
            service=service_id,
            deleted_at=None,
        )

        for es in existing_syncs:
            if es.options == sync_options:
                raise GraphQLError(
                    "A sync already exists for this Azure Key Vault configuration!"
                )

        sync = EnvironmentSync.objects.create(
            environment=env,
            path=normalize_path_string(path),
            service=service_id,
            options=sync_options,
            authentication_id=credential_id,
        )

        trigger_sync_tasks(sync)

        return CreateAzureKeyVaultSync(sync=sync)


class CreateGCPSecretManagerSync(graphene.Mutation):
    class Arguments:
        env_id = graphene.ID()
        path = graphene.String()
        credential_id = graphene.ID()
        project_id = graphene.String()
        location = graphene.String()
        sync_mode = graphene.String()
        secret_name = graphene.String(required=False)
        prefix = graphene.String(required=False)
        kms_key_name = graphene.String(required=False)

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        env_id,
        path,
        credential_id,
        project_id,
        location,
        sync_mode,
        secret_name=None,
        prefix=None,
        kms_key_name=None,
    ):
        service_id = ServiceConfig.GCP_SECRET_MANAGER["id"]

        if sync_mode not in ("individual", "blob"):
            raise GraphQLError("Invalid sync mode. Must be 'individual' or 'blob'.")

        try:
            project_id = validate_project_id(project_id)
            location = validate_location(location)
            kms_key_name = validate_kms_key_name(kms_key_name, location)
            if sync_mode == "blob":
                secret_name = validate_secret_id(secret_name)
            else:
                prefix = validate_prefix(prefix)
        except ValueError as e:
            raise GraphQLError(str(e))

        env = Environment.objects.get(id=env_id)

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )
        if authentication.provider != Providers.GCP["id"]:
            raise GraphQLError(
                "These credentials can't be used with GCP Secret Manager."
            )

        if not env.app.sse_enabled:
            raise GraphQLError("Syncing is not enabled for this environment!")

        if not user_can_access_app(info.context.user.userId, env.app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_can_access_environment(info.context.user.userId, env.id):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "create",
            "Integrations",
            env.app.organisation,
            True,
            app=env.app,
        ):
            raise GraphQLError("You don't have permission to create Integrations")

        sync_options = {
            "project_id": project_id,
            "location": location,
            "sync_mode": sync_mode,
        }
        if sync_mode == "blob":
            sync_options["secret_name"] = secret_name
        else:
            sync_options["prefix"] = prefix
        if kms_key_name:
            sync_options["kms_key_name"] = kms_key_name

        # Checked org-wide, not per app: two syncs writing the same secret
        # names would fail against each other's ownership labels.
        target_key = "secret_name" if sync_mode == "blob" else "prefix"
        existing_syncs = EnvironmentSync.objects.filter(
            environment__app__organisation=env.app.organisation,
            service=service_id,
            deleted_at=None,
        )
        for es in existing_syncs:
            if (
                es.options.get("project_id") == project_id
                and es.options.get("location") == location
                and es.options.get("sync_mode", "individual") == sync_mode
                and es.options.get(target_key, "") == sync_options[target_key]
            ):
                raise GraphQLError(
                    "Another sync already writes to these secrets in this project "
                    "and location."
                )

        sync = EnvironmentSync.objects.create(
            environment=env,
            path=normalize_path_string(path),
            service=service_id,
            options=sync_options,
            authentication_id=credential_id,
        )

        trigger_sync_tasks(sync)

        return CreateGCPSecretManagerSync(sync=sync)


class DeleteSync(graphene.Mutation):
    class Arguments:
        sync_id = graphene.ID()

    ok = graphene.Boolean()

    @classmethod
    def mutate(cls, root, info, sync_id):
        env_sync = EnvironmentSync.objects.get(id=sync_id)

        if not user_can_access_environment(
            info.context.user.userId, env_sync.environment.id
        ):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "delete",
            "Integrations",
            env_sync.environment.app.organisation,
            True,
            app=env_sync.environment.app,
        ):
            raise GraphQLError("You don't have permission to delete Integrations")

        env_sync.delete()

        return DeleteSync(ok=True)


class ToggleSyncActive(graphene.Mutation):
    class Arguments:
        sync_id = graphene.ID()

    ok = graphene.Boolean()

    @classmethod
    def mutate(cls, root, info, sync_id):
        env_sync = EnvironmentSync.objects.get(id=sync_id)

        if not user_can_access_environment(
            info.context.user.userId, env_sync.environment.id
        ):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "update",
            "Integrations",
            env_sync.environment.app.organisation,
            True,
            app=env_sync.environment.app,
        ):
            raise GraphQLError("You don't have permission to update Integrations")

        env_sync.is_active = not env_sync.is_active
        # Only what changed: the row was read a while ago, and its path may
        # have been rewritten since by a folder rename.
        env_sync.save(update_fields=["is_active", "updated_at"])

        if env_sync.is_active:
            trigger_sync_tasks(env_sync)

        return ToggleSyncActive(ok=True)


class TriggerSync(graphene.Mutation):
    class Arguments:
        sync_id = graphene.ID()

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(cls, root, info, sync_id):
        env_sync = EnvironmentSync.objects.get(id=sync_id)

        if not user_can_access_environment(
            info.context.user.userId, env_sync.environment.id
        ):
            raise GraphQLError("You don't have access to this environment")

        # Match the console gate: creating a sync also triggers it, so either
        # permission may run one
        can_trigger = any(
            user_has_permission(
                info.context.user,
                action,
                "Integrations",
                env_sync.environment.app.organisation,
                True,
                app=env_sync.environment.app,
            )
            for action in ("update", "create")
        )
        if not can_trigger:
            raise GraphQLError("You don't have permission to trigger syncs")

        trigger_sync_tasks(env_sync)

        return TriggerSync(sync=env_sync)


class UpdateSyncAuthentication(graphene.Mutation):
    class Arguments:
        sync_id = graphene.ID()
        credential_id = graphene.ID()

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(cls, root, info, sync_id, credential_id):
        env_sync = EnvironmentSync.objects.get(id=sync_id)

        if not user_can_access_environment(
            info.context.user.userId, env_sync.environment.id
        ):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "update",
            "Integrations",
            env_sync.environment.app.organisation,
            True,
            app=env_sync.environment.app,
        ):
            raise GraphQLError("You don't have permission to update Integrations")

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env_sync.environment.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )

        if env_sync.service == ServiceConfig.GITLAB_CI["id"]:
            check_gitlab_host_change(
                [env_sync],
                get_gitlab_host(authentication.credentials),
                info.context.user,
            )

        env_sync.authentication_id = credential_id
        # As with the switch above: not the path a rename may have moved
        env_sync.save(update_fields=["authentication", "updated_at"])

        return UpdateSyncAuthentication(sync=env_sync)


class CreateCloudflareWorkersSync(graphene.Mutation):
    class Arguments:
        env_id = graphene.ID()
        path = graphene.String()
        credential_id = graphene.ID()
        worker_name = graphene.String()

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        env_id,
        path,
        credential_id,
        worker_name,
    ):
        service_id = "cloudflare_workers"
        service_config = ServiceConfig.get_service_config(service_id)

        env = Environment.objects.get(id=env_id)

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )

        if not env.app.sse_enabled:
            raise GraphQLError("Syncing is not enabled for this environment!")

        if not user_can_access_app(info.context.user.userId, env.app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_can_access_environment(info.context.user.userId, env.id):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "create",
            "Integrations",
            env.app.organisation,
            True,
            app=env.app,
        ):
            raise GraphQLError("You don't have permission to create Integrations")

        sync_options = {
            "worker_name": worker_name,
        }

        existing_syncs = EnvironmentSync.objects.filter(
            environment__app_id=env.app.id, service=service_id, deleted_at=None
        )

        for es in existing_syncs:
            if es.options == sync_options:
                raise GraphQLError("A sync already exists for this Cloudflare Worker!")

        sync = EnvironmentSync.objects.create(
            environment=env,
            path=normalize_path_string(path),
            service=service_id,
            options=sync_options,
            authentication_id=credential_id,
        )

        trigger_sync_tasks(sync)

        return CreateCloudflareWorkersSync(sync=sync)


class CreateRenderSync(graphene.Mutation):
    class Arguments:
        env_id = graphene.ID()
        path = graphene.String()
        credential_id = graphene.ID()
        resource_id = graphene.String()
        resource_name = graphene.String()
        resource_type = graphene.Argument(RenderResourceType)
        secret_file_name = graphene.String(required=False)

    sync = graphene.Field(EnvironmentSyncType)

    @classmethod
    def mutate(
        cls,
        root,
        info,
        env_id,
        path,
        credential_id,
        resource_id,
        resource_name,
        resource_type,
        secret_file_name,
    ):
        service_type = "render"
        service_config = ServiceConfig.get_service_config(service_type)

        env = Environment.objects.get(id=env_id)

        authentication = ProviderCredentials.objects.get(id=credential_id)
        if authentication.organisation != env.app.organisation:
            raise GraphQLError(
                "The credential provided does not belong to this organization."
            )

        if not env.app.sse_enabled:
            raise GraphQLError("Syncing is not enabled for this environment!")

        if not user_can_access_app(info.context.user.userId, env.app.id):
            raise GraphQLError("You don't have access to this app")

        if not user_can_access_environment(info.context.user.userId, env.id):
            raise GraphQLError("You don't have access to this environment")

        if not user_has_permission(
            info.context.user,
            "create",
            "Integrations",
            env.app.organisation,
            True,
            app=env.app,
        ):
            raise GraphQLError("You don't have permission to create Integrations")

        sync_options = {
            "resource_id": resource_id,
            "resource_name": resource_name,
            "resource_type": resource_type.value,
            "secret_file_name": secret_file_name,
        }

        existing_syncs = EnvironmentSync.objects.filter(
            environment__app_id=env.app.id, service=service_type, deleted_at=None
        )

        for es in existing_syncs:
            if es.options == sync_options:
                raise GraphQLError("A sync already exists for this Render service!")

        sync = EnvironmentSync.objects.create(
            environment=env,
            path=normalize_path_string(path),
            service=service_type,
            options=sync_options,
            authentication_id=credential_id,
        )

        trigger_sync_tasks(sync)

        return CreateRenderSync(sync=sync)
