"""The secret guard: which calls each service's manifest stops, and which
Connections list the guard."""

import re

from django.utils import timezone
import pytest

from api.utils.agent_config import REGISTRY
from api.utils.agent_config.access_policy import compile_policy, managed_policies


SECRET_GUARD = {
    "id": "secret_guard",
    "locked": True,
    "rules": [{"class": "credential_minting", "effect": "block"}],
}


def _path_matches(pattern, path, under=False):
    """Whether a guard pattern takes a path, compared as the proxy compares
    it: one segment for each ``*``, without letter case or one trailing
    slash. With ``under`` it also takes every path below one it matches."""

    path = path.lower()
    if len(path) > 1:
        path = path.removesuffix("/")
    pattern = "".join(
        "[^/]*" if character == "*" else re.escape(character)
        for character in pattern.lower()
    )
    if under:
        pattern += "(/.*)?"
    return re.fullmatch(pattern, path) is not None


def _paths_stop(rules, method, path):
    return any(
        rule.get("method", method) == method and _path_matches(rule["pattern"], path)
        for rule in rules
    )


def _guard_stops(service_type, method, path):
    """Whether a service's guard stops a call."""

    return _paths_stop(
        REGISTRY.get_service(service_type)["secret_guard"]["paths"], method, path
    )


def _graphql_stops(rules, path, document):
    """Whether GraphQL guard rules stop a document sent to a path: the path
    is a rule's or lies under it, and the document names one of its fields."""

    names = set(re.findall(r"[_A-Za-z][_0-9A-Za-z]*", document))
    return any(
        _path_matches(rule["pattern"], path, under=True)
        and names & {field["name"] for field in rule["fields"]}
        for rule in rules
    )


