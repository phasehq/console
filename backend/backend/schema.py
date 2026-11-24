from api.utils.syncing.cloudflare.pages import CloudFlarePagesType
from api.utils.syncing.cloudflare.workers import CloudflareWorkerType
from api.utils.syncing.aws.secrets_manager import AWSSecretType
from api.utils.syncing.github.actions import GitHubRepoType, GitHubOrgType
from api.utils.syncing.gitlab.main import GitLabGroupType, GitLabProjectType
from api.utils.syncing.railway.main import RailwayProjectType
from api.utils.syncing.render.main import RenderEnvGroupType, RenderServiceType
from api.utils.syncing.supabase.main import SupabaseProjectType
from api.utils.syncing.coolify.main import CoolifyApplicationType
from api.models import AuditEvent
from api.utils.syncing.azure.key_vault import AzureKeyVaultSecretType
from api.utils.syncing.gcp.secret_manager import GCPSecretType
from api.utils.database import get_approximate_count
from ee.integrations.secrets.dynamic.graphene.mutations import (
    DeleteDynamicSecretMutation,
    LeaseDynamicSecret,
    RenewLeaseMutation,
    RevokeLeaseMutation,
)
from ee.integrations.secrets.dynamic.graphene.types import (
    DynamicSecretCloneSpecType,
    DynamicSecretProviderType,
    DynamicSecretType,
)
from ee.integrations.secrets.dynamic.aws.graphene.mutations import (
    CreateAWSDynamicSecretMutation,
    UpdateAWSDynamicSecretMutation,
)
from ee.integrations.secrets.dynamic.graphene.queries import (
    resolve_dynamic_secret_clone_spec,
    resolve_dynamic_secret_providers,
    resolve_dynamic_secrets,
)
_ROTATION_AVAILABLE = False
try:
    from ee.integrations.secrets.rotation.graphene.types import (
        OpenAIProjectType,
        RotatingSecretType,
        RotationCloneSpecType,
        RotationProviderType,
    )
    from ee.integrations.secrets.rotation.graphene.queries import (
        resolve_openai_projects,
        resolve_rotating_secrets,
        resolve_rotation_clone_spec,
        resolve_rotation_provider_import_template,
        resolve_rotation_providers,
    )
    from ee.integrations.secrets.rotation.graphene.mutations import (
        CreateRotatingSecretMutation,
        DeleteRotatingSecretMutation,
        ManualRotateRotatingSecretMutation,
        PauseRotatingSecretMutation,
        ResumeRotatingSecretMutation,
        RevokeRotatingSecretCredentialMutation,
        UpdateRotatingSecretMutation,
        ValidateRotationCredentialsMutation,
    )

    _ROTATION_AVAILABLE = True
except ImportError:
    pass
_LOG_STREAMS_AVAILABLE = False
try:
    from ee.integrations.logs.streams.graphene.types import (
        LogStreamDeliveryHistoryType,
        LogStreamProviderType,
        LogStreamSourceType,
        LogStreamType,
    )
    from ee.integrations.logs.streams.graphene.queries import (
        resolve_log_stream_deliveries,
        resolve_log_stream_providers,
        resolve_log_stream_sources,
        resolve_log_streams,
    )
    from ee.integrations.logs.streams.graphene.mutations import (
        CreateLogStreamMutation,
        DeleteLogStreamMutation,
        RetryLogStreamDeliveryMutation,
        TestLogStreamConnectionMutation,
        ToggleLogStreamMutation,
        UpdateLogStreamMutation,
    )

    _LOG_STREAMS_AVAILABLE = True
except ImportError:
    pass

from .graphene.agents.types import (
    AgentConnectionPresetType,
    AgentConnectionType,
    AgentEventPageType,
    AgentMembershipType,
    AgentRequestQueueType,
    AgentRequestType,
    AgentServiceTemplateType,
    AgentSessionType,
    AgentSettingsType,
    AgentType,
    AgentWorkflowType,
    AppAgentAccessType,
)
from .graphene.agents.queries import (
    resolve_app_agent_access,
    resolve_agent_connection_presets,
    resolve_agent_connections,
    resolve_agent_events,
    resolve_agent_memberships,
    resolve_agent_request_queue,
    resolve_agent_request_reviewer_candidates,
    resolve_agent_requests,
    resolve_agent_service_templates,
    resolve_agent_sessions,
    resolve_agent_settings,
    resolve_agent_workflows,
    resolve_agents,
)
from .graphene.agents.mutations import (
    ApproveAgentConnectionHostRulesMutation,
    ApproveAgentRequestActionMutation,
    AllowAgentConnectionHostMutation,
    AssignAgentMemberMutation,
    CreateAgentAppConnectionMutation,
    CreateAgentConnectionMutation,
    CreateAgentMutation,
    CreateAgentWorkflowMutation,
    CreateCustomAgentConnectionMutation,
    DeleteAgentConnectionMutation,
    DeleteAgentMutation,
    DeleteAgentWorkflowMutation,
    FulfillAgentRequestMutation,
    GrantAgentWorkflowMutation,
    MintAgentTokenMutation,
    RemoveAgentMemberMutation,
    RemoveAgentWorkflowGrantAllowMutation,
    ResolveAgentRequestMutation,
    SetAgentRequestReviewersMutation,
    RevokeAgentSessionMutation,
    RevokeAgentTokenMutation,
    RevokeAgentWorkflowGrantMutation,
    SetAgentConnectionPolicyMutation,
    SetAgentWorkflowContextMutation,
    UpdateAgentAppConnectionMutation,
    UpdateAgentConnectionMutation,
    UpdateAgentMemberWorkflowsMutation,
    UpdateAgentMutation,
    UpdateAgentSettingsMutation,
    UpdateAgentWorkflowMutation,
    UpdateCustomAgentConnectionMutation,
)
from backend.graphene.mutations.service_accounts import (
    CreateServiceAccountMutation,
    CreateServiceAccountTokenMutation,
    CreateServerSideServiceAccountTokenMutation,
    DeleteServiceAccountMutation,
    DeleteServiceAccountTokenMutation,
    EnableServiceAccountClientSideKeyManagementMutation,
    EnableServiceAccountServerSideKeyManagementMutation,
    UpdateServiceAccountHandlersMutation,
    UpdateServiceAccountMutation,
)
from api.utils.syncing.vercel.main import VercelTeamProjectsType
from .graphene.queries.syncing import (
    resolve_vercel_projects,
)
from .graphene.mutations.syncing import (
    CreateAzureKeyVaultSync,
    CreateGCPSecretManagerSync,
    CreateRenderSync,
    CreateVercelSync,
    GenerateGCPWorkloadIdentityKey,
    ValidateGCPWorkloadIdentity,
)
from .graphene.mutations.access import (
    CreateCustomRoleMutation,
    CreateNetworkAccessPolicyMutation,
    DeleteCustomRoleMutation,
    DeleteNetworkAccessPolicyMutation,
    CreateIdentityMutation,
    UpdateIdentityMutation,
    DeleteIdentityMutation,
    UpdateAccountNetworkAccessPolicies,
    UpdateCustomRoleMutation,
    UpdateNetworkAccessPolicyMutation,
)
from .graphene.mutations.sso import (
    CreateOrganisationSSOProviderMutation,
    UpdateOrganisationSSOProviderMutation,
    DeleteOrganisationSSOProviderMutation,
    TestOrganisationSSOProviderMutation,
    UpdateOrganisationSecurityMutation,
)
from ee.billing.graphene.queries.stripe import (
    StripeCheckoutDetails,
    StripeSubscriptionDetails,
    StripePlanEstimate,
    OrganisationBillingIssueType,
    resolve_stripe_checkout_details,
    resolve_stripe_subscription_details,
    resolve_organisation_has_pending_invoices,
    resolve_organisation_billing_issue,
    resolve_stripe_customer_portal_url,
    resolve_estimate_stripe_subscription,
)
from ee.billing.graphene.types import BillingPeriodEnum, PlanTypeEnum
from ee.billing.graphene.mutations.stripe import (
    CancelSubscriptionMutation,
    CreateSubscriptionCheckoutSession,
    CreateSetupIntentMutation,
    DeletePaymentMethodMutation,
    ModifySubscriptionMutation,
    ResumeSubscriptionMutation,
    SetDefaultPaymentMethodMutation,
    MigratePricingMutation,
)
from .graphene.mutations.lockbox import CreateLockboxMutation
from .graphene.queries.syncing import (
    resolve_aws_secret_manager_secrets,
    resolve_gh_repos,
    resolve_gh_orgs,
    resolve_github_environments,
    resolve_gitlab_projects,
    resolve_gitlab_groups,
    resolve_gitlab_environments,
    resolve_gitlab_group_environment_scopes,
    resolve_server_public_key,
    resolve_providers,
    resolve_services,
    resolve_sse_enabled,
    resolve_saved_credentials,
    resolve_provider_credential,
    resolve_cloudflare_pages_projects,
    resolve_cloudflare_workers,
    resolve_syncs,
    resolve_env_syncs,
    resolve_test_vault_creds,
    resolve_test_nomad_creds,
    resolve_railway_projects,
    resolve_render_services,
    resolve_render_envgroups,
    resolve_supabase_projects,
    resolve_coolify_applications,
    resolve_azure_kv_secrets,
    resolve_gcp_secret_manager_secrets,
    resolve_validate_aws_assume_role_auth,
    resolve_validate_aws_assume_role_credentials,
)
from .graphene.queries.identity import (
    resolve_aws_sts_endpoints,
    resolve_identity_providers,
)
from .graphene.queries.access import (
    resolve_roles,
    resolve_organisation_global_access_users,
    resolve_network_access_policies,
    resolve_client_ip,
    resolve_identities,
)
from .graphene.queries.service_accounts import (
    resolve_service_accounts,
    resolve_service_account_handlers,
    resolve_app_service_accounts,
)
from .graphene.queries.quotas import resolve_organisation_plan
from .graphene.queries.license import resolve_license, resolve_organisation_license
from .graphene.queries.auth import resolve_verify_password
from .graphene.queries.teams import resolve_teams


