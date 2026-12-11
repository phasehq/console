"""Reads of secrets, logged one row per fetch.

A fetch writes one `SecretReadEvent` per environment it touched. The secrets
it returned are not copied onto that row: their ids and versions go to
`api_secretreadset` once per environment and UTC day, under a digest of the
list, and every fetch that returned the same list points at that one row.

Both tables are partitioned by retention class and time with the same
bounds (see `api.utils.partitions`), so a window's events and sets expire
together when their leaves are dropped.

Create, update and delete events are not logged here. They are a secret's
history and stay in `SecretEvent`.
"""

import hashlib
import logging
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from api.models import App, Environment, Organisation, SecretEvent, SecretReadEvent
from api.utils.audit_logging import log_secret_events_bulk
from api.utils.partitions import (
    RETENTION_CLASSES,
    SECRET_READ_TABLES,
    Leaf,
    ensure_leaves,
    is_expired,
    is_missing_partition,
    utc_date,
    window_of,
    windows_between,
)

logger = logging.getLogger(__name__)

EVENTS_TABLE = "api_secretreadevent"
SETS_TABLE = "api_secretreadset"

DELETE_BATCH_SIZE = 10_000

# The sets this process has stored, so a client fetching the same list over
# and over costs one insert per fetch and not two. Keyed by the set's primary
# key, added only once its transaction has committed.
_STORED_SETS_MAX = 20_000
_stored_sets = OrderedDict()


def _plan_sql():
    # KEY SHARE on the environment, as a foreign key check would take: a
    # purge locks the environment before its final delete, so it waits for
    # this write, and this write finds no row once the purge has committed.
    return (
        f"SELECT o.plan FROM {Environment._meta.db_table} e "
        f"JOIN {App._meta.db_table} a ON a.id = e.app_id "
        f"JOIN {Organisation._meta.db_table} o ON o.id = a.organisation_id "
        "WHERE e.id = %s FOR KEY SHARE OF e"
    )


_INSERT_SET = (
    f"INSERT INTO {SETS_TABLE} "
    "(environment_id, digest, bucket, retention_class, secret_ids, versions) "
    "VALUES (%s, %s, %s, %s, %s::uuid[], %s::integer[]) "
    "ON CONFLICT DO NOTHING"
)


def _is_canonical_uuid(value):
    # An object just created holds its id as a UUID; one loaded, as text
    try:
        return str(uuid.UUID(str(value))) == str(value)
    except ValueError:
        return False


def read_set(secrets):
    """What a fetch returned, as stored: the secret ids sorted, the version
    of each in the same order, and the digest that identifies the list. A
    secret sent twice counts once."""
    pairs = sorted({str(secret.id): secret.version for secret in secrets}.items())
    text = "\n".join(f"{secret_id}:{version}" for secret_id, version in pairs)
    return (
        [secret_id for secret_id, _ in pairs],
        [version for _, version in pairs],
        hashlib.sha256(text.encode()).digest(),
    )


def _remember(key):
    _stored_sets[key] = True
    _stored_sets.move_to_end(key)
    while len(_stored_sets) > _STORED_SETS_MAX:
        _stored_sets.popitem(last=False)


def _write(environment_id, secrets, actor, now, written):
    """Store the set, unless stored already, and the event, together. Fills
    `written` with the retention class as soon as it is known, so a caller
    whose write failed for want of a partition knows which to create."""
    secret_ids, versions, digest = read_set(secrets)
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(_plan_sql(), [environment_id])
            row = cursor.fetchone()
            if row is None:
                # The environment was deleted while the request ran
                return
            retention_class = written["retention_class"] = row[0]
            key = (environment_id, digest, utc_date(now), retention_class)
            if key not in _stored_sets:
                cursor.execute(_INSERT_SET, [*key, secret_ids, versions])
        SecretReadEvent.objects.create(
            environment_id=environment_id,
            digest=digest,
            secret_count=len(secret_ids),
            timestamp=now,
            retention_class=retention_class,
            **actor,
        )
    # Only now: a rolled-back insert must not be remembered as stored
    _remember(key)