# Calls that hand back a new credential. A path rule cannot see a call named in
# the request body: a GraphQL API's are named by field, further down.
_MINTING_CALLS = {
    "gitlab": [
        ("POST", "/api/v4/projects/42/access_tokens"),
        ("POST", "/api/v4/projects/42/access_tokens/7/rotate"),
        ("POST", "/api/v4/projects/42/access_tokens/self/rotate"),
        ("POST", "/api/v4/groups/9/access_tokens"),
        ("POST", "/api/v4/groups/9/access_tokens/7/rotate"),
        ("POST", "/api/v4/user/personal_access_tokens"),
        ("POST", "/api/v4/users/3/personal_access_tokens"),
        ("POST", "/api/v4/personal_access_tokens/7/rotate"),
        ("POST", "/api/v4/personal_access_tokens/self/rotate"),
        ("POST", "/api/v4/users/3/impersonation_tokens"),
        ("POST", "/api/v4/projects/42/deploy_tokens"),
        ("POST", "/api/v4/groups/9/deploy_tokens"),
        ("POST", "/api/v4/projects/42/triggers"),
        ("POST", "/api/v4/user/runners"),
        ("POST", "/api/v4/runners"),
        # A deploy key, or an SSH key on a user, is a key the caller supplies
        # that keeps its access after the Connection's grant ends.
        ("POST", "/api/v4/projects/42/deploy_keys"),
        ("POST", "/api/v4/projects/42/deploy_keys/7/enable"),
        ("POST", "/api/v4/user/keys"),
        ("POST", "/api/v4/users/3/keys"),
        # A service account's token is a personal access token by another route.
        ("POST", "/api/v4/groups/9/service_accounts/57/personal_access_tokens"),
        (
            "POST",
            "/api/v4/groups/9/service_accounts/57/personal_access_tokens/7/rotate",
        ),
        ("POST", "/api/v4/projects/42/service_accounts/57/personal_access_tokens"),
        (
            "POST",
            "/api/v4/projects/42/service_accounts/57/personal_access_tokens/7/rotate",
        ),
        # A reset hands back the new token, as registering a runner does.
        ("POST", "/api/v4/runners/12/reset_authentication_token"),
        ("POST", "/api/v4/runners/reset_authentication_token"),
        ("POST", "/api/v4/runners/reset_registration_token"),
        ("POST", "/api/v4/projects/42/runners/reset_registration_token"),
        ("POST", "/api/v4/groups/9/runners/reset_registration_token"),
        ("POST", "/api/v4/projects/42/cluster_agents/5/tokens"),
        # A self-managed GitLab may serve the API below a path of its own.
        ("POST", "/gitlab/api/v4/projects/42/cluster_agents/5/tokens"),
        # A respelled path reaches the same route.
        ("POST", "/API/v4/Projects/42/access_tokens/"),
        # The token GitLab's container registry takes, handed out for Basic
        # credentials outside the API.
        ("GET", "/jwt/auth"),
        ("GET", "/gitlab/jwt/auth"),
        # Rails also routes a format ending, and a POST that names GET.
        ("GET", "/jwt/auth.xml"),
        ("GET", "/gitlab/jwt/auth.txt"),
        ("POST", "/jwt/auth"),
    ],
    "cloudflare": [
        ("POST", "/client/v4/user/tokens"),
        ("PUT", "/client/v4/user/tokens/abc123/value"),
        ("POST", "/client/v4/accounts/acc1/tokens"),
        ("PUT", "/client/v4/accounts/acc1/tokens/abc123/value"),
        ("POST", "/client/v4/accounts/acc1/r2/temp-access-credentials"),
        ("POST", "/client/v4/accounts/acc1/access/service_tokens"),
        ("POST", "/client/v4/zones/z1/access/service_tokens"),
        ("POST", "/client/v4/accounts/acc1/access/service_tokens/st1/rotate"),
        # A tunnel's token is read, not made: it is what runs the connector.
        ("GET", "/client/v4/accounts/acc1/cfd_tunnel/t1/token"),
        ("GET", "/client/v4/accounts/acc1/warp_connector/t1/token"),
        # A new tunnel comes back with its token, or runs on the caller's secret.
        ("POST", "/client/v4/accounts/acc1/cfd_tunnel"),
        ("POST", "/client/v4/accounts/acc1/stream/keys"),
    ],
    "vercel": [
        ("POST", "/v3/user/tokens"),
        ("POST", "/v1/projects/prj_1/token"),
        # Called with an empty body, it makes a new bypass secret.
        ("PATCH", "/v1/projects/prj_1/protection-bypass"),
        # A route may also answer under a version other than the documented one.
        ("POST", "/v5/user/tokens"),
        ("POST", "/v2/projects/prj_1/token"),
        ("PATCH", "/v2/projects/prj_1/protection-bypass"),
        ("POST", "/v1/edge-config/ecfg_1/token"),
        # The same Edge Config token, under the API's newer name.
        ("POST", "/v1/global-config/ecfg_1/token"),
    ],
    "supabase": [("POST", "/v1/projects/abcdefghij/api-keys")],
    "github": [
        ("POST", "/app/installations/1/access_tokens"),
        # An Enterprise Server serves the same API below /api/v3.
        ("POST", "/api/v3/app/installations/1/access_tokens"),
        # A runner registration token or just-in-time configuration enrols a
        # runner that outlives the Connection.
        ("POST", "/repos/acme/app/actions/runners/registration-token"),
        ("POST", "/orgs/acme/actions/runners/registration-token"),
        ("POST", "/enterprises/acme/actions/runners/registration-token"),
        ("POST", "/repos/acme/app/actions/runners/generate-jitconfig"),
        ("POST", "/orgs/acme/actions/runners/generate-jitconfig"),
        ("POST", "/enterprises/acme/actions/runners/generate-jitconfig"),
        ("POST", "/api/v3/repos/acme/app/actions/runners/registration-token"),
        ("POST", "/api/v3/orgs/acme/actions/runners/registration-token"),
        ("POST", "/api/v3/enterprises/acme/actions/runners/registration-token"),
        ("POST", "/api/v3/repos/acme/app/actions/runners/generate-jitconfig"),
        ("POST", "/api/v3/orgs/acme/actions/runners/generate-jitconfig"),
        ("POST", "/api/v3/enterprises/acme/actions/runners/generate-jitconfig"),
        # A deploy key is an SSH key the caller supplies, with no expiry, as
        # is an SSH key added to the token's user.
        ("POST", "/repos/acme/app/keys"),
        ("POST", "/api/v3/repos/acme/app/keys"),
        ("POST", "/user/keys"),
        ("POST", "/api/v3/user/keys"),
        # GitHub answers on a repository's or an organisation's numeric id as
        # it does on its name.
        ("POST", "/repositories/1296269/actions/runners/registration-token"),
        ("POST", "/repositories/1296269/actions/runners/generate-jitconfig"),
        ("POST", "/repositories/1296269/keys"),
        ("POST", "/organizations/9919/actions/runners/registration-token"),
        ("POST", "/organizations/9919/actions/runners/generate-jitconfig"),
        ("POST", "/api/v3/repositories/1296269/actions/runners/registration-token"),
        ("POST", "/api/v3/repositories/1296269/actions/runners/generate-jitconfig"),
        ("POST", "/api/v3/repositories/1296269/keys"),
        ("POST", "/api/v3/organizations/9919/actions/runners/registration-token"),
        ("POST", "/api/v3/organizations/9919/actions/runners/generate-jitconfig"),
        ("POST", "/ghe/api/v3/repositories/1296269/keys"),
        ("POST", "/ghe/api/v3/organizations/9919/actions/runners/registration-token"),
        # An Enterprise Server site administrator's token to act as another user.
        ("POST", "/api/v3/admin/users/octocat/authorizations"),
        ("POST", "/ghe/api/v3/admin/users/octocat/authorizations"),
    ],
}
_OTHER_CALLS = {
    "gitlab": [
        ("GET", "/api/v4/projects/42/access_tokens"),
        ("DELETE", "/api/v4/projects/42/access_tokens/7"),
        ("GET", "/api/v4/personal_access_tokens"),
        ("POST", "/api/v4/projects/42/issues"),
        ("POST", "/api/v4/projects/42/triggers/5/take_ownership"),
        ("GET", "/api/v4/runners"),
        ("GET", "/api/v4/projects/42/deploy_keys"),
        ("DELETE", "/api/v4/projects/42/deploy_keys/7"),
        ("GET", "/api/v4/user/keys"),
        ("DELETE", "/api/v4/user/keys/7"),
        # Making a service account hands back no token.
        ("POST", "/api/v4/groups/9/service_accounts"),
        ("GET", "/api/v4/groups/9/service_accounts"),
        (
            "DELETE",
            "/api/v4/groups/9/service_accounts/57/personal_access_tokens/7",
        ),
        ("GET", "/api/v4/runners/12"),
        ("POST", "/api/v4/runners/verify"),
        ("POST", "/api/v4/projects/42/cluster_agents"),
        ("GET", "/api/v4/projects/42/cluster_agents/5/tokens"),
        ("DELETE", "/api/v4/projects/42/cluster_agents/5/tokens/1"),
    ],
    "cloudflare": [
        ("GET", "/client/v4/user/tokens"),
        ("PUT", "/client/v4/user/tokens/abc123"),
        ("GET", "/client/v4/user/tokens/verify"),
        ("POST", "/client/v4/zones/z1/dns_records"),
        ("GET", "/client/v4/accounts/acc1/access/service_tokens"),
        # A refresh extends a service token and hands back no secret.
        ("POST", "/client/v4/accounts/acc1/access/service_tokens/st1/refresh"),
        ("DELETE", "/client/v4/accounts/acc1/access/service_tokens/st1"),
        ("GET", "/client/v4/accounts/acc1/cfd_tunnel/t1"),
        ("GET", "/client/v4/accounts/acc1/cfd_tunnel/t1/configurations"),
        ("POST", "/client/v4/accounts/acc1/cfd_tunnel/t1/token"),
        ("GET", "/client/v4/accounts/acc1/cfd_tunnel"),
        ("PATCH", "/client/v4/accounts/acc1/cfd_tunnel/t1"),
        ("DELETE", "/client/v4/accounts/acc1/cfd_tunnel/t1"),
        ("PUT", "/client/v4/accounts/acc1/cfd_tunnel/t1/configurations"),
        ("GET", "/client/v4/accounts/acc1/warp_connector"),
        ("POST", "/client/v4/accounts/acc1/warp_connector"),
        ("PATCH", "/client/v4/accounts/acc1/warp_connector/t1"),
        ("GET", "/client/v4/accounts/acc1/tunnels"),
        ("POST", "/client/v4/accounts/acc1/tunnels"),
        ("GET", "/client/v4/accounts/acc1/stream/keys"),
        ("DELETE", "/client/v4/accounts/acc1/stream/keys/k1"),
    ],
    "vercel": [
        ("GET", "/v5/user/tokens"),
        ("POST", "/v13/deployments"),
        ("GET", "/v9/projects/prj_1"),
        ("POST", "/v10/projects/prj_1/env"),
        ("GET", "/v1/projects/prj_1/token"),
        ("POST", "/v1/edge-config"),
        ("GET", "/v1/edge-config/ecfg_1/tokens"),
        ("DELETE", "/v1/edge-config/ecfg_1/tokens"),
        ("PATCH", "/v1/edge-config/ecfg_1/items"),
        ("GET", "/v1/global-config/ecfg_1/token"),
    ],
    "supabase": [
        ("GET", "/v1/projects/abcdefghij/api-keys"),
        ("POST", "/v1/projects"),
        ("POST", "/v1/projects/abcdefghij/cli/login-role"),
        ("DELETE", "/v1/projects/abcdefghij/cli/login-role"),
    ],
    "github": [
        ("GET", "/app/installations/1"),
        ("POST", "/repos/acme/app/issues"),
        ("GET", "/repos/acme/app/keys"),
        ("DELETE", "/repos/acme/app/keys/7"),
        ("GET", "/repos/acme/app/actions/runners"),
        ("POST", "/user/repos"),
        ("GET", "/user/keys"),
        ("DELETE", "/user/keys/7"),
        ("GET", "/repositories/1296269"),
        ("GET", "/repositories/1296269/keys"),
        ("POST", "/repositories/1296269/issues"),
        ("GET", "/organizations/9919/actions/runners"),
        ("POST", "/organizations/9919/repos"),
        ("POST", "/api/v3/admin/users"),
        ("DELETE", "/api/v3/admin/users/octocat/authorizations"),
    ],
}