_SCIM_AVAILABLE = False
try:
    from ee.authentication.scim.graphene.queries import (
        resolve_scim_tokens,
        resolve_scim_events,
    )
    from ee.authentication.scim.graphene.mutations import (
        CreateSCIMTokenMutation,
        DeleteSCIMTokenMutation,
        ToggleSCIMMutation,
        ToggleSCIMTokenMutation,
    )

    _SCIM_AVAILABLE = True
except ImportError:
    pass
from .graphene.mutations.teams import (
    AddTeamAppsMutation,
    AddTeamMembersMutation,
    CreateTeamMutation,
    DeleteTeamMutation,
    RemoveTeamAppMutation,
    RemoveTeamMemberMutation,
    TransferTeamOwnershipMutation,
    UpdateTeamAppEnvironmentsMutation,
    UpdateTeamMutation,
)
from .graphene.mutations.environment import (
    BulkCreateSecretMutation,
    BulkDeleteSecretMutation,
    BulkEditSecretMutation,
    CreateEnvironmentMutation,
    CreateEnvironmentTokenMutation,
    CreatePersonalSecretMutation,
    CreateSecretFolderMutation,
    CreateSecretTagMutation,
    CreateUserTokenMutation,
    DeleteEnvironmentMutation,
    DeleteEnvironmentNowMutation,
    DeletePersonalSecretMutation,
    DeleteSecretFolderMutation,
    DeleteUserTokenMutation,
    ReadSecretMutation,
    RenameEnvironmentMutation,
    UpdateSecretFolderMutation,
    RestoreEnvironmentMutation,
    UpdateEnvironmentOrderMutation,
    UpdateMemberEnvScopeMutation,
)
from .graphene.mutations.syncing import (
    CreateCloudflareWorkersSync,
    CreateAWSSecretsManagerSync,
    CreateCloudflarePagesSync,
    CreateGitHubActionsSync,
    CreateGitHubDependabotSync,
    CreateGitLabCISync,
    CreateNomadSync,
    CreateProviderCredentials,
    CreateRailwaySync,
    CreateSupabaseSync,
    CreateCoolifySync,
    CreateVaultSync,
    DeleteProviderCredentials,
    DeleteSync,
    InitEnvSync,
    ToggleSyncActive,
    TriggerSync,
    UpdateProviderCredentials,
    UpdateSyncAuthentication,
)
from api.utils.resource_deletion import pending_deletion
from api.utils.access.permissions import (
    role_has_global_access,
    user_can_access_app,
    user_can_access_environment,
    user_has_permission,
    user_is_org_member,
)
from .graphene.mutations.app import (
    AddAppMemberMutation,
    BulkAddAppMembersMutation,
    CreateAppMutation,
    DeleteAppMutation,
    DeleteAppNowMutation,
    MemberType,
    RemoveAppMemberMutation,
    RestoreAppMutation,
    UpdateAppInfoMutation,
)
from .graphene.mutations.account import (
    ConfirmEmailChangeMutation,
    DeleteAccountMutation,
    RequestEmailChangeMutation,
    UnlinkIdentityMutation,
    UpdateAccountProfileMutation,
)
from .graphene.mutations.mfa import (
    ActivateMfaMutation,
    DisableMfaMutation,
    EnrollMfaMutation,
    RegenerateRecoveryCodesMutation,
)
from .graphene.mutations.organisation import (
    BulkInviteOrganisationMembersMutation,
    ChangeAccountPasswordMutation,
    CreateOrganisationMemberMutation,
    CreateOrganisationMutation,
    DeleteInviteMutation,
    DeleteOrganisationMemberMutation,
    RecoverAccountKeyringMutation,
    TransferOrganisationOwnershipMutation,
    DeleteOrganisationMutation,
    RestoreOrganisationMutation,
    UpdateOrganisationMemberRole,
    UpdateUserWrappedSecretsMutation,
)
from .graphene.queries.account import (
    resolve_account_deletion_readiness,
    resolve_account_identities,
    resolve_mfa_status,
)
from .graphene.types import (
    AccountDeletionReadinessType,
    AccountIdentitiesType,
    MfaStatusType,
    ActivatedPhaseLicenseType,
    AppType,
    AuditEventType,
    AuditLogsResponseType,
    DeletedAppType,
    DeletedEnvironmentType,
    EnvironmentKeyType,
    EnvironmentSyncType,
    EnvironmentTokenType,
    EnvironmentType,
    NetworkAccessPolicyType,
    OrganisationMemberInviteType,
    OrganisationMemberType,
    OrganisationPlanType,
    OrganisationSSOProviderType,
    OrganisationType,
    PhaseLicenseType,
    ProviderCredentialsType,
    ProviderType,
    IdentityProviderType,
    RoleType,
    SecretEventType,
    SecretFolderType,
    SecretPathCountType,
    SecretTagType,
    SecretType,
    SecretLogsResponseType,
    ServiceAccountHandlerType,
    ServiceAccountType,
    ServiceType,
    TeamType,
    SCIMTokenType,
    SCIMEventsResponseType,
    UserTokenType,
    AWSValidationResultType,
    IdentityType,
)
import graphene
from graphene.types.generic import GenericScalar
from graphql import GraphQLError
from api.models import (
    Environment,
    EnvironmentKey,
    EnvironmentToken,
    Organisation,
    App,
    OrganisationMember,
    OrganisationMemberInvite,
    Role,
    Secret,
    SecretEvent,
    SecretFolder,
    SecretTag,
    ServiceAccount,
    TeamAppEnvironment,
    TeamMembership,
    UserToken,
)
from datetime import datetime, timedelta, timezone as dt_timezone
from django.utils import timezone
from itertools import chain
import time
import logging
import heapq
from django.db.models import Count, Exists, OuterRef, Q, prefetch_related_objects

logger = logging.getLogger(__name__)