def _log_fetch(environment_id, secrets, actor, now):
    written = {}
    try:
        _write(environment_id, secrets, actor, now, written)
        return
    except IntegrityError as error:
        # Inside a caller's transaction the new leaf would hold its locks
        # until that transaction ends, so leave it to the fallback.
        if connection.in_atomic_block or not is_missing_partition(
            error, SECRET_READ_TABLES
        ):
            raise

    # The worker creates leaves ahead of time; this is for when it hasn't.
    retention_class = written["retention_class"]
    start, end = window_of(retention_class, now)
    created = ensure_leaves(SECRET_READ_TABLES, retention_class, start, end)
    logger.warning(
        "No %s partition for %s; created %s", retention_class, start, created
    )
    _write(environment_id, secrets, actor, now, written)


def log_secret_read(
    secrets,
    user=None,
    service_account_token=None,
    ip_address=None,
    user_agent=None,
):
    """Record that `secrets` were returned to the caller: one event per
    environment they belong to.

    If the read log can't be written, the read is logged as it was before,
    one `SecretEvent` per secret. If that fails too it raises, and the
    request with it: a read is never served unlogged.
    """
    secrets = list(secrets)
    if not secrets:
        return

    def log_per_secret(some):
        log_secret_events_bulk(
            some, SecretEvent.READ, user, service_account_token, ip_address, user_agent
        )

    if not settings.SECRET_READ_LOG_ENABLED:
        log_per_secret(secrets)
        return

    token = service_account_token
    actor = {
        "user_id": str(user.id) if user is not None else None,
        "service_account_id": (
            str(token.service_account_id) if token is not None else None
        ),
        "service_account_token_id": str(token.id) if token is not None else None,
        "ip_address": ip_address,
        "user_agent": user_agent,
    }
    # One timestamp for the whole request
    now = timezone.now()

    by_environment = {}
    for secret in secrets:
        by_environment.setdefault(str(secret.environment_id), []).append(secret)

    for environment_id, fetched in by_environment.items():
        # The set stores ids as uuid. Every id the server generates is one.
        if not all(_is_canonical_uuid(secret.id) for secret in fetched):
            log_per_secret(fetched)
            continue
        try:
            _log_fetch(environment_id, fetched, actor, now)
        except Exception:
            logger.exception(
                "Could not write the read log for environment %s; "
                "logging the read per secret",
                environment_id,
            )
            log_per_secret(fetched)


EVENT_REF_PREFIX = "re"


def event_ref(event):
    """The id an event is known by outside the database: on the logs page
    and in log streams. It carries the timestamp because the row is found
    again through its primary key (environment, timestamp, id); `id` alone
    would search every partition."""
    microseconds = (
        int(event.timestamp.timestamp()) * 1_000_000 + event.timestamp.microsecond
    )
    return f"{EVENT_REF_PREFIX}-{microseconds}-{event.id}"


def parse_event_ref(ref):
    """The (timestamp, row id) an `event_ref` stands for, or None."""
    try:
        prefix, microseconds, row_id = str(ref).split("-")
        if prefix != EVENT_REF_PREFIX:
            return None
        seconds, microsecond = divmod(int(microseconds), 1_000_000)
        moment = datetime.fromtimestamp(seconds, tz=dt_timezone.utc)
        return moment.replace(microsecond=microsecond), int(row_id)
    except (OverflowError, TypeError, ValueError):
        return None


def set_key(event):
    """The primary key of the set an event points at."""
    return (
        event.environment_id,
        bytes(event.digest),
        utc_date(event.timestamp),
        event.retention_class,
    )


def read_sets(events):
    """The secrets each event's fetch returned: {set_key(event): (secret ids,
    versions)}. An event whose set is gone has no entry."""
    keys = list({set_key(event) for event in events})
    if not keys:
        return {}
    one = "(environment_id = %s AND digest = %s AND bucket = %s AND retention_class = %s)"
    with connection.cursor() as cursor:
        # Spelled out per key, so each prunes to its own partition
        cursor.execute(
            "SELECT environment_id, digest, bucket, retention_class, "
            f"secret_ids::text[], versions FROM {SETS_TABLE} WHERE "
            + " OR ".join([one] * len(keys)),
            [value for key in keys for value in key],
        )
        return {
            (environment_id, bytes(digest), bucket, retention_class): (ids, versions)
            for environment_id, digest, bucket, retention_class, ids, versions in cursor.fetchall()
        }