def _calls(table):
    return [
        (service_type, method, path)
        for service_type, calls in table.items()
        for method, path in calls
    ]


@pytest.mark.parametrize("service_type,method,path", _calls(_MINTING_CALLS))
def test_a_call_that_mints_a_credential_is_in_its_services_guard(
    service_type, method, path
):
    assert _guard_stops(service_type, method, path)


@pytest.mark.parametrize("service_type,method,path", _calls(_OTHER_CALLS))
def test_the_guard_leaves_other_calls_alone(service_type, method, path):
    assert not _guard_stops(service_type, method, path)


def test_every_guard_path_rule_names_its_method_and_what_it_stops():
    for service_type in REGISTRY.guarded_service_types - {"aws"}:
        service = REGISTRY.get_service(service_type)
        assert set(service["secret_guard"]) <= {"paths", "graphql"}
        for rule in service["secret_guard"].get("paths", ()):
            assert set(rule) == {"method", "pattern", "operation"}, rule
            assert rule["operation"].startswith(service["display_name"])


# GraphQL: every call has one method and one path, and names what it does in
# its document, so the guard lists fields.

# What each field hands back, from GitLab's own schema.
_GITLAB_GRAPHQL_FIELDS = {
    "personalAccessTokenCreate",
    "personalAccessTokenRotate",
    "clusterAgentTokenCreate",
    "pipelineTriggerCreate",
    "runnerCreate",
    # The one field of a runner that holds its token, whichever call reads it.
    "ephemeralAuthenticationToken",
    "runnersRegistrationTokenReset",
}


