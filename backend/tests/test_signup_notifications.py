"""The Slack message for a new sign-up is sent from the worker, so a sign-up
request makes no outbound call (it would take longer than one for an email
that is already registered)."""

from unittest.mock import MagicMock, patch

from api import signals
from backend.api.notifier import notify_slack


def _user():
    user = MagicMock(full_name="Alice", username="alice", email="alice@example.com")
    user.socialaccount_set.first.return_value = None
    return user


def test_cloud_queues_the_slack_message():
    with patch.object(signals, "CLOUD_HOSTED", True), patch.object(
        signals, "django_rq"
    ) as rq, patch("backend.api.notifier.requests") as requests:
        signals.notify_new_user_signup(request=None, user=_user())
    rq.get_queue.assert_called_once_with("default")
    rq.get_queue.return_value.enqueue.assert_called_once_with(
        notify_slack, "New user signup: Alice - alice@example.com"
    )
    requests.request.assert_not_called()


def test_self_hosted_sends_nothing():
    with patch.object(signals, "CLOUD_HOSTED", False), patch.object(
        signals, "django_rq"
    ) as rq:
        signals.notify_new_user_signup(request=None, user=_user())
    rq.get_queue.assert_not_called()
