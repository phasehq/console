"""A custom HTTP Connection that reaches a packaged service's hosts is held to
that service's secret guard, so the calls the packaged Connection always
refuses are refused through the custom one too."""

import pytest

from api.utils.agent_config import REGISTRY
from api.utils.agent_config.registry import host_rules_overlap

from ..custom_connections import (
    CLIENT,
    bearer_definition,
    custom_connection,
    fetch_config,
    grant,
    live_packaged_connection,
    member_client,
    runtime_post,
    use_test_server_keypair,
    workspace,
)
from ..provider_rules import expected_wire


WITHOUT_PROVIDER_RULES = [
    feature for feature in CLIENT["features"] if feature != "provider_rules"
]


def _exact(value, **members):
    return {"match": "exact", "value": value, **members}


def _suffix(value, **members):
    return {"match": "suffix", "value": value, **members}


def _guard(service_type):
    return REGISTRY.get_service(service_type)["secret_guard"]


def _paths(service_type):
    return _guard(service_type)["paths"]


# Which host rules can match the same host name


@pytest.mark.parametrize(
    "left,right",
    [
        (_exact("api.github.com"), _exact("api.github.com")),
        (_exact("api.github.com"), _exact("API.GitHub.com")),
        (_exact("api.github.com"), _suffix(".github.com")),
        (_exact("api.github.com"), _suffix(".api.github.com")),
        # A suffix rule takes its own name as well as the names below it.
        (_exact("gitlab.com"), _suffix(".gitlab.com")),
        (_suffix(".github.com"), _suffix(".api.github.com")),
        (_suffix(".github.com"), _suffix(".github.com")),
        # Ports and paths narrow a rule but never move it to another host.
        (
            _exact("gitlab.com", port=443, path="/api/*"),
            _exact("gitlab.com", port=8443),
        ),
    ],
)
def test_host_rules_that_share_a_host_name_overlap(left, right):
    assert host_rules_overlap(left, right)
    assert host_rules_overlap(right, left)


@pytest.mark.parametrize(
    "left,right",
    [
        (_exact("api.github.com"), _exact("api.example.com")),
        (_exact("api.github.com"), _exact("uploads.github.com")),
        (_exact("github.com"), _suffix(".api.github.com")),
        (_exact("api.github.com"), _suffix(".hub.com")),
        (_exact("notgithub.com"), _suffix(".github.com")),
        (_suffix(".github.com"), _suffix(".gitlab.com")),
        (_suffix(".notgithub.com"), _suffix(".github.com")),
    ],
)
def test_host_rules_with_no_host_name_in_common_do_not_overlap(left, right):
    assert not host_rules_overlap(left, right)
    assert not host_rules_overlap(right, left)


# Which guard rules a set of host rules takes on


@pytest.mark.parametrize(
    "hosts",
    [
        [_exact("api.github.com", port=443)],
        [_suffix(".github.com")],
        [_exact("api.example.com"), _exact("api.github.com", path="/repos/*")],
    ],
)
def test_hosts_that_reach_github_take_githubs_guard(hosts):
    assert REGISTRY.secret_guard_for_hosts(hosts) == _guard("github")


@pytest.mark.parametrize(
    "hosts",
    [
        [_exact("api.example.com", port=443, path="/v1/*")],
        [_suffix(".example.com")],
        [_exact("github.example.com")],
        # AWS's guard names SigV4 operations, which a Connection that sets a
        # header cannot send, and customers serve their own APIs there.
        [_suffix(".amazonaws.com")],
        [_exact("abc123.execute-api.us-east-1.amazonaws.com")],
        [_suffix(".abc123.execute-api.us-east-1.amazonaws.com")],
    ],
)
def test_hosts_that_reach_no_guarded_service_take_no_guard(hosts):
    assert REGISTRY.secret_guard_for_hosts(hosts) == {}


def test_hosts_that_reach_several_services_take_each_guard_once():
    hosts = [_suffix(".github.com"), _exact("gitlab.com"), _exact("api.github.com")]

    guard = REGISTRY.secret_guard_for_hosts(hosts)

    assert guard["paths"] == _paths("github") + _paths("gitlab")
    paths = guard["paths"]
    assert len(paths) == len({tuple(sorted(rule.items())) for rule in paths})
    # The fields of GitLab's GraphQL API come with its paths.
    assert guard["graphql"] == _guard("gitlab")["graphql"]


def test_the_guard_rules_handed_out_are_copies():
    guard = REGISTRY.secret_guard_for_hosts([_exact("gitlab.com")])
    guard["paths"][0]["pattern"] = "/changed"
    guard["graphql"][0]["fields"][0]["name"] = "changed"

    assert REGISTRY.secret_guard_for_hosts([_exact("gitlab.com")]) == _guard("gitlab")