def test_gitlabs_guard_names_the_graphql_fields_that_hand_back_a_credential():
    rules = REGISTRY.get_service("gitlab")["secret_guard"]["graphql"]

    # At the root and under a relative URL root, as its path rules are: the
    # API's path, and the cable path, where the same documents run over a
    # WebSocket.
    assert [rule["pattern"] for rule in rules] == [
        "/api/graphql",
        "/*/api/graphql",
        "/-/cable",
        "/*/-/cable",
    ]
    for rule in rules:
        assert {field["name"] for field in rule["fields"]} == _GITLAB_GRAPHQL_FIELDS
        for field in rule["fields"]:
            assert set(field) == {"name", "operation"}
            assert field["operation"].startswith("GitLab ")


def test_railways_guard_names_the_graphql_fields_that_hand_back_a_token():
    # Railway's API is GraphQL alone, so its guard has no path rules.
    assert REGISTRY.get_service("railway")["secret_guard"] == {
        "graphql": [
            {
                "pattern": "/graphql",
                "fields": [
                    {"name": "apiTokenCreate", "operation": "Railway API token"},
                    {
                        "name": "projectTokenCreate",
                        "operation": "Railway project token",
                    },
                ],
            }
        ]
    }


_RAILWAY_TOKEN_MUTATION = 'mutation { apiTokenCreate(input: {name: "ci"}) }'