def delete_environment_read_logs(
    environment_id, *, batch_size=DELETE_BATCH_SIZE, sleep_ms=0, deadline=None
):
    """Delete an environment's read events and sets, events first, in short
    transactions. Stops before the next batch once `deadline` (a
    `time.monotonic()` value) has passed. Returns True when none are left."""
    while True:
        if deadline is not None and time.monotonic() >= deadline:
            return False
        with connection.cursor() as cursor:
            # By primary key, oldest first
            cursor.execute(
                f"DELETE FROM {EVENTS_TABLE} e USING ("
                f'  SELECT "timestamp", id, retention_class FROM {EVENTS_TABLE} '
                f'  WHERE environment_id = %s ORDER BY "timestamp" LIMIT %s'
                ") batch WHERE e.environment_id = %s "
                'AND e."timestamp" = batch."timestamp" AND e.id = batch.id '
                "AND e.retention_class = batch.retention_class",
                [environment_id, batch_size, environment_id],
            )
            deleted = cursor.rowcount
        if deleted < batch_size:
            break
        if sleep_ms:
            time.sleep(sleep_ms / 1000.0)

    with connection.cursor() as cursor:
        # A set per distinct list and day: few rows next to the events
        cursor.execute(
            f"DELETE FROM {SETS_TABLE} WHERE environment_id = %s", [environment_id]
        )
    return True


def keeps_longer(plan, retention_class, retain_days):
    """Whether `plan` keeps reads longer than `retention_class` does.
    `retain_days` maps a class to its days; None, or no entry, is forever."""
    if plan not in RETENTION_CLASSES or plan == retention_class:
        return False
    kept = retain_days.get(retention_class)
    if kept is None:
        return False
    longer = retain_days.get(plan)
    return longer is None or longer > kept


def upgraded_reads(leaf, retain_days):
    """The reads in an event leaf whose organisation has since moved to a
    plan that keeps them longer: {plan: {environment id: rows}}. A row keeps
    the class it was written under, so without `rescue_upgraded_reads` these
    would go when the leaf is dropped."""
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT o.plan, e.environment_id, count(*) "
            f"FROM {connection.ops.quote_name(leaf.name)} e "
            f"JOIN {Environment._meta.db_table} env ON env.id = e.environment_id "
            f"JOIN {App._meta.db_table} a ON a.id = env.app_id "
            f"JOIN {Organisation._meta.db_table} o ON o.id = a.organisation_id "
            "WHERE o.plan <> %s GROUP BY o.plan, e.environment_id",
            [leaf.retention_class],
        )
        found = {}
        for plan, environment_id, rows in cursor.fetchall():
            if keeps_longer(plan, leaf.retention_class, retain_days):
                found.setdefault(plan, {})[environment_id] = rows
        return found


def rescue_upgraded_reads(leaf, upgraded, retain_days, now=None):
    """Move the reads `upgraded_reads` found out of a leaf that is about to
    be dropped, into the partitions of the plan their organisation is on
    now. Returns the number of events moved."""
    now = now or timezone.now()
    events, sets = SECRET_READ_TABLES
    moved = 0
    for plan, environments in upgraded.items():
        environment_ids = list(environments)
        last_day = leaf.end - timedelta(days=1)
        for start, end in windows_between(plan, leaf.start, last_day):
            target = Leaf(events, plan, events.leaf_name(plan, start), start, end)
            if is_expired(target, now, retain_days):
                # Too old for the new plan as well
                continue
            ensure_leaves(SECRET_READ_TABLES, plan, start, end)
            first, after = max(start, leaf.start), min(end, leaf.end)
            with transaction.atomic():
                with connection.cursor() as cursor:
                    # Sets first, so a moved event never lacks its set
                    cursor.execute(
                        f"INSERT INTO {SETS_TABLE} (environment_id, digest, "
                        "bucket, retention_class, secret_ids, versions) "
                        "SELECT environment_id, digest, bucket, %s, secret_ids, "
                        f"versions FROM {SETS_TABLE} WHERE retention_class = %s "
                        "AND bucket >= %s AND bucket < %s "
                        "AND environment_id = ANY(%s) ON CONFLICT DO NOTHING",
                        [plan, leaf.retention_class, first, after, environment_ids],
                    )
                    # Changing the class moves the row to that class's leaf
                    cursor.execute(
                        f"UPDATE {EVENTS_TABLE} SET retention_class = %s "
                        'WHERE retention_class = %s AND "timestamp" >= %s '
                        'AND "timestamp" < %s AND environment_id = ANY(%s)',
                        [
                            plan,
                            leaf.retention_class,
                            events.bound(first),
                            events.bound(after),
                            environment_ids,
                        ],
                    )
                    moved += cursor.rowcount
    return moved
