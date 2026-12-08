from api.emails import (
    send_email_verification,
    send_existing_account_notice,
    send_invite_email,
    send_rotation_unhealthy_email,
    send_scim_provisioned_email,
)
import django_rq


def send_invite_email_job(invite):
    queue = django_rq.get_queue("default")

    queue.enqueue(send_invite_email, invite)


def send_scim_provisioned_email_job(scim_user):
    queue = django_rq.get_queue("default")

    queue.enqueue(send_scim_provisioned_email, scim_user)


def send_rotation_unhealthy_email_job(rotating_secret_id):
    """Enqueue an unhealthy-rotation notification. Takes the ID (not the
    instance) so the worker re-fetches fresh state and resolves recipients
    at delivery time — role / membership / health may have changed between
    enqueue and run."""
    queue = django_rq.get_queue("default")
    queue.enqueue(send_rotation_unhealthy_email, rotating_secret_id)


def send_email_verification_job(email, verify_url):
    django_rq.get_queue("default").enqueue(send_email_verification, email, verify_url)


def send_existing_account_notice_job(email, login_url):
    django_rq.get_queue("default").enqueue(
        send_existing_account_notice, email, login_url
    )


def send_new_verification_link_job(user_id):
    """Takes the ID so the worker sees the user as they are when it runs."""
    from api.views.auth_password import send_new_verification_link

    django_rq.get_queue("default").enqueue(send_new_verification_link, user_id)