@pytest.mark.parametrize("path", ["/graphql/v2", "/GraphQL/v2/", "/graphql"])
def test_railways_guard_stops_a_token_mutation_sent_to_its_api(path):
    # The API is served at /graphql/v2, under the one path the rule names.
    rules = REGISTRY.get_service("railway")["secret_guard"]["graphql"]

    assert _graphql_stops(rules, path, _RAILWAY_TOKEN_MUTATION)
    assert _graphql_stops(
        rules, path, "mutation M { projectTokenCreate(input: {}) }"
    )
    assert not _graphql_stops(rules, path, "query { me { projects { id } } }")


@pytest.mark.parametrize(
    "hosts",
    [
        [{"match": "exact", "value": "gitlab.com"}],
        [{"match": "exact", "value": "gitlab.com", "port": 443}],
        [{"match": "suffix", "value": ".gitlab.com"}],
    ],
)
def test_a_custom_connection_on_gitlab_com_cannot_get_a_registry_token(hosts):
    # A custom Connection need not keep to /api/*, as GitLab's own does.
    paths = REGISTRY.secret_guard_for_hosts(hosts)["paths"]

    assert _paths_stop(paths, "GET", "/jwt/auth")
    assert _paths_stop(paths, "GET", "/JWT/Auth/")
    assert _paths_stop(paths, "GET", "/jwt/auth.xml")
    assert _paths_stop(paths, "POST", "/jwt/auth")
    assert not _paths_stop(paths, "GET", "/api/v4/projects/42/registry/repositories")


def test_a_custom_connection_on_railways_api_host_cannot_mint_a_token():
    hosts = [{"match": "exact", "value": "backboard.railway.com"}]

    rules = REGISTRY.secret_guard_for_hosts(hosts)["graphql"]

    assert _graphql_stops(rules, "/graphql/v2", _RAILWAY_TOKEN_MUTATION)


def test_the_services_with_graphql_guard_rules():
    assert [
        service_type
        for service_type in sorted(REGISTRY.guarded_service_types)
        if "graphql" in REGISTRY.get_service(service_type)["secret_guard"]
    ] == ["gitlab", "railway"]


def _graphql_guard(value):
    from api.utils.agent_config.registry import _validate_secret_guard

    return _validate_secret_guard({"graphql": value}, aws=False, location="test")


def test_a_graphql_rule_alone_makes_a_guard():
    rule = {
        "pattern": "/graphql",
        "fields": [{"name": "tokenCreate", "operation": "Example token"}],
    }

    assert _graphql_guard([rule]) == {"graphql": [rule]}


