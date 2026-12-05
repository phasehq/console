import pytest

from api.models import (
    Agent,
    AgentWorkflow,
    CustomUser,
    Organisation,
    OrganisationMember,
    Role,
)
from api.utils.agent_runtime import move_config_generation, render_decoy_format
from api.utils.agents import create_agent_with_default_workflow


@pytest.fixture
def principal(db):
    organisation = Organisation.objects.create(
        name="Agent runtime org", identity_key="00" * 32
    )
    role = Role.objects.create(
        name="Agent runner",
        organisation=organisation,
        permissions={
            "permissions": {
                "Agents": ["create", "read", "update"],
            },
            "agent_permissions": {
                "AgentWorkflows": ["create", "read", "update", "delete"],
                "AgentSessions": ["create", "read", "delete"],
            }
        },
    )
    user = CustomUser.objects.create_user(
        username="agent-runtime-user",
        email="agent-runtime@example.com",
    )
    member = OrganisationMember.objects.create(
        user=user,
        organisation=organisation,
        role=role,
    )
    agent, workflow = create_agent_with_default_workflow(
        organisation=organisation,
        name="Runtime agent",
        harness_type=Agent.OTHER,
        created_by=member,
    )
    return member, agent, workflow


def _generation(workflow):
    return AgentWorkflow.objects.get(pk=workflow.pk).config_generation


@pytest.mark.django_db
def test_a_new_workflow_starts_at_generation_one(principal):
    _, _, workflow = principal

    assert _generation(workflow) == 1


@pytest.mark.django_db
def test_moving_the_generation_moves_each_named_workflow_once_and_no_other(
    principal, django_assert_max_num_queries
):
    member, agent, workflow = principal
    others = [
        AgentWorkflow.objects.create(
            organisation=agent.organisation,
            agent=agent,
            name=f"Workflow {index}",
            created_by=member,
        )
        for index in range(6)
    ]
    untouched = others.pop()

    with django_assert_max_num_queries(4):
        # A Workflow named twice still moves once.
        move_config_generation([workflow.id, workflow.id, *(w.id for w in others)])

    assert _generation(workflow) == 2
    assert {_generation(other) for other in others} == {2}
    assert _generation(untouched) == 1


@pytest.mark.django_db
def test_moving_the_generation_of_no_workflow_asks_the_database_nothing(
    django_assert_num_queries,
):
    with django_assert_num_queries(0):
        move_config_generation([])


@pytest.mark.django_db
def test_saving_a_workflow_by_field_keeps_a_generation_moved_meanwhile(principal):
    _, _, workflow = principal
    stale = AgentWorkflow.objects.get(pk=workflow.pk)
    move_config_generation([workflow.id])

    stale.name = "Renamed"
    stale.save(update_fields=["name", "updated_at"])

    assert _generation(workflow) == 2


@pytest.mark.parametrize(
    "format_string,prefix,length",
    [
        ("phx_{rand:base64:40}", "phx_", 44),
        ("ghp_{rand:alnum:36}", "ghp_", 40),
        ("phx_{rand:hex:32}", "phx_", 36),
    ],
)
def test_decoy_formats_have_required_shape(format_string, prefix, length):
    value = render_decoy_format(format_string)
    assert value.startswith(prefix)
    assert len(value) == length


@pytest.mark.parametrize(
    "format_string",
    ["static", "{rand:alnum:10}", "{rand:hex:16}", "{rand:alnum:32}{rand:hex:32}"],
)
def test_decoy_formats_reject_missing_or_weak_entropy(format_string):
    with pytest.raises(ValueError):
        render_decoy_format(format_string)
