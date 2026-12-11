"""Changing the environments an app Connection covers: the list a member saves
changes what they saw, and nothing else."""

import pytest
from graphql import GraphQLError

from api.models import Organisation
from api.utils.agent_app_access import MAX_ENVIRONMENTS, connection_environments
from api.utils.resource_deletion import (
    restore_environment,
    schedule_environment_deletion,
)
from backend.graphene.agents.mutations import UpdateAgentAppConnectionMutation

from .app_secrets import (
    app_connection,
    lab,  # noqa: F401
    member,
    sse_app,
)
from .custom_connections import graphql, info


def _ids(environments):
    return sorted(str(environment.id) for environment in environments)


def _save(organisation_member, connection, environments, expected=None):
    return UpdateAgentAppConnectionMutation.mutate(
        None,
        info(organisation_member),
        connection_id=connection.id,
        environment_ids=[str(environment.id) for environment in environments],
        **(
            {}
            if expected is None
            else {
                "expected_environment_ids": [
                    str(environment.id) for environment in expected
                ]
            }
        ),
    ).connection


def test_a_save_started_from_environments_that_changed_is_refused(lab):
    connection = app_connection(lab, [lab.dev])

    # Production was removed after the editor read [Development, Production].
    with pytest.raises(GraphQLError, match="changed since you opened it"):
        _save(
            lab.approver,
            connection,
            [lab.dev, lab.staging, lab.prod],
            expected=[lab.dev, lab.prod],
        )

    assert _ids(connection_environments(connection)) == _ids([lab.dev])


def test_a_save_started_from_the_stored_environments_goes_through(lab):
    connection = app_connection(lab, [lab.dev, lab.prod])

    _save(
        lab.approver,
        connection,
        [lab.dev, lab.staging],
        expected=[lab.prod, lab.dev],
    )

    assert _ids(connection_environments(connection)) == _ids([lab.dev, lab.staging])


def test_the_environments_a_save_started_from_are_those_the_member_sees(lab):
    connection = app_connection(lab, [lab.dev, lab.prod])
    editor = member(lab, "dev-staging", app=lab.app, environments=[lab.dev, lab.staging])

    _save(editor, connection, [lab.dev, lab.staging], expected=[lab.dev])

    assert _ids(connection_environments(connection)) == _ids(
        [lab.dev, lab.staging, lab.prod]
    )


def test_a_save_keeps_the_environments_the_member_cannot_see(lab):
    connection = app_connection(lab, [lab.dev, lab.staging, lab.prod])
    editor = member(lab, "dev-staging", app=lab.app, environments=[lab.dev, lab.staging])

    _save(editor, connection, [lab.dev])

    assert _ids(connection_environments(connection)) == _ids([lab.dev, lab.prod])


def test_a_member_who_cannot_see_the_app_changes_none_of_its_environments(lab):
    connection = app_connection(lab, [lab.dev, lab.staging])

    _save(member(lab, "no-app"), connection, [lab.dev])

    assert _ids(connection_environments(connection)) == _ids([lab.dev, lab.staging])


def test_the_environments_kept_count_towards_the_limit(lab):
    lab.organisation.plan = Organisation.ENTERPRISE_PLAN
    lab.organisation.save(update_fields=["plan"])
    app, environments = sse_app(
        lab,
        name="billing-service",
        environments=tuple(
            f"Region {number}" for number in range(MAX_ENVIRONMENTS + 1)
        ),
    )
    seen, unseen = environments[:MAX_ENVIRONMENTS], environments[MAX_ENVIRONMENTS]
    connection = app_connection(lab, [seen[0], unseen], app=app)
    editor = member(lab, "regions", app=app, environments=seen)

    with pytest.raises(GraphQLError, match=f"at most {MAX_ENVIRONMENTS}"):
        _save(editor, connection, seen)

    assert _ids(connection_environments(connection)) == _ids([seen[0], unseen])


def test_the_environments_scheduled_for_deletion_count_towards_the_limit(lab):
    lab.organisation.plan = Organisation.ENTERPRISE_PLAN
    lab.organisation.save(update_fields=["plan"])
    app, environments = sse_app(
        lab,
        name="billing-service",
        environments=tuple(
            f"Region {number}" for number in range(MAX_ENVIRONMENTS + 1)
        ),
    )
    listed, pending = environments[:MAX_ENVIRONMENTS], environments[MAX_ENVIRONMENTS]
    connection = app_connection(lab, [*listed[:-1], pending], app=app)
    schedule_environment_deletion(pending)

    with pytest.raises(GraphQLError, match="scheduled for deletion"):
        _save(member(lab, "owner", managed_key="owner"), connection, listed)

    assert _ids(
        connection_environments(connection, include_pending_deletion=True)
    ) == _ids([*listed[:-1], pending])


def test_a_save_keeps_an_environment_scheduled_for_deletion_for_its_restore(lab):
    connection = app_connection(lab, [lab.dev, lab.prod])
    schedule_environment_deletion(lab.prod)

    _save(lab.approver, connection, [lab.dev, lab.staging])
    restore_environment(lab.prod.id)

    assert _ids(connection_environments(connection)) == _ids(
        [lab.dev, lab.staging, lab.prod]
    )


def test_the_environments_a_save_started_from_can_be_sent_over_graphql(lab):
    connection = app_connection(lab, [lab.dev])
    mutation = """mutation($id: ID!, $envs: [ID!], $expected: [ID!]) {
        updateAgentAppConnection(
            connectionId: $id, environmentIds: $envs, expectedEnvironmentIds: $expected
        ) { connection { environments { name } } }
    }"""

    refused = graphql(
        lab,
        mutation,
        member=lab.approver,
        id=str(connection.id),
        envs=[str(lab.dev.id), str(lab.staging.id)],
        expected=[str(lab.dev.id), str(lab.prod.id)],
    )
    saved = graphql(
        lab,
        mutation,
        member=lab.approver,
        id=str(connection.id),
        envs=[str(lab.dev.id), str(lab.staging.id)],
        expected=[str(lab.dev.id)],
    )

    assert refused.errors and "changed since you opened it" in str(refused.errors[0])
    assert saved.errors is None, saved.errors
    assert [
        environment["name"]
        for environment in saved.data["updateAgentAppConnection"]["connection"][
            "environments"
        ]
    ] == ["Development", "Staging"]