@pytest.mark.parametrize(
    "rules",
    [
        [],
        [{"pattern": "/graphql", "fields": []}],
        [{"pattern": "/graphql"}],
        [{"fields": [{"name": "tokenCreate", "operation": "Example token"}]}],
        [{"pattern": "graphql", "fields": [{"name": "a", "operation": "b"}]}],
        [{"pattern": "/graphql", "fields": [{"name": "tokenCreate"}]}],
        [{"pattern": "/graphql", "fields": [{"name": "", "operation": "b"}]}],
        # A name is one GraphQL name: no selection, argument or spacing.
        [{"pattern": "/graphql", "fields": [{"name": "a b", "operation": "b"}]}],
        [{"pattern": "/graphql", "fields": [{"name": "a{b}", "operation": "b"}]}],
        [{"pattern": "/graphql", "fields": [{"name": "1a", "operation": "b"}]}],
        [{"pattern": "/graphql", "fields": [{"name": "a", "operation": "b\n"}]}],
        [
            {
                "pattern": "/graphql",
                "fields": [
                    {"name": "a", "operation": "b"},
                    {"name": "a", "operation": "c"},
                ],
            }
        ],
        [
            {
                "pattern": "/graphql",
                "fields": [{"name": "a", "operation": "b"}],
                "method": "POST",
            }
        ],
    ],
)
def test_a_malformed_graphql_rule_is_refused(rules):
    from api.utils.agent_config.errors import ConfigRegistryError

    with pytest.raises(ConfigRegistryError):
        _graphql_guard(rules)


# AWS


def test_the_aws_guard_stops_grafana_service_account_and_gamelift_compute_tokens():
    aws = REGISTRY.get_service("aws")

    assert "GetComputeAuthToken" in aws["secret_guard"]["operations"]["gamelift"]
    assert {
        "method": "POST",
        "pattern": "/workspaces/*/serviceaccounts/*/tokens",
        "operation": "grafana:CreateWorkspaceServiceAccountToken",
        "services": ["grafana"],
    } in aws["secret_guard"]["paths"]


@pytest.mark.parametrize(
    "service,operation",
    [
        # A fleet instance's SSH key or password, and credentials for a
        # session on one or for a build's upload.
        ("gamelift", "GetInstanceAccess"),
        ("gamelift", "GetComputeAccess"),
        ("gamelift", "RequestUploadCredentials"),
        ("lightsail", "GetRelationalDatabaseMasterUserPassword"),
        ("lightsail", "CreateContainerServiceRegistryLogin"),
        # An SSH key the caller holds, for instances it launches or one running.
        ("ec2", "ImportKeyPair"),
        ("ec2-instance-connect", "SendSSHPublicKey"),
        ("ec2-instance-connect", "SendSerialConsoleSSHPublicKey"),
        # A URL that signs its holder in to a SageMaker app.
        ("sagemaker", "CreatePresignedDomainUrl"),
        ("sagemaker", "CreatePresignedNotebookInstanceUrl"),
        ("sagemaker", "CreatePresignedMlflowTrackingServerUrl"),
        ("sagemaker", "CreatePresignedMlflowAppUrl"),
        ("sagemaker", "CreatePartnerAppPresignedUrl"),
    ],
)
def test_an_aws_operation_that_hands_back_a_credential_is_guarded(service, operation):
    operations = REGISTRY.get_service("aws")["secret_guard"]["operations"]

    assert operation in operations[service]


