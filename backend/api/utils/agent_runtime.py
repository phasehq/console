"""What the Agent runtime shares with the rest of the Console: the Workflow's
config generation, and decoys."""

import base64
import math
import re
import secrets
import string
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import F

from api.models import AgentDecoy, AgentWorkflow, AgentWorkflowGrant


# Proxies call every few seconds; last-seen times only need this precision.
AGENT_ACTIVITY_RESOLUTION = timedelta(minutes=1)
_DECOY_PATTERN = re.compile(r"\{rand:(base64|alnum|hex):(\d+)\}")
_CHARSETS = {
    "alnum": string.ascii_letters + string.digits,
    "hex": string.hexdigits.lower()[:16],
}


def move_config_generation(workflow_ids):
    """Move these Workflows' config generation on.

    Called by every change to what a Workflow's runtime config holds or to who
    may fetch it: a config being built while it runs is not sent, and a client
    sees that it has to apply what it fetches next. The runtime locks a
    Workflow before its token and grant, so call this before taking either
    lock, or once the transaction that holds them has committed.
    """

    ids = {str(workflow_id) for workflow_id in workflow_ids}
    if not ids:
        return
    with transaction.atomic():
        # Lock in key order so concurrent changes can't deadlock.
        locked = list(
            AgentWorkflow.objects.select_for_update()
            .filter(id__in=ids)
            .order_by("id")
            .values_list("id", flat=True)
        )
        AgentWorkflow.objects.filter(id__in=locked).update(
            config_generation=F("config_generation") + 1
        )


def connection_workflow_ids(connection_ids):
    """Every Workflow granted one of these Connections."""

    return list(
        AgentWorkflowGrant.objects.active()
        .filter(connection_id__in=list(connection_ids))
        .values_list("workflow_id", flat=True)
        .distinct()
    )


def _random_fragment(kind, length):
    if kind == "base64":
        size = math.ceil(length * 3 / 4)
        return base64.b64encode(secrets.token_bytes(size)).decode("ascii")[:length]
    charset = _CHARSETS[kind]
    return "".join(secrets.choice(charset) for _ in range(length))


def render_decoy_format(format_string):
    """Render exactly one constrained random placeholder with >=128-bit entropy."""
    if format_string == "{aws_access_key_id}":
        # AWS access-key IDs have a fixed 20-character public identifier shape.
        # This is a correlation decoy, not an authentication capability.
        alphabet = string.ascii_uppercase + string.digits
        return "AKIA" + "".join(secrets.choice(alphabet) for _ in range(16))
    matches = list(_DECOY_PATTERN.finditer(format_string or ""))
    if len(matches) != 1:
        raise ValueError("Decoy format must contain exactly one {rand:kind:length}")
    match = matches[0]
    kind, length_text = match.groups()
    length = int(length_text)
    alphabet_size = 64 if kind == "base64" else len(_CHARSETS[kind])
    if length * math.log2(alphabet_size) < 128:
        raise ValueError("Decoy format must carry at least 128 bits of entropy")
    fragment = _random_fragment(kind, length)
    return format_string[: match.start()] + fragment + format_string[match.end() :]


def create_decoy(*, authentication, grant, field_name, kind, format_string):
    """Mint a grant's decoy for one field, unique among all decoys."""

    for _ in range(8):
        value = render_decoy_format(format_string)
        try:
            # Keep a collision rollback inside its own savepoint so callers can
            # safely invoke this helper from inside a transaction.
            with transaction.atomic():
                return AgentDecoy.objects.create(
                    organisation=grant.organisation,
                    agent=grant.workflow.agent,
                    authentication=authentication,
                    grant=grant,
                    kind=kind,
                    field_name=field_name,
                    decoy_value=value,
                )
        except IntegrityError:
            # Another call may have made this grant's decoy for the field
            # first: that one is the grant's. Otherwise the random value
            # collided with another decoy, and a fresh one is safe to try.
            existing = AgentDecoy.objects.filter(
                grant=grant, field_name=field_name
            ).first()
            if existing is not None:
                return existing
            continue
    raise RuntimeError("Unable to mint a unique Agent decoy")