class Query(graphene.ObjectType):
    client_ip = graphene.String()

    organisations = graphene.List(OrganisationType)

    roles = graphene.List(RoleType, org_id=graphene.ID())
    network_access_policies = graphene.List(
        NetworkAccessPolicyType, organisation_id=graphene.ID()
    )
    identities = graphene.List(IdentityType, organisation_id=graphene.ID())

    teams = graphene.List(
        TeamType,
        organisation_id=graphene.ID(),
        team_id=graphene.ID(required=False),
    )

    # SCIM (Enterprise)
    if _SCIM_AVAILABLE:
        scim_tokens = graphene.List(
            SCIMTokenType,
            organisation_id=graphene.ID(),
        )

        scim_events = graphene.Field(
            SCIMEventsResponseType,
            organisation_id=graphene.ID(),
            start=graphene.BigInt(required=False),
            end=graphene.BigInt(required=False),
            event_types=graphene.List(graphene.String, required=False),
            token_id=graphene.ID(required=False),
            status=graphene.String(required=False),
        )

    organisation_name_available = graphene.Boolean(name=graphene.String())

    account_deletion_readiness = graphene.Field(AccountDeletionReadinessType)

    account_identities = graphene.Field(AccountIdentitiesType)

    mfa_status = graphene.Field(MfaStatusType)

    verify_password = graphene.Boolean(auth_hash=graphene.String(required=True))

    license = graphene.Field(PhaseLicenseType)

    organisation_license = graphene.Field(
        ActivatedPhaseLicenseType, organisation_id=graphene.ID()
    )

    organisation_plan = graphene.Field(
        OrganisationPlanType, organisation_id=graphene.ID()
    )
    organisation_members = graphene.List(
        OrganisationMemberType,
        organisation_id=graphene.ID(),
        member_id=graphene.ID(required=False),
        role=graphene.List(graphene.String, required=False),
    )
    organisation_global_access_users = graphene.List(
        OrganisationMemberType, organisation_id=graphene.ID()
    )
    organisation_invites = graphene.List(
        OrganisationMemberInviteType, org_id=graphene.ID()
    )
    pending_invites_for_user = graphene.List(OrganisationMemberInviteType)
    validate_invite = graphene.Field(
        OrganisationMemberInviteType, invite_id=graphene.ID()
    )
    apps = graphene.List(
        AppType, organisation_id=graphene.ID(), app_id=graphene.ID(required=False)
    )
    deleted_apps = graphene.List(
        graphene.NonNull(DeletedAppType), organisation_id=graphene.ID(required=True)
    )

    secret_logs = graphene.Field(
        SecretLogsResponseType,
        app_id=graphene.ID(),
        start=graphene.BigInt(),
        end=graphene.BigInt(),
        event_types=graphene.List(graphene.String),
        member_id=graphene.ID(),
        member_type=MemberType(),
        environment_id=graphene.ID(),
    )

    audit_logs = graphene.Field(
        AuditLogsResponseType,
        organisation_id=graphene.ID(required=True),
        start=graphene.BigInt(),
        end=graphene.BigInt(),
        resource_type=graphene.String(),
        resource_types=graphene.List(graphene.String),
        resource_id=graphene.ID(),
        event_types=graphene.List(graphene.String),
        actor_id=graphene.ID(),
        offset=graphene.Int(),
        limit=graphene.Int(),
    )

    app_environments = graphene.List(
        EnvironmentType,
        app_id=graphene.ID(),
        environment_id=graphene.ID(required=False),
        member_id=graphene.ID(required=False),
        member_type=MemberType(),
    )
    deleted_environments = graphene.List(
        graphene.NonNull(DeletedEnvironmentType), app_id=graphene.ID(required=True)
    )
    app_users = graphene.List(OrganisationMemberType, app_id=graphene.ID())

    app_service_accounts = graphene.List(ServiceAccountType, app_id=graphene.ID())

    secrets = graphene.List(
        SecretType,
        env_id=graphene.ID(),
        path=graphene.String(required=False),
        id=graphene.ID(required=False),
    )

    folders = graphene.List(
        SecretFolderType, env_id=graphene.ID(), path=graphene.String(required=False)
    )
    secret_counts_by_path = graphene.List(
        graphene.NonNull(SecretPathCountType),
        env_id=graphene.ID(required=True),
        description=(
            "The number of secrets stored directly at each path in an environment, "
            "counting only static secrets that haven't been deleted: the secrets a "
            "sync from that path sends."
        ),
    )
    secret_history = graphene.List(SecretEventType, secret_id=graphene.ID())
    secret_tags = graphene.List(SecretTagType, org_id=graphene.ID())
    environment_keys = graphene.List(
        EnvironmentKeyType,
        app_id=graphene.ID(required=False),
        environment_id=graphene.ID(required=False),
        member_id=graphene.ID(required=False),
        member_type=MemberType(),
    )
    environment_tokens = graphene.List(
        EnvironmentTokenType, environment_id=graphene.ID()
    )
    user_tokens = graphene.List(UserTokenType, organisation_id=graphene.ID())

    service_accounts = graphene.List(
        ServiceAccountType,
        org_id=graphene.ID(),
        service_account_id=graphene.ID(required=False),
    )

    service_account_handlers = graphene.List(
        OrganisationMemberType, org_id=graphene.ID()
    )

    server_public_key = graphene.String()

    sse_enabled = graphene.Boolean(app_id=graphene.ID())

    providers = graphene.List(ProviderType)

    services = graphene.List(ServiceType)
    aws_sts_endpoints = graphene.List(graphene.JSONString)
    identity_providers = graphene.List(IdentityProviderType)

    saved_credentials = graphene.List(ProviderCredentialsType, org_id=graphene.ID())
    provider_credential = graphene.Field(
        ProviderCredentialsType, credential_id=graphene.ID(required=True)
    )

    syncs = graphene.List(
        EnvironmentSyncType,
        org_id=graphene.ID(required=False),
        app_id=graphene.ID(required=False),
        env_id=graphene.ID(required=False),
    )

    env_syncs = graphene.List(EnvironmentSyncType, env_id=graphene.ID())

    cloudflare_pages_projects = graphene.List(
        CloudFlarePagesType,
        credential_id=graphene.ID(),
    )

    cloudflare_workers = graphene.List(
        CloudflareWorkerType,
        credential_id=graphene.ID(),
    )

    aws_secrets = graphene.List(
        AWSSecretType,
        credential_id=graphene.ID(),
    )

    github_repos = graphene.List(
        GitHubRepoType,
        credential_id=graphene.ID(),
    )
    github_orgs = graphene.List(
        GitHubOrgType,
        credential_id=graphene.ID(),
    )
    github_environments = graphene.List(
        graphene.String,
        credential_id=graphene.ID(),
        owner=graphene.String(),
        repo_name=graphene.String(),
    )

    gitlab_projects = graphene.List(GitLabProjectType, credential_id=graphene.ID())
    gitlab_groups = graphene.List(GitLabGroupType, credential_id=graphene.ID())
    gitlab_environments = graphene.List(
        graphene.String, credential_id=graphene.ID(), project_id=graphene.ID()
    )
    gitlab_group_environment_scopes = graphene.List(
        graphene.String, credential_id=graphene.ID(), group_path=graphene.String()
    )

    railway_projects = graphene.List(RailwayProjectType, credential_id=graphene.ID())

    supabase_projects = graphene.List(SupabaseProjectType, credential_id=graphene.ID())

    coolify_applications = graphene.List(
        CoolifyApplicationType, credential_id=graphene.ID()
    )

    vercel_projects = graphene.List(VercelTeamProjectsType, credential_id=graphene.ID())

    render_services = graphene.List(RenderServiceType, credential_id=graphene.ID())
    render_envgroups = graphene.List(RenderEnvGroupType, credential_id=graphene.ID())

    azure_kv_secrets = graphene.List(
        AzureKeyVaultSecretType,
        credential_id=graphene.ID(),
        vault_uri=graphene.String(),
    )

    gcp_secret_manager_secrets = graphene.List(
        GCPSecretType,
        credential_id=graphene.ID(),
        project_id=graphene.String(),
        location=graphene.String(),
    )

    test_vercel_creds = graphene.Field(graphene.Boolean, credential_id=graphene.ID())

    test_vault_creds = graphene.Field(graphene.Boolean, credential_id=graphene.ID())

    test_nomad_creds = graphene.Field(graphene.Boolean, credential_id=graphene.ID())

    validate_aws_assume_role_auth = graphene.Field(AWSValidationResultType)

    validate_aws_assume_role_credentials = graphene.Field(
        AWSValidationResultType,
        role_arn=graphene.String(required=True),
        region=graphene.String(),
        external_id=graphene.String(),
    )

    stripe_checkout_details = graphene.Field(
        StripeCheckoutDetails,
        stripe_session_id=graphene.String(required=True),
        organisation_id=graphene.ID(required=True),
    )

    stripe_subscription_details = graphene.Field(
        StripeSubscriptionDetails, organisation_id=graphene.ID()
    )

    organisation_has_pending_invoices = graphene.Boolean(
        organisation_id=graphene.ID(required=True)
    )

    organisation_billing_issue = graphene.Field(
        OrganisationBillingIssueType, organisation_id=graphene.ID(required=True)
    )

    stripe_customer_portal_url = graphene.String(
        organisation_id=graphene.ID(required=True)
    )

    estimate_stripe_subscription = graphene.Field(
        StripePlanEstimate,
        organisation_id=graphene.ID(required=True),
        plan_type=PlanTypeEnum(required=True),
        billing_period=BillingPeriodEnum(required=True),
        preview_v2=graphene.Boolean(default_value=False),
    )

    # Dynamic secrets
    dynamic_secret_providers = graphene.List(DynamicSecretProviderType)
    dynamic_secrets = graphene.List(
        DynamicSecretType,
        secret_id=graphene.ID(required=False),
        app_id=graphene.ID(required=False),
        env_id=graphene.ID(required=False),
        path=graphene.String(required=False),
        org_id=graphene.ID(),
    )
    dynamic_secret_clone_spec = graphene.Field(
        DynamicSecretCloneSpecType,
        source_dynamic_secret_id=graphene.ID(required=True),
    )

    # Rotating secrets (Enterprise)
    if _ROTATION_AVAILABLE:
        rotation_providers = graphene.List(RotationProviderType)
        rotating_secrets = graphene.List(
            RotatingSecretType,
            secret_id=graphene.ID(required=False),
            app_id=graphene.ID(required=False),
            env_id=graphene.ID(required=False),
            path=graphene.String(required=False),
            org_id=graphene.ID(required=False),
        )
        rotation_provider_import_template = GenericScalar(
            provider_id=graphene.String(required=True),
            authentication_id=graphene.ID(required=True),
            template_ref=graphene.String(required=True),
        )
        openai_projects = graphene.List(
            OpenAIProjectType,
            authentication_id=graphene.ID(required=True),
        )
        rotation_clone_spec = graphene.Field(
            RotationCloneSpecType,
            source_rotating_secret_id=graphene.ID(required=True),
        )

    # Log Streams (Enterprise)
    if _LOG_STREAMS_AVAILABLE:
        log_streams = graphene.List(
            LogStreamType, organisation_id=graphene.ID(required=True)
        )
        log_stream_deliveries = graphene.Field(
            LogStreamDeliveryHistoryType,
            stream_id=graphene.ID(required=True),
            limit=graphene.Int(required=False),
            offset=graphene.Int(required=False),
            status=graphene.String(required=False),
        )
        log_stream_providers = graphene.List(LogStreamProviderType)
        log_stream_sources = graphene.List(LogStreamSourceType)

    # AI Agents
    agents = graphene.List(
        AgentType,
        organisation_id=graphene.ID(required=True),
        agent_id=graphene.ID(required=False),
    )
    agent_workflows = graphene.List(
        AgentWorkflowType,
        organisation_id=graphene.ID(required=True),
        agent_id=graphene.ID(required=False),
        workflow_id=graphene.ID(required=False),
    )
    agent_memberships = graphene.List(
        AgentMembershipType,
        organisation_id=graphene.ID(required=True),
        agent_id=graphene.ID(required=True),
        membership_id=graphene.ID(required=False),
        member_id=graphene.ID(required=False),
    )
    agent_connections = graphene.List(
        AgentConnectionType,
        organisation_id=graphene.ID(required=True),
        connection_id=graphene.ID(required=False),
    )
    agent_requests = graphene.List(
        AgentRequestType,
        organisation_id=graphene.ID(required=True),
        request_id=graphene.ID(required=False),
        agent_id=graphene.ID(required=False),
        workflow_id=graphene.ID(required=False),
        status=graphene.String(required=False),
        limit=graphene.Int(required=False),
        # "all" (the default), "mine" or "review_requested".
        scope=graphene.String(required=False),
    )
    agent_request_reviewer_candidates = graphene.List(
        graphene.NonNull(OrganisationMemberType),
        organisation_id=graphene.ID(required=True),
        request_id=graphene.ID(required=True),
        required=True,
    )
    agent_request_queue = graphene.Field(
        AgentRequestQueueType,
        organisation_id=graphene.ID(required=True),
        limit=graphene.Int(required=False),
        required=True,
    )
    agent_sessions = graphene.List(
        AgentSessionType,
        organisation_id=graphene.ID(required=True),
        agent_id=graphene.ID(required=False),
        workflow_id=graphene.ID(required=False),
        active_only=graphene.Boolean(default_value=False),
    )
    agent_events = graphene.Field(
        AgentEventPageType,
        organisation_id=graphene.ID(required=True),
        cursor=graphene.String(required=False),
        before=graphene.String(required=False),
        order=graphene.String(required=False),
        limit=graphene.Int(default_value=100),
        agent_id=graphene.ID(required=False),
        workflow_id=graphene.ID(required=False),
        session_uid=graphene.String(required=False),
        proxy_decision=graphene.String(required=False),
        event_type=graphene.String(required=False),
        provider=graphene.String(required=False),
        start=graphene.DateTime(required=False),
        end=graphene.DateTime(required=False),
    )
    agent_service_templates = graphene.List(
        AgentServiceTemplateType,
        organisation_id=graphene.ID(required=True),
        service_type=graphene.String(required=False),
    )
    agent_connection_presets = graphene.List(
        graphene.NonNull(AgentConnectionPresetType),
        organisation_id=graphene.ID(required=True),
        preset_id=graphene.ID(required=False),
        required=True,
    )
    agent_settings = graphene.Field(
        AgentSettingsType,
        organisation_id=graphene.ID(required=True),
        required=True,
    )
    # Agent Workflows with access to an app's secrets, for its access screen.
    app_agent_access = graphene.List(
        graphene.NonNull(AppAgentAccessType),
        app_id=graphene.ID(required=True),
        required=True,
    )

    # --------------------------------------------------------------------

    resolve_server_public_key = resolve_server_public_key

    resolve_client_ip = resolve_client_ip

    resolve_sse_enabled = resolve_sse_enabled

    resolve_providers = resolve_providers

    resolve_services = resolve_services

    resolve_saved_credentials = resolve_saved_credentials
    resolve_provider_credential = resolve_provider_credential

    resolve_syncs = resolve_syncs

    resolve_env_syncs = resolve_env_syncs

    resolve_cloudflare_pages_projects = resolve_cloudflare_pages_projects

    resolve_cloudflare_workers = resolve_cloudflare_workers

    resolve_aws_secrets = resolve_aws_secret_manager_secrets

    resolve_github_repos = resolve_gh_repos
    resolve_github_orgs = resolve_gh_orgs
    resolve_github_environments = resolve_github_environments

    resolve_gitlab_projects = resolve_gitlab_projects
    resolve_gitlab_groups = resolve_gitlab_groups
    resolve_gitlab_environments = resolve_gitlab_environments
    resolve_gitlab_group_environment_scopes = resolve_gitlab_group_environment_scopes

    resolve_railway_projects = resolve_railway_projects

    resolve_supabase_projects = resolve_supabase_projects

    resolve_coolify_applications = resolve_coolify_applications

    resolve_vercel_projects = resolve_vercel_projects

    resolve_render_services = resolve_render_services
    resolve_render_envgroups = resolve_render_envgroups

    resolve_azure_kv_secrets = resolve_azure_kv_secrets

    resolve_gcp_secret_manager_secrets = resolve_gcp_secret_manager_secrets

    resolve_test_vault_creds = resolve_test_vault_creds

    resolve_test_nomad_creds = resolve_test_nomad_creds

    resolve_validate_aws_assume_role_auth = resolve_validate_aws_assume_role_auth

    resolve_validate_aws_assume_role_credentials = (
        resolve_validate_aws_assume_role_credentials
    )

    resolve_dynamic_secret_providers = resolve_dynamic_secret_providers
    resolve_dynamic_secrets = resolve_dynamic_secrets
    resolve_dynamic_secret_clone_spec = resolve_dynamic_secret_clone_spec

    if _ROTATION_AVAILABLE:
        resolve_rotation_providers = resolve_rotation_providers
        resolve_rotating_secrets = resolve_rotating_secrets
        resolve_rotation_provider_import_template = resolve_rotation_provider_import_template
        resolve_openai_projects = resolve_openai_projects
        resolve_rotation_clone_spec = resolve_rotation_clone_spec

    if _LOG_STREAMS_AVAILABLE:
        resolve_log_streams = resolve_log_streams
        resolve_log_stream_deliveries = resolve_log_stream_deliveries
        resolve_log_stream_providers = resolve_log_stream_providers
        resolve_log_stream_sources = resolve_log_stream_sources

    resolve_agents = resolve_agents
    resolve_agent_workflows = resolve_agent_workflows
    resolve_agent_memberships = resolve_agent_memberships
    resolve_agent_connections = resolve_agent_connections
    resolve_agent_requests = resolve_agent_requests
    resolve_agent_request_queue = resolve_agent_request_queue
    resolve_agent_request_reviewer_candidates = (
        resolve_agent_request_reviewer_candidates
    )
    resolve_agent_sessions = resolve_agent_sessions
    resolve_agent_events = resolve_agent_events
    resolve_agent_service_templates = resolve_agent_service_templates
    resolve_agent_connection_presets = resolve_agent_connection_presets
    resolve_agent_settings = resolve_agent_settings
    resolve_app_agent_access = resolve_app_agent_access

    def resolve_organisations(root, info):
        memberships = OrganisationMember.objects.filter(
            user=info.context.user, deleted_at=None
        ).select_related("organisation")

        return [membership.organisation for membership in memberships]

    resolve_roles = resolve_roles
    resolve_network_access_policies = resolve_network_access_policies

    resolve_account_deletion_readiness = resolve_account_deletion_readiness
    resolve_account_identities = resolve_account_identities
    resolve_mfa_status = resolve_mfa_status

    # Identities
    resolve_identities = resolve_identities
    resolve_aws_sts_endpoints = resolve_aws_sts_endpoints
    resolve_identity_providers = resolve_identity_providers

    # Teams
    resolve_teams = resolve_teams

    # SCIM (Enterprise)
    if _SCIM_AVAILABLE:
        resolve_scim_tokens = resolve_scim_tokens
        resolve_scim_events = resolve_scim_events

    resolve_organisation_plan = resolve_organisation_plan

    def resolve_organisation_name_available(root, info, name):
        return not Organisation.objects.filter(name__iexact=name).exists()

    resolve_license = resolve_license
    resolve_organisation_license = resolve_organisation_license

    resolve_verify_password = resolve_verify_password

    def resolve_organisation_members(
        root, info, organisation_id, role=None, member_id=None
    ):
        if not user_is_org_member(info.context.user.userId, organisation_id):
            raise GraphQLError("You don't have access to this organisation")

        filter = {"organisation_id": organisation_id, "deleted_at": None}

        if member_id is not None:
            filter["id"] = member_id

        if role is not None:
            roles = [user_role.lower() for user_role in role]
            filter["roles__in"] = roles

        return OrganisationMember.objects.filter(**filter)

    resolve_organisation_global_access_users = resolve_organisation_global_access_users

    def resolve_organisation_invites(root, info, org_id):
        if not user_is_org_member(info.context.user.userId, org_id):
            raise GraphQLError("You don't have access to this organisation")

        invites = OrganisationMemberInvite.objects.filter(
            organisation_id=org_id, valid=True
        )

        return invites

    def resolve_pending_invites_for_user(root, info):
        user = info.context.user
        if not user or not getattr(user, "email", None):
            return []

        # Exclude invites for orgs the user is already a member of, so the
        # lobby doesn't surface stale invites once the user has joined.
        joined_org_ids = OrganisationMember.objects.filter(
            user_id=user.userId, deleted_at=None
        ).values_list("organisation_id", flat=True)

        return OrganisationMemberInvite.objects.filter(
            invitee_email__iexact=user.email,
            valid=True,
            expires_at__gt=timezone.now(),
        ).exclude(organisation_id__in=joined_org_ids)

    def resolve_validate_invite(root, info, invite_id):
        try:
            invite = OrganisationMemberInvite.objects.get(id=invite_id, valid=True)
        except:
            raise GraphQLError("This invite is invalid")

        if invite.expires_at < timezone.now():
            raise GraphQLError("This invite has expired")

        # Case-insensitive, matching the lobby query (iexact) and accept gate (.lower())
        if invite.invitee_email.lower() == info.context.user.email.lower():
            return invite
        else:
            raise GraphQLError("This invite is for another user")

    def resolve_apps(root, info, organisation_id, app_id=None):
        org_member = OrganisationMember.objects.get(
            organisation_id=organisation_id,
            user_id=info.context.user.userId,
            deleted_at=None,
        )

        if not user_has_permission(
            info.context.user, "read", "Apps", org_member.organisation
        ):
            return []

        # Individual app IDs
        individual_ids = set(org_member.apps.values_list("id", flat=True))

        # Team app IDs. An environment pending deletion still counts: the
        # team's members open the app to restore it.
        team_ids = set(
            TeamAppEnvironment.objects.filter(
                team__memberships__org_member=org_member,
                team__deleted_at__isnull=True,
            ).values_list("app_id", flat=True)
        )

        all_app_ids = individual_ids | team_ids

        filter = {
            "organisation_id": organisation_id,
            "id__in": all_app_ids,
            "is_deleted": False,
        }

        if app_id:
            filter["id"] = app_id
        return App.objects.filter(**filter)

    def resolve_deleted_apps(root, info, organisation_id):
        """Apps pending deletion that the caller could access before."""
        org_member = OrganisationMember.objects.get(
            organisation_id=organisation_id,
            user_id=info.context.user.userId,
            deleted_at=None,
        )

        if not user_has_permission(
            info.context.user, "read", "Apps", org_member.organisation
        ):
            return []

        team_app_ids = TeamAppEnvironment.objects.filter(
            team__memberships__org_member=org_member,
            team__deleted_at__isnull=True,
        ).values_list("app_id", flat=True)

        return (
            pending_deletion(App.all_objects.filter(organisation_id=organisation_id))
            .filter(Q(members=org_member) | Q(id__in=team_app_ids))
            # For viewerCanDelete, which checks the caller's role for each app.
            .select_related("organisation")
            .distinct()
            .order_by("deleted_at")
        )

    def resolve_deleted_environments(root, info, app_id):
        """Environments pending deletion, in an app that isn't, that the
        caller could access before."""
        app = App.objects.get(id=app_id)

        if not user_has_permission(
            info.context.user, "read", "Environments", app.organisation, True, app=app
        ):
            return []

        if not user_can_access_app(info.context.user.userId, app_id):
            raise GraphQLError("You don't have access to this app")

        accessible_env_ids = EnvironmentKey.objects.filter(
            environment__app=app,
            user__user_id=info.context.user.userId,
            user__deleted_at=None,
            deleted_at__isnull=True,
        ).values_list("environment_id", flat=True)

        return pending_deletion(
            Environment.all_objects.filter(app=app, id__in=accessible_env_ids)
        ).order_by("deleted_at")

    def resolve_app_environments(
        root, info, app_id, environment_id, member_id=None, member_type=MemberType.USER
    ):

        app = App.objects.get(id=app_id)

        if not user_has_permission(
            info.context.user, "read", "Environments", app.organisation, True, app=app
        ):
            return []

        if not user_can_access_app(info.context.user.userId, app_id):
            raise GraphQLError("You don't have access to this app")

        if member_id is not None:
            if member_type == MemberType.USER:
                org_member = OrganisationMember.objects.get(id=member_id)
            else:
                org_member = ServiceAccount.objects.get(id=member_id)
        else:
            org_member = OrganisationMember.objects.get(
                organisation=app.organisation,
                user_id=info.context.user.userId,
                deleted_at=None,
            )

        filter = {"app_id": app_id}

        if environment_id:
            filter["id"] = environment_id

        app_environments = Environment.objects.filter(**filter).order_by("index")

        if member_type == MemberType.USER:
            key_filter = {"user": org_member}
        else:
            key_filter = {"service_account": org_member}

        accessible_env_ids = set(
            EnvironmentKey.objects.filter(
                environment__app_id=app_id, deleted_at__isnull=True, **key_filter
            ).values_list("environment_id", flat=True)
        )

        return [
            app_env for app_env in app_environments if app_env.id in accessible_env_ids
        ]

    def resolve_app_users(root, info, app_id):
        app = App.objects.get(id=app_id)

        if not user_has_permission(
            info.context.user, "read", "Members", app.organisation, True, app=app
        ):
            raise GraphQLError("You don't have permission to read members of this App")

        if not user_can_access_app(info.context.user.userId, app_id):
            raise GraphQLError("You don't have access to this app")

        return app.members.filter(deleted_at=None)

    resolve_app_service_accounts = resolve_app_service_accounts

    def resolve_secrets(root, info, env_id, path=None, id=None):

        env = Environment.objects.get(id=env_id)
        app = env.app
        org = app.organisation
        if not user_has_permission(
            info.context.user, "read", "Secrets", org, True, app=app
        ) or not user_has_permission(
            info.context.user, "read", "Environments", org, True, app=app
        ):
            raise GraphQLError("You don't have access to read secrets")

        if not user_can_access_environment(info.context.user.userId, env_id):
            raise GraphQLError("You don't have access to this environment")

        filter = {"environment_id": env_id, "deleted_at": None}

        if id:
            filter["id"] = id
        if path:
            filter["path"] = path

        secrets = list(Secret.objects.filter(**filter).order_by("-created_at"))

        return secrets

    def resolve_folders(root, info, env_id, path=None):
        if not user_can_access_environment(info.context.user.userId, env_id):
            raise GraphQLError("You don't have access to this environment")

        filter = {"environment_id": env_id}

        if path:
            filter["path"] = path

        return SecretFolder.objects.filter(**filter).order_by("created_at")

    def resolve_secret_counts_by_path(root, info, env_id):
        if not user_can_access_environment(info.context.user.userId, env_id):
            raise GraphQLError("You don't have access to this environment")

        # One grouped query, matching the secrets get_environment_secrets syncs
        counts = (
            Secret.objects.filter(environment_id=env_id, deleted_at=None)
            .values("path")
            .annotate(secret_count=Count("id"))
            .order_by("path")
        )
        return [
            SecretPathCountType(path=row["path"], secret_count=row["secret_count"])
            for row in counts
        ]

    def resolve_secret_history(root, info, secret_id):
        user = info.context.user

        secret = Secret.objects.get(id=secret_id)

        if not user_can_access_environment(user.userId, secret.environment.id):
            raise GraphQLError("You don't have access to this secret")

        # compute permission once and store it on the request context
        can_view_members = user_has_permission(
            user,
            "read",
            "Members",
            secret.environment.app.organisation,
            True,
            app=secret.environment.app,
        ) or user_has_permission(
            user, "read", "Members", secret.environment.app.organisation, False
        )

        setattr(info.context, "can_view_members", can_view_members)

        # select_related("secret") avoids a per-event query in
        # resolve_actor_deleted's rotating-secret check.
        qs = (
            SecretEvent.objects.filter(secret_id=secret_id)
            .select_related("secret")
            .order_by("-timestamp")
        )

        return qs

    def resolve_secret_tags(root, info, org_id):
        if not user_is_org_member(info.context.user.userId, org_id):
            raise GraphQLError("You don't have access to this organisation")

        return SecretTag.objects.filter(organisation_id=org_id)

    def resolve_environment_keys(
        root,
        info,
        app_id=None,
        environment_id=None,
        member_id=None,
        member_type=MemberType.USER,
    ):
        if app_id is None and environment_id is None:
            return None
        elif app_id is not None:
            app = App.objects.get(id=app_id)
        else:
            app = Environment.objects.get(id=environment_id).app

        if not user_can_access_app(info.context.user.userId, app.id):
            raise GraphQLError("You don't have access to this app")

        filter = {
            "environment__app": app,
            "environment__deleted_at": None,
            "deleted_at": None,
        }

        if environment_id:
            filter["environment_id"] = environment_id

        if member_id is not None and member_type == MemberType.SERVICE:
            filter["service_account"] = ServiceAccount.objects.get(
                id=member_id, deleted_at=None
            )
        else:
            if member_id is not None:
                org_member = OrganisationMember.objects.get(
                    id=member_id, deleted_at=None
                )
            else:
                org_member = OrganisationMember.objects.get(
                    user=info.context.user,
                    organisation=app.organisation,
                    deleted_at=None,
                )
            filter["user"] = org_member

        return EnvironmentKey.objects.filter(**filter)

    def resolve_environment_tokens(root, info, environment_id):
        if not user_can_access_environment(info.context.user.userId, environment_id):
            raise GraphQLError("You don't have access to this secret")

        env = Environment.objects.get(id=environment_id)
        org_member = OrganisationMember.objects.get(
            user=info.context.user, organisation=env.app.organisation, deleted_at=None
        )
        return EnvironmentToken.objects.filter(environment=env, user=org_member)

    def resolve_user_tokens(root, info, organisation_id):
        if not user_is_org_member(info.context.user.userId, organisation_id):
            raise GraphQLError("You don't have access to this organisation")

        org_member = OrganisationMember.objects.get(
            user=info.context.user, organisation_id=organisation_id, deleted_at=None
        )
        return UserToken.objects.filter(user=org_member, deleted_at=None)

    resolve_service_accounts = resolve_service_accounts
    resolve_service_account_handlers = resolve_service_account_handlers


    def resolve_audit_logs(
        root,
        info,
        organisation_id,
        start=0,
        end=0,
        resource_type=None,
        resource_types=None,
        resource_id=None,
        event_types=None,
        actor_id=None,
        offset=0,
        limit=50,
    ):
        user = info.context.user

        org = Organisation.objects.get(id=organisation_id)
        org_member = OrganisationMember.objects.get(
            user=user, organisation=org, deleted_at=None
        )

        if not user_has_permission(user, "read", "Logs", org, False):
            raise GraphQLError("You don't have permission to view audit logs.")

        # Clamp limit
        limit = min(max(1, limit), 200)
        offset = max(0, offset)

        # Time range
        if end == 0:
            end_dt = timezone.now()
        else:
            end_dt = datetime.fromtimestamp(end / 1000, tz=dt_timezone.utc)
        if start == 0:
            start_dt = end_dt - timedelta(days=30)
        else:
            start_dt = datetime.fromtimestamp(start / 1000, tz=dt_timezone.utc)

        # Build filter
        filters = {
            "organisation": org,
            "timestamp__gte": start_dt,
            "timestamp__lte": end_dt,
        }
        if resource_type:
            filters["resource_type"] = resource_type
        if resource_types:
            # Multi-type filter for tabs like "Tokens" that span several
            # resource_type values (pat, svc_token, sa_token). Combines
            # with `resource_type` via AND if both are sent.
            filters["resource_type__in"] = resource_types
        if resource_id:
            filters["resource_id"] = str(resource_id)
        if event_types:
            filters["event_type__in"] = event_types
        if actor_id:
            filters["actor_id"] = str(actor_id)

        qs = AuditEvent.objects.filter(**filters).order_by("-timestamp")

        # Scope to resources the user can actually access
        if not role_has_global_access(org_member.role):
            accessible_app_ids = set(
                org_member.apps.values_list("id", flat=True)
            )
            accessible_app_id_strs = {str(a) for a in accessible_app_ids}
            # Pending deletion is treated as deleted, as for apps above.
            accessible_env_ids = set(
                EnvironmentKey.objects.filter(
                    user=org_member,
                    deleted_at=None,
                    environment__deleted_at=None,
                    environment__app__deleted_at=None,
                ).values_list("environment_id", flat=True)
            )
            # Visible SAs = SAs the caller can reach (via app membership
            # or a shared team). Used to scope sa_token events so a
            # non-global Logs:read holder can't enumerate token names,
            # operators, and IPs for SAs they have no access to.
            user_team_ids = list(
                TeamMembership.objects.filter(
                    org_member=org_member, team__deleted_at__isnull=True
                ).values_list("team_id", flat=True)
            )
            visible_sa_id_strs = {
                str(sid) for sid in ServiceAccount.objects.filter(
                    organisation=org, deleted_at=None
                ).filter(
                    Q(apps__id__in=accessible_app_ids)
                    | Q(team_id__in=user_team_ids)
                    | Q(team_memberships__team_id__in=user_team_ids)
                ).values_list("id", flat=True).distinct()
            }
            org_scoped_types = [
                "role", "member", "invite", "policy", "pat",
            ]
            qs = qs.filter(
                Q(resource_type__in=org_scoped_types)
                | Q(resource_type="app", resource_id__in=accessible_app_ids)
                | Q(resource_type="env", resource_id__in=accessible_env_ids)
                | Q(resource_type="sa", resource_id__in=visible_sa_id_strs)
                | Q(
                    resource_type="svc_token",
                    resource_metadata__app_id__in=accessible_app_id_strs,
                )
                | Q(
                    resource_type="sa_token",
                    resource_metadata__service_account_id__in=visible_sa_id_strs,
                )
                | Q(
                    resource_type="rs",
                    resource_metadata__app_id__in=accessible_app_id_strs,
                )
            )

        count = get_approximate_count(qs)
        # Annotate only the rendered page: one Exists subquery feeds
        # AuditEventType.resolve_actor_deleted instead of a member lookup
        # per row.
        logs = qs.annotate(
            actor_member_exists=Exists(
                OrganisationMember.objects.filter(id=OuterRef("actor_id"))
            )
        )[offset : offset + limit]

        return AuditLogsResponseType(logs=logs, count=count)

    def resolve_secret_logs(
        root,
        info,
        app_id,
        start=0,
        end=0,
        event_types=None,
        member_id=None,
        member_type=None,
        environment_id=None,
    ):
        PAGE_SIZE = 25
        start_time = time.time()
        user = info.context.user

        # Access checks
        if not user_can_access_app(user.userId, app_id):
            raise GraphQLError("You don't have access to this app")

        app = App.objects.get(id=app_id)

        # Time range defaults
        if end == 0:
            end = timezone.now().timestamp() * 1000
        if start == 0:
            start = (timezone.now() - timedelta(days=30)).timestamp() * 1000

        org_member = OrganisationMember.objects.get(
            user=user, organisation=app.organisation, deleted_at=None
        )

        env_keys_filter = {
            "environment__app": app,
            "environment__deleted_at": None,
            "user": org_member,
            "deleted_at": None,
        }
        if environment_id is not None:
            env_keys_filter["environment_id"] = environment_id

        env_ids = list(
            EnvironmentKey.objects.filter(**env_keys_filter)
            .values_list("environment_id", flat=True)
            .distinct()
        )

        # Nothing to fetch, early return
        if not env_ids:
            return SecretLogsResponseType(logs=[], count=0)

        start_dt = datetime.fromtimestamp(start / 1000, tz=dt_timezone.utc)
        end_dt = datetime.fromtimestamp(end / 1000, tz=dt_timezone.utc)

        # Permissions
        can_see_members = user_has_permission(
            user, "read", "Members", app.organisation, True, app=app
        ) or user_has_permission(user, "read", "Members", app.organisation, False)
        setattr(info.context, "can_view_members", can_see_members)

        if not user_has_permission(
            user, "read", "Logs", app.organisation, True, app=app
        ):
            return SecretLogsResponseType(logs=[], count=0)

        # Base filter
        base_filter = {
            "timestamp__gte": start_dt,
            "timestamp__lte": end_dt,
        }
        if event_types:
            base_filter["event_type__in"] = event_types
        if member_id:
            if member_type == MemberType.USER or member_type is None:
                base_filter["user_id"] = member_id
            elif member_type == MemberType.SERVICE:
                base_filter["service_account_id"] = member_id
            elif member_type == MemberType.AGENT:
                base_filter["agent_id"] = member_id

        if len(env_ids) == 1:
            # Single environment → simple fast path
            logs_qs = (
                SecretEvent.objects.filter(environment_id=env_ids[0], **base_filter)
                .select_related("secret", "agent", "agent_workflow", "agent_token")
                .order_by("-timestamp", "-id")
                .prefetch_related("tags")[:PAGE_SIZE]
            )

        else:
            # Multiple environments — always do per-env small scans + merge
            per_env_qs = [
                SecretEvent.objects.filter(environment_id=env_id, **base_filter)
                .select_related("secret", "agent", "agent_workflow", "agent_token")
                .order_by("-timestamp", "-id")[:PAGE_SIZE]
                for env_id in env_ids
            ]
            combined = list(
                chain.from_iterable(per_env_qs)
            )  # Flatten all per-env querysets into one list of events (evaluate them)
            logs_qs = heapq.nlargest(
                PAGE_SIZE, combined, key=lambda e: e.timestamp
            )  # Efficiently select the newest 25 events overall
            prefetch_related_objects(logs_qs, "tags")

        # Approximate count (on combined filter)
        count_qs = SecretEvent.objects.filter(environment_id__in=env_ids, **base_filter)
        count = get_approximate_count(count_qs)

        # --- Timing log ---
        elapsed = (time.time() - start_time) * 1000
        logger.info(
            "resolve_secret_logs executed in %.2f ms (envs=%d, count≈%d)",
            elapsed,
            len(env_ids),
            count,
        )

        return SecretLogsResponseType(logs=logs_qs, count=count)


    resolve_stripe_checkout_details = resolve_stripe_checkout_details
    resolve_stripe_subscription_details = resolve_stripe_subscription_details
    resolve_organisation_has_pending_invoices = resolve_organisation_has_pending_invoices
    resolve_organisation_billing_issue = resolve_organisation_billing_issue
    resolve_stripe_customer_portal_url = resolve_stripe_customer_portal_url
    resolve_estimate_stripe_subscription = resolve_estimate_stripe_subscription