def test_every_guarded_service_but_aws_guards_the_hosts_it_names():
    for service_type in sorted(REGISTRY.guarded_service_types - {"aws"}):
        service = REGISTRY.get_service(service_type)
        assert service["hosts"], service_type
        for rule in service["hosts"]:
            assert (
                REGISTRY.secret_guard_for_hosts([rule]) == service["secret_guard"]
            ), service_type


# What a proxy receives


@pytest.fixture(autouse=True)
def server_keypair(monkeypatch):
    use_test_server_keypair(monkeypatch)


@pytest.fixture
def space(db):
    return workspace("custom-guard")


def _custom(space, name, hosts):
    connection_definition = bearer_definition()
    connection_definition["hosts"] = hosts
    connection = custom_connection(space, connection_definition, name=name)
    grant(space, connection)
    return connection


def _by_name(payload):
    return {
        connection["connectionName"]: connection
        for connection in payload["connections"]
    }


def test_a_custom_connection_for_a_guarded_host_carries_that_services_guard(space):
    _custom(space, "exact", [_exact("api.github.com", port=443)])
    _custom(space, "suffix", [_suffix(".github.com")])
    _custom(space, "other", [_exact("api.example.com", port=443)])
    _custom(
        space, "own-aws-api", [_exact("abc123.execute-api.us-east-1.amazonaws.com")]
    )
    client = member_client(space)
    github_guard = {"paths": expected_wire("github")["secretGuard"]["paths"]}

    for payload in (fetch_config(client, space.workflow), runtime_post(client)):
        connections = _by_name(payload)
        assert connections["exact"]["secretGuard"] == github_guard
        assert connections["suffix"]["secretGuard"] == github_guard
        assert "secretGuard" not in connections["other"]
        assert "secretGuard" not in connections["own-aws-api"]
        # The rest of a custom Connection's payload is its own.
        for connection in connections.values():
            assert connection["serviceType"] == "http"
            assert connection["credentialEnvironment"] == []


def test_a_custom_connection_that_reaches_two_services_carries_both_guards(space):
    _custom(
        space, "both", [_exact("api.github.com"), _exact("gitlab.com", path="/api/*")]
    )

    connection = _by_name(fetch_config(member_client(space), space.workflow))["both"]

    assert connection["secretGuard"] == {
        "paths": expected_wire("github")["secretGuard"]["paths"]
        + expected_wire("gitlab")["secretGuard"]["paths"],
        "graphql": expected_wire("gitlab")["secretGuard"]["graphql"],
    }


def test_a_custom_connection_on_gitlab_com_is_sent_the_registry_token_rule(space):
    _custom(space, "gitlab", [_exact("gitlab.com")])

    connection = _by_name(fetch_config(member_client(space), space.workflow))["gitlab"]

    assert {
        "method": "GET",
        "pattern": "/jwt/auth",
        "operation": "GitLab container registry token",
    } in connection["secretGuard"]["paths"]


def test_a_packaged_connections_rules_are_unchanged_beside_a_custom_one(space):
    role = space.member.role
    role.permissions["permissions"]["IntegrationCredentials"] = [
        "create",
        "read",
        "update",
        "delete",
    ]
    role.save()
    packaged = live_packaged_connection(
        space, "github", {"access_token": "live-github-token"}, name="packaged"
    )
    grant(space, packaged)
    _custom(space, "custom", [_exact("api.github.com", port=443)])

    connections = _by_name(fetch_config(member_client(space), space.workflow))

    assert {
        key: connections["packaged"][key]
        for key in ("credentialEnvironment", "secretGuard")
    } == expected_wire("github")
    assert connections["custom"]["secretGuard"] == {
        "paths": expected_wire("github")["secretGuard"]["paths"]
    }


def test_a_client_that_cannot_apply_a_guard_is_not_sent_the_guarded_custom_connection(
    space,
):
    _custom(space, "other", [_exact("api.example.com", port=443)])
    old_client = member_client(space)
    served = fetch_config(old_client, space.workflow, features=WITHOUT_PROVIDER_RULES)
    assert set(_by_name(served)) == {"other"}

    _custom(space, "exact", [_exact("api.github.com", port=443)])

    refusal = runtime_post(old_client, expect=400)["error"]
    assert refusal["code"] == "client_capability_mismatch"
    assert refusal["details"]["missingFeatures"] == ["provider_rules"]
    assert set(_by_name(fetch_config(member_client(space), space.workflow))) == {
        "other",
        "exact",
    }