def _aws_guard_stops(service, method, path, query=(), host=None):
    """Whether the AWS guard's path rules stop a call, compared as the proxy
    compares them: the method, the signing service, a DNS label of the host,
    a query parameter the call carries, then the path."""

    host = host or f"{service}.us-east-1.amazonaws.com"
    labels = {label.removesuffix("-fips") for label in host.split(".")}
    path = path.lower()
    if len(path) > 1:
        path = path.removesuffix("/")
    for rule in REGISTRY.get_service("aws")["secret_guard"]["paths"]:
        if rule.get("method", method) != method:
            continue
        if service not in rule.get("services", [service]):
            continue
        if "host_label" in rule and rule["host_label"] not in labels:
            continue
        if "query" in rule and rule["query"] not in query:
            continue
        pattern = "".join(
            "[^/]*" if character == "*" else re.escape(character)
            for character in rule["pattern"].lower()
        )
        if re.fullmatch(pattern, path):
            return True
    return False


_AWS_MINTING_CALLS = [
    # AppSync: the key's id is the key itself.
    ("appsync", "GET", "/v1/apis/abc123/apikeys", ()),
    ("appsync", "POST", "/v1/apis/abc123/apikeys", ()),
    ("appsync", "POST", "/v1/apis/abc123/apikeys/da2-keyid", ()),
    # API Gateway hands back key values on request.
    ("apigateway", "POST", "/apikeys", ()),
    ("apigateway", "GET", "/apikeys", ("includeValues",)),
    ("apigateway", "GET", "/apikeys/abc123", ("includeValue",)),
    # IoT: a claim certificate and key, or a certificate for the caller's CSR.
    ("iot", "POST", "/provisioning-templates/fleet/provisioning-claim", ()),
    ("iot", "POST", "/certificates", ("setAsActive",)),
    ("iot", "POST", "/keys-and-certificate", ()),
    # Or a certificate the caller made itself.
    ("iot", "POST", "/certificate/register", ()),
    ("iot", "POST", "/certificate/register", ("setAsActive",)),
    ("iot", "POST", "/certificate/register-no-ca", ()),
]
_AWS_OTHER_CALLS = [
    ("appsync", "GET", "/v1/apis/abc123", ()),
    ("appsync", "DELETE", "/v1/apis/abc123/apikeys/da2-keyid", ()),
    ("apigateway", "GET", "/apikeys", ()),
    ("apigateway", "GET", "/apikeys/abc123", ()),
    ("apigateway", "GET", "/restapis", ("includeValues",)),
    ("iot", "GET", "/provisioning-templates/fleet", ()),
    ("iot", "GET", "/certificates", ()),
    ("iot", "GET", "/certificates/abc123", ()),
    ("iot", "POST", "/provisioning-templates", ()),
]


@pytest.mark.parametrize("service,method,path,query", _AWS_MINTING_CALLS)
def test_an_aws_call_that_hands_back_a_credential_is_guarded(
    service, method, path, query
):
    assert _aws_guard_stops(service, method, path, query)


@pytest.mark.parametrize("service,method,path,query", _AWS_OTHER_CALLS)
def test_the_aws_guard_leaves_other_rest_calls_alone(service, method, path, query):
    assert not _aws_guard_stops(service, method, path, query)


def test_the_iot_certificate_rules_apply_only_to_an_iot_host():
    assert not _aws_guard_stops(
        "execute-api",
        "POST",
        "/certificates",
        host="abc123.execute-api.us-east-1.amazonaws.com",
    )
    assert _aws_guard_stops(
        "execute-api", "POST", "/certificates", host="iot.us-east-1.amazonaws.com"
    )


# Which Connections list the guard


@pytest.mark.parametrize(
    "service_type",
    ["aws", "github", "gitlab", "cloudflare", "vercel", "supabase", "railway"],
)
def test_a_service_with_guard_rules_lists_the_secret_guard(service_type):
    assert managed_policies(service_type) == [SECRET_GUARD]
    compiled = compile_policy({}, [], timezone.now(), service_type=service_type)
    assert compiled["managed"] == [SECRET_GUARD]


@pytest.mark.parametrize("service_type", ["render", "http", "postgres"])
def test_a_service_without_guard_rules_lists_no_secret_guard(service_type):
    assert managed_policies(service_type) == []
    compiled = compile_policy({}, [], timezone.now(), service_type=service_type)
    assert compiled["managed"] == []
