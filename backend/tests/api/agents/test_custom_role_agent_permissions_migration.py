"""A custom role that could assign Developer or Manager before those roles
gained the Agent resources can still assign them afterwards."""

import copy
import importlib

import pytest
from django.apps import apps

from api.models import Organisation, Role
from api.utils.access.permissions import role_assignment_error
from api.utils.access.roles import default_roles


migration = importlib.import_module(
    "api.migrations.0151_custom_role_agent_permissions"
)

AGENT_RESOURCES = ("Agents", "AgentConnections", "AgentRequests")


def _before_agents(name, **extra):
    """A managed role's permissions as a custom role stored them before Agents,
    with ``extra`` organisation permissions on top."""

    template = default_roles[name]
    permissions = {
        resource: list(actions)
        for resource, actions in template["permissions"].items()
        if resource not in AGENT_RESOURCES
    }
    permissions.update(extra)
    return {
        "permissions": permissions,
        "app_permissions": copy.deepcopy(template["app_permissions"]),
        "global_access": False,
    }


@pytest.fixture
def organisation(db):
    return Organisation.objects.create(
        name="Role ceiling organisation", identity_key="00" * 32
    )


@pytest.fixture
def managed(organisation):
    return {
        key: Role.objects.create(
            name=key.title(), organisation=organisation, is_default=True, managed_key=key
        )
        for key in ("manager", "developer")
    }


def _custom(organisation, name, permissions):
    return Role.objects.create(
        name=name, organisation=organisation, permissions=permissions
    )


def _migrate():
    migration.give_custom_roles_what_managed_roles_gained(apps, None)


@pytest.mark.django_db
def test_a_role_that_held_all_of_developer_can_still_assign_it(organisation, managed):
    lead = _custom(
        organisation,
        "Team lead",
        _before_agents("Developer", Members=["create", "read", "update"]),
    )
    # Without the step, the role's own ceiling refuses the role it could
    # assign the day before.
    assert "Agents" in role_assignment_error([lead], managed["developer"])

    _migrate()
    lead.refresh_from_db()

    assert role_assignment_error([lead], managed["developer"]) is None
    assert lead.permissions["permissions"]["Agents"] == ["create", "read", "update"]
    assert lead.permissions["permissions"]["Members"] == ["create", "read", "update"]
    # It gains what Developer gained and no more: Connections stay with the
    # roles that manage them.
    assert "AgentConnections" not in lead.permissions["permissions"]
    assert role_assignment_error([lead], managed["manager"]) is not None


@pytest.mark.django_db
def test_a_role_that_held_all_of_manager_can_still_assign_both(organisation, managed):
    director = _custom(organisation, "Director", _before_agents("Manager"))
    assert role_assignment_error([director], managed["manager"]) is not None

    _migrate()
    director.refresh_from_db()

    assert role_assignment_error([director], managed["manager"]) is None
    assert role_assignment_error([director], managed["developer"]) is None


@pytest.mark.django_db
def test_a_role_that_held_less_is_left_as_it_was(organisation, managed):
    stored = _before_agents("Developer")
    stored["app_permissions"]["Secrets"] = ["read"]
    reader = _custom(organisation, "Reader", stored)

    _migrate()
    reader.refresh_from_db()

    assert reader.permissions == stored
    assert role_assignment_error([reader], managed["developer"]) is not None


@pytest.mark.django_db
def test_managed_and_misshapen_roles_are_left_alone(organisation, managed):
    misshapen = _custom(organisation, "Old shape", ["read"])
    scoped = _before_agents("Developer")
    scoped["agent_permissions"] = "all"
    odd = _custom(organisation, "Odd scope", scoped)

    _migrate()

    for role in (*managed.values(), misshapen, odd):
        before = copy.deepcopy(role.permissions)
        role.refresh_from_db()
        assert role.permissions == before


@pytest.mark.django_db
def test_the_step_changes_nothing_the_second_time(organisation, managed):
    lead = _custom(organisation, "Team lead", _before_agents("Developer"))

    _migrate()
    lead.refresh_from_db()
    once = copy.deepcopy(lead.permissions)
    _migrate()
    lead.refresh_from_db()

    assert lead.permissions == once