class Mutation(graphene.ObjectType):
    create_organisation = CreateOrganisationMutation.Field()
    bulk_invite_organisation_members = BulkInviteOrganisationMembersMutation.Field()
    create_organisation_member = CreateOrganisationMemberMutation.Field()
    delete_organisation_member = DeleteOrganisationMemberMutation.Field()
    update_organisation_member_role = UpdateOrganisationMemberRole.Field()
    transfer_organisation_ownership = TransferOrganisationOwnershipMutation.Field()
    delete_organisation = DeleteOrganisationMutation.Field()
    restore_organisation = RestoreOrganisationMutation.Field()
    update_member_wrapped_secrets = UpdateUserWrappedSecretsMutation.Field()
    recover_account_keyring = RecoverAccountKeyringMutation.Field()
    change_account_password = ChangeAccountPasswordMutation.Field()
    delete_account = DeleteAccountMutation.Field()
    request_email_change = RequestEmailChangeMutation.Field()
    confirm_email_change = ConfirmEmailChangeMutation.Field()
    update_account_profile = UpdateAccountProfileMutation.Field()
    unlink_identity = UnlinkIdentityMutation.Field()
    enroll_mfa = EnrollMfaMutation.Field()
    activate_mfa = ActivateMfaMutation.Field()
    disable_mfa = DisableMfaMutation.Field()
    regenerate_recovery_codes = RegenerateRecoveryCodesMutation.Field()

    delete_invitation = DeleteInviteMutation.Field()

    create_app = CreateAppMutation.Field()
    delete_app = DeleteAppMutation.Field()
    delete_app_now = DeleteAppNowMutation.Field()
    restore_app = RestoreAppMutation.Field()
    update_app_info = UpdateAppInfoMutation.Field()
    add_app_member = AddAppMemberMutation.Field()
    bulk_add_app_members = BulkAddAppMembersMutation.Field()
    remove_app_member = RemoveAppMemberMutation.Field()
    update_member_environment_scope = UpdateMemberEnvScopeMutation.Field()

    create_environment = CreateEnvironmentMutation.Field()
    delete_environment = DeleteEnvironmentMutation.Field()
    delete_environment_now = DeleteEnvironmentNowMutation.Field()
    restore_environment = RestoreEnvironmentMutation.Field()
    rename_environment = RenameEnvironmentMutation.Field()
    update_environment_order = UpdateEnvironmentOrderMutation.Field()
    create_environment_token = CreateEnvironmentTokenMutation.Field()

    # Access
    create_custom_role = CreateCustomRoleMutation.Field()
    update_custom_role = UpdateCustomRoleMutation.Field()
    delete_custom_role = DeleteCustomRoleMutation.Field()

    # IP allowlist
    create_network_access_policy = CreateNetworkAccessPolicyMutation.Field()
    update_network_access_policy = UpdateNetworkAccessPolicyMutation.Field()
    delete_network_access_policy = DeleteNetworkAccessPolicyMutation.Field()
    update_account_network_access_policies = UpdateAccountNetworkAccessPolicies.Field()

    # Identities
    create_identity = CreateIdentityMutation.Field()
    update_identity = UpdateIdentityMutation.Field()
    delete_identity = DeleteIdentityMutation.Field()

    # SSO
    create_organisation_sso_provider = CreateOrganisationSSOProviderMutation.Field()
    update_organisation_sso_provider = UpdateOrganisationSSOProviderMutation.Field()
    delete_organisation_sso_provider = DeleteOrganisationSSOProviderMutation.Field()
    test_organisation_sso_provider = TestOrganisationSSOProviderMutation.Field()
    update_organisation_security = UpdateOrganisationSecurityMutation.Field()

    # Teams
    create_team = CreateTeamMutation.Field()
    update_team = UpdateTeamMutation.Field()
    transfer_team_ownership = TransferTeamOwnershipMutation.Field()
    delete_team = DeleteTeamMutation.Field()
    add_team_members = AddTeamMembersMutation.Field()
    remove_team_member = RemoveTeamMemberMutation.Field()
    add_team_apps = AddTeamAppsMutation.Field()
    remove_team_app = RemoveTeamAppMutation.Field()
    update_team_app_environments = UpdateTeamAppEnvironmentsMutation.Field()

    # SCIM (Enterprise)
    if _SCIM_AVAILABLE:
        create_scim_token = CreateSCIMTokenMutation.Field()
        delete_scim_token = DeleteSCIMTokenMutation.Field()
        toggle_scim = ToggleSCIMMutation.Field()
        toggle_scim_token = ToggleSCIMTokenMutation.Field()

    # Service Accounts
    create_service_account = CreateServiceAccountMutation.Field()
    enable_service_account_server_side_key_management = (
        EnableServiceAccountServerSideKeyManagementMutation.Field()
    )
    enable_service_account_client_side_key_management = (
        EnableServiceAccountClientSideKeyManagementMutation.Field()
    )
    update_service_account_handlers = UpdateServiceAccountHandlersMutation.Field()
    update_service_account = UpdateServiceAccountMutation.Field()
    delete_service_account = DeleteServiceAccountMutation.Field()
    create_service_account_token = CreateServiceAccountTokenMutation.Field()
    create_server_side_service_account_token = CreateServerSideServiceAccountTokenMutation.Field()
    delete_service_account_token = DeleteServiceAccountTokenMutation.Field()

    init_env_sync = InitEnvSync.Field()
    delete_env_sync = DeleteSync.Field()
    trigger_sync = TriggerSync.Field()
    toggle_sync_active = ToggleSyncActive.Field()
    update_sync_authentication = UpdateSyncAuthentication.Field()

    create_provider_credentials = CreateProviderCredentials.Field()
    update_provider_credentials = UpdateProviderCredentials.Field()
    delete_provider_credentials = DeleteProviderCredentials.Field()

    # Cloudflare Pages
    create_cloudflare_pages_sync = CreateCloudflarePagesSync.Field()

    # Cloudflare Workers
    create_cloudflare_workers_sync = CreateCloudflareWorkersSync.Field()

    # AWS
    create_aws_secret_sync = CreateAWSSecretsManagerSync.Field()

    # GitHub
    create_gh_actions_sync = CreateGitHubActionsSync.Field()
    create_gh_dependabot_sync = CreateGitHubDependabotSync.Field()

    # Vault
    create_vault_sync = CreateVaultSync.Field()

    # Nomad
    create_nomad_sync = CreateNomadSync.Field()

    # GitLab
    create_gitlab_ci_sync = CreateGitLabCISync.Field()

    # Railway
    create_railway_sync = CreateRailwaySync.Field()

    # Supabase
    create_supabase_sync = CreateSupabaseSync.Field()

    # Coolify
    create_coolify_sync = CreateCoolifySync.Field()

    # Vercel
    create_vercel_sync = CreateVercelSync.Field()

    # Render
    create_render_sync = CreateRenderSync.Field()

    # Azure Key Vault
    create_azure_key_vault_sync = CreateAzureKeyVaultSync.Field()

    # GCP Secret Manager
    generate_gcp_workload_identity_key = GenerateGCPWorkloadIdentityKey.Field()
    validate_gcp_workload_identity = ValidateGCPWorkloadIdentity.Field()
    create_gcp_secret_manager_sync = CreateGCPSecretManagerSync.Field()

    create_user_token = CreateUserTokenMutation.Field()
    delete_user_token = DeleteUserTokenMutation.Field()


    create_secret_folder = CreateSecretFolderMutation.Field()
    update_secret_folder = UpdateSecretFolderMutation.Field()
    delete_secret_folder = DeleteSecretFolderMutation.Field()

    create_secret_tag = CreateSecretTagMutation.Field()

    read_secret = ReadSecretMutation.Field()

    create_secrets = BulkCreateSecretMutation.Field()
    edit_secrets = BulkEditSecretMutation.Field()
    delete_secrets = BulkDeleteSecretMutation.Field()

    create_override = CreatePersonalSecretMutation.Field()
    remove_override = DeletePersonalSecretMutation.Field()

    # Lockbox
    create_lockbox = CreateLockboxMutation.Field()

    # Billing
    create_subscription_checkout_session = CreateSubscriptionCheckoutSession.Field()
    delete_payment_method = DeletePaymentMethodMutation.Field()
    cancel_subscription = CancelSubscriptionMutation.Field()
    resume_subscription = ResumeSubscriptionMutation.Field()
    modify_subscription = ModifySubscriptionMutation.Field()
    create_setup_intent = CreateSetupIntentMutation.Field()
    set_default_payment_method = SetDefaultPaymentMethodMutation.Field()
    migrate_pricing = MigratePricingMutation.Field()

    # Dynamic Secrets
    create_aws_dynamic_secret = CreateAWSDynamicSecretMutation.Field()
    update_aws_dynamic_secret = UpdateAWSDynamicSecretMutation.Field()
    delete_dynamic_secret = DeleteDynamicSecretMutation.Field()
    create_dynamic_secret_lease = LeaseDynamicSecret.Field()
    renew_dynamic_secret_lease = RenewLeaseMutation.Field()
    revoke_dynamic_secret_lease = RevokeLeaseMutation.Field()

    # Rotating Secrets (Enterprise)
    if _ROTATION_AVAILABLE:
        create_rotating_secret = CreateRotatingSecretMutation.Field()
        update_rotating_secret = UpdateRotatingSecretMutation.Field()
        delete_rotating_secret = DeleteRotatingSecretMutation.Field()
        rotate_rotating_secret = ManualRotateRotatingSecretMutation.Field()
        revoke_rotating_secret_credential = RevokeRotatingSecretCredentialMutation.Field()
        pause_rotating_secret = PauseRotatingSecretMutation.Field()
        resume_rotating_secret = ResumeRotatingSecretMutation.Field()
        validate_rotation_credentials = ValidateRotationCredentialsMutation.Field()

    # Log Streams (Enterprise)
    if _LOG_STREAMS_AVAILABLE:
        create_log_stream = CreateLogStreamMutation.Field()
        update_log_stream = UpdateLogStreamMutation.Field()
        toggle_log_stream = ToggleLogStreamMutation.Field()
        delete_log_stream = DeleteLogStreamMutation.Field()
        test_log_stream_connection = TestLogStreamConnectionMutation.Field()
        retry_log_stream_delivery = RetryLogStreamDeliveryMutation.Field()

    # AI Agents
    create_agent = CreateAgentMutation.Field()
    update_agent = UpdateAgentMutation.Field()
    delete_agent = DeleteAgentMutation.Field()
    assign_agent_member = AssignAgentMemberMutation.Field()
    update_agent_member_workflows = UpdateAgentMemberWorkflowsMutation.Field()
    remove_agent_member = RemoveAgentMemberMutation.Field()
    create_agent_workflow = CreateAgentWorkflowMutation.Field()
    update_agent_workflow = UpdateAgentWorkflowMutation.Field()
    delete_agent_workflow = DeleteAgentWorkflowMutation.Field()
    create_agent_connection = CreateAgentConnectionMutation.Field()
    update_agent_connection = UpdateAgentConnectionMutation.Field()
    create_custom_agent_connection = CreateCustomAgentConnectionMutation.Field()
    create_agent_app_connection = CreateAgentAppConnectionMutation.Field()
    update_agent_app_connection = UpdateAgentAppConnectionMutation.Field()
    update_custom_agent_connection = UpdateCustomAgentConnectionMutation.Field()
    allow_agent_connection_host = AllowAgentConnectionHostMutation.Field()
    approve_agent_connection_host_rules = (
        ApproveAgentConnectionHostRulesMutation.Field()
    )
    delete_agent_connection = DeleteAgentConnectionMutation.Field()
    grant_agent_workflow = GrantAgentWorkflowMutation.Field()
    revoke_agent_workflow_grant = RevokeAgentWorkflowGrantMutation.Field()
    set_agent_connection_policy = SetAgentConnectionPolicyMutation.Field()
    remove_agent_workflow_grant_allow = RemoveAgentWorkflowGrantAllowMutation.Field()
    set_agent_workflow_context = SetAgentWorkflowContextMutation.Field()
    update_agent_settings = UpdateAgentSettingsMutation.Field()
    mint_agent_token = MintAgentTokenMutation.Field()
    revoke_agent_token = RevokeAgentTokenMutation.Field()
    resolve_agent_request = ResolveAgentRequestMutation.Field()
    set_agent_request_reviewers = SetAgentRequestReviewersMutation.Field()
    fulfill_agent_request = FulfillAgentRequestMutation.Field()
    approve_agent_request_action = ApproveAgentRequestActionMutation.Field()
    revoke_agent_session = RevokeAgentSessionMutation.Field()


schema = graphene.Schema(query=Query, mutation=Mutation)
