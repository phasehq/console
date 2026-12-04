"""The scan that finds which environments the stored values of an environment
refer to. A sync runs it over every stored value, so it reads a value in time
linear in its length, whatever the value holds."""

import time

import pytest
from django.utils import timezone

from api.models import App, Environment, Secret
from api.utils.secrets import get_referenced_environment_ids, split_references
from tests.api.agents.app_secrets import (
    lab,  # noqa: F401
    put_secret,
    sse_app,
)


# An opened reference that never closes. Read with a pattern for each kind of
# reference, each of these took on the order of n^3 steps: minutes, not a
# moment.
BUILT_TO_BACKTRACK = [
    "${" + ":" * 5000 + "." * 5000,
    "${" + "a::" * 3000 + "b." * 3000,
]


def _name_ctx(organisation):
    """The lookups `trigger_syncs_for_referencing_envs` builds for the scan."""

    apps_by_name, ambiguous_apps = {}, set()
    for app in App.objects.filter(organisation=organisation, deleted_at=None):
        key = app.name.lower()
        if key in apps_by_name:
            ambiguous_apps.add(key)
        apps_by_name[key] = app.id
    return {
        "apps_by_name": apps_by_name,
        "ambiguous_apps": ambiguous_apps,
        "envs_by_app_name": {
            (str(environment.app_id), environment.name.lower()): str(environment.id)
            for environment in Environment.objects.filter(
                app__organisation=organisation, deleted_at=None
            )
        },
    }


def _scanned(lab, *values):
    """The environments the given values, stored in Development, refer to."""

    for index, value in enumerate(values):
        put_secret(lab.dev, f"SUBJECT_{index}", value)
    return get_referenced_environment_ids(lab.dev.id, _name_ctx(lab.organisation))


@pytest.fixture
def world(lab):
    lab.billing, [lab.billing_prod] = sse_app(lab, name="billing", environments=["Production"])
    return lab


@pytest.mark.parametrize("value", BUILT_TO_BACKTRACK)
def test_reading_a_value_built_to_backtrack_takes_no_time(value):
    started = time.perf_counter()
    found = split_references(value + " ${Staging.SHARED}")

    assert time.perf_counter() - started < 1
    assert found == ([], ["Staging"], False)


@pytest.mark.django_db
def test_the_scan_of_stored_values_built_to_backtrack_takes_no_time(world):
    for index, value in enumerate(BUILT_TO_BACKTRACK):
        put_secret(world.dev, f"BUILT_{index}", value)
    put_secret(world.dev, "AFTER", "${Staging.SHARED}")
    name_ctx = _name_ctx(world.organisation)

    started = time.perf_counter()
    found = get_referenced_environment_ids(world.dev.id, name_ctx)

    assert time.perf_counter() - started < 1
    assert found == {str(world.staging.id)}


@pytest.mark.django_db
def test_the_scan_finds_each_environment_a_stored_value_refers_to(world):
    found = _scanned(
        world,
        "plain text",
        "${LOCAL}",
        "postgres://${Staging.USER}:${staging./db/PASSWORD}@host",
        "${LOCAL}-${BILLING::production.TOKEN}",
    )

    assert found == {str(world.staging.id), str(world.billing_prod.id)}


@pytest.mark.django_db
def test_a_local_reference_beside_a_dotted_one_names_only_the_dotted_one(world):
    assert _scanned(world, "${LOCAL}+${Production.KEY}") == {str(world.prod.id)}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "value",
    [
        "${{Staging.KEY}}",
        "${Nowhere.KEY}",
        "${ghost::Production.KEY}",
        "${billing::Nowhere.KEY}",
        "${Staging.}",
        "${.KEY}",
        "${billing::Production}",
        "${Staging.KEY",
        "$${Staging",
    ],
)
def test_text_that_names_no_environment_refers_to_none(world, value):
    assert _scanned(world, value) == set()


@pytest.mark.django_db
def test_an_app_name_two_apps_share_refers_to_none(world):
    sse_app(world, name="Billing", environments=["Production"])

    found = _scanned(world, "${billing::Production.TOKEN} ${Staging.SHARED}")

    assert found == {str(world.staging.id)}


@pytest.mark.django_db
def test_a_deleted_secret_refers_to_nothing(world):
    deleted = put_secret(world.dev, "GONE", "${Production.KEY}")
    Secret.objects.filter(pk=deleted.pk).update(deleted_at=timezone.now())

    assert _scanned(world, "${Staging.SHARED}") == {str(world.staging.id)}
