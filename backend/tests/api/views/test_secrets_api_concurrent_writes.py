"""Two batches sent to the public secrets API at the same time, that change the
same secrets or create the same new folders in opposite order, are both
written: the second waits for the first. A read during a batch does not wait.

Each call runs in its own thread and database connection. A batch stops after
its first write until the other call has written too, ended or waits on a lock.
"""

import threading
import time

import pytest
from django.db import connection as db_connection
from django.db import connections
from rest_framework.test import APIClient

from api.models import Environment, Secret, SecretEvent
from api.utils.crypto import decrypt_asymmetric
from api.utils.secrets import get_environment_keys
from tests.api.agents.app_secrets import lab, put_secret, secrets_url  # noqa: F401


def _member_client(lab):
    client = APIClient()
    client.force_authenticate(
        user=lab.approver.user,
        token={
            "auth_type": "User",
            "org_member": lab.approver,
            "service_account": None,
            "service_account_token": None,
            "agent": None,
            "agent_token": None,
            "workflow": None,
            "organisation": lab.organisation,
            "environment": Environment.objects.get(pk=lab.dev.pk),
            "app": lab.app,
        },
    )
    return client


class _Batch(threading.Thread):
    """One call in its own connection, with its backend id known before it
    sends, so the other call can see when it waits on a lock."""

    def __init__(self, lab, method, secrets=None):
        super().__init__(daemon=True)
        client = _member_client(lab)
        url = secrets_url(lab.app, "Development")
        body = {} if secrets is None else {"data": {"secrets": secrets}, "format": "json"}
        self.send = lambda: getattr(client, method)(url, **body)
        self.other = None
        self.backend = None
        self.wrote = threading.Event()
        self.other_waited = False
        self.response = None
        self.outcome = None

    def run(self):
        try:
            with db_connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                self.backend = cursor.fetchone()[0]
            self.response = self.send()
            self.outcome = self.response.status_code
        except Exception as exc:  # noqa: BLE001 - kept for the assertion
            self.outcome = f"failed: {exc!r}"
        finally:
            self.wrote.set()
            connections.close_all()


def _until_written_or_waiting(batch, timeout=15):
    deadline = time.monotonic() + timeout
    while not batch.wrote.is_set() and time.monotonic() < deadline:
        if batch.backend is not None:
            with db_connection.cursor() as cursor:
                cursor.execute(
                    "SELECT 1 FROM pg_locks WHERE pid = %s AND NOT granted",
                    [batch.backend],
                )
                if cursor.fetchone():
                    return True
        time.sleep(0.02)
    return False


def _hold_each_after_its_first_write(monkeypatch):
    real_save = Secret.save

    def save(self, *args, **kwargs):
        real_save(self, *args, **kwargs)
        batch = threading.current_thread()
        if isinstance(batch, _Batch) and not batch.wrote.is_set():
            batch.wrote.set()
            batch.other_waited = _until_written_or_waiting(batch.other)

    monkeypatch.setattr(Secret, "save", save)


def _side_by_side(first, second):
    first.other, second.other = second, first
    first.start()
    assert first.wrote.wait(15), first.outcome
    second.start()
    first.join(30)
    second.join(30)
    return first.outcome, second.outcome


def _stored(environment):
    public_key, private_key = get_environment_keys(environment.id)
    return {
        decrypt_asymmetric(secret.key, private_key, public_key): (
            secret.path,
            secret.folder.name if secret.folder else None,
            decrypt_asymmetric(secret.value, private_key, public_key),
        )
        for secret in Secret.objects.filter(environment=environment).select_related(
            "folder"
        )
    }


@pytest.mark.django_db(transaction=True)
def test_two_updates_of_the_same_secrets_in_opposite_order_are_both_written(
    lab, monkeypatch
):
    one = put_secret(lab.dev, "ONE", "one")
    two = put_secret(lab.dev, "TWO", "two")
    _hold_each_after_its_first_write(monkeypatch)
    first = _Batch(
        lab,
        "put",
        [
            {"id": str(one.id), "value": "first-one"},
            {"id": str(two.id), "value": "first-two"},
        ],
    )
    second = _Batch(
        lab,
        "put",
        [
            {"id": str(two.id), "value": "second-two"},
            {"id": str(one.id), "value": "second-one"},
        ],
    )

    assert _side_by_side(first, second) == (200, 200)
    assert first.other_waited
    # The second batch waited for the first, so its values are the ones kept.
    assert _stored(lab.dev) == {
        "ONE": ("/", None, "second-one"),
        "TWO": ("/", None, "second-two"),
    }


@pytest.mark.django_db(transaction=True)
def test_a_read_during_an_update_batch_does_not_wait_for_it(lab, monkeypatch):
    one = put_secret(lab.dev, "ONE", "one")
    two = put_secret(lab.dev, "TWO", "two")
    _hold_each_after_its_first_write(monkeypatch)
    update = _Batch(
        lab,
        "put",
        [
            {"id": str(one.id), "value": "new-one"},
            {"id": str(two.id), "value": "new-two"},
        ],
    )
    read = _Batch(lab, "get")

    assert _side_by_side(update, read) == (200, 200)
    assert not update.other_waited
    # Read, and its read events logged, while the update held both secrets.
    assert {item["key"]: item["value"] for item in read.response.json()} == {
        "ONE": "one",
        "TWO": "two",
    }
    assert SecretEvent.objects.filter(event_type=SecretEvent.READ).count() == 2


@pytest.mark.django_db(transaction=True)
def test_two_creates_in_the_same_new_folders_in_opposite_order_are_both_written(
    lab, monkeypatch
):
    _hold_each_after_its_first_write(monkeypatch)
    first = _Batch(
        lab,
        "post",
        [
            {"key": "FIRST_ALPHA", "value": "1", "path": "/alpha"},
            {"key": "FIRST_BETA", "value": "2", "path": "/beta"},
        ],
    )
    second = _Batch(
        lab,
        "post",
        [
            {"key": "SECOND_BETA", "value": "3", "path": "/beta"},
            {"key": "SECOND_ALPHA", "value": "4", "path": "/alpha"},
        ],
    )

    assert _side_by_side(first, second) == (200, 200)
    assert first.other_waited
    assert _stored(lab.dev) == {
        "FIRST_ALPHA": ("/alpha", "alpha", "1"),
        "FIRST_BETA": ("/beta", "beta", "2"),
        "SECOND_BETA": ("/beta", "beta", "3"),
        "SECOND_ALPHA": ("/alpha", "alpha", "4"),
    }
    assert sorted(
        lab.dev.secretfolder_set.values_list("path", "name")
    ) == [("/", "alpha"), ("/", "beta")]
