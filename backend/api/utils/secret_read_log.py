"""Secret reads, logged as one event per fetch. The ids and versions a fetch
returned are stored once per environment and day in `api_secretreadset`."""

import hashlib
import logging
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from api.models import App, Environment, Organisation, SecretEvent, SecretReadEvent
from api.utils.audit_logging import log_secret_events_bulk
from api.utils.partitions import (
    RETENTION_CLASSES,
    SECRET_READ_EVENTS,
    SECRET_READ_SETS,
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

EVENTS_TABLE = SECRET_READ_EVENTS.name
SETS_TABLE = SECRET_READ_SETS.name

DELETE_BATCH_SIZE = 10_000
# Keys looked up per statement in read_sets
READ_SETS_CHUNK = 200
# How long a window whose leaf could not be created is left alone
CREATE_RETRY_SECONDS = 300
FAILURE_LOG_SECONDS = 60

# Primary keys of the sets this process has already stored
_STORED_SETS_MAX = 20_000
_stored_sets = OrderedDict()
# (retention class, window start) -> time.monotonic() of a failed creation
_create_failed = {}
_failure_logged_at = None


def _plan_sql():
    # KEY SHARE, as a foreign key check takes: a purge of the environment
    # waits for this write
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
    try:
        return str(uuid.UUID(str(value))) == str(value)
    except ValueError:
        return False


def read_set(secrets):
    """(sorted secret ids, their versions, digest of the pairs)"""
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
    secret_ids, versions, digest = read_set(secrets)
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(_plan_sql(), [environment_id])
            row = cursor.fetchone()
            if row is None:
                raise Environment.DoesNotExist(environment_id)
            retention_class = written["retention_class"] = row[0]
            key = (environment_id, digest, utc_date(now), retention_class)
            if key not in _stored_sets:
                cursor.execute(_INSERT_SET, [*key, secret_ids, versions])
                # Once the outermost transaction commits, not before
                transaction.on_commit(lambda: _remember(key))
        SecretReadEvent.objects.create(
            environment_id=environment_id,
            digest=digest,
            secret_count=len(secret_ids),
            timestamp=now,
            retention_class=retention_class,
            **actor,
        )


def _log_fetch(environment_id, secrets, actor, now):
    written = {}
    try:
        _write(environment_id, secrets, actor, now, written)
        return
    except IntegrityError as error:
        if connection.in_atomic_block or not is_missing_partition(
            error, SECRET_READ_TABLES
        ):
            raise

        missing = error

    retention_class = written["retention_class"]
    start, end = window_of(retention_class, now)
    failed_at = _create_failed.get((retention_class, start))
    if failed_at is not None and time.monotonic() - failed_at < CREATE_RETRY_SECONDS:
        raise missing
    try:
        created = ensure_leaves(SECRET_READ_TABLES, retention_class, start, end)
    except Exception:
        _create_failed[(retention_class, start)] = time.monotonic()
        raise
    logger.warning(
        "No %s partition for %s; created %s", retention_class, start, created
    )
    _write(environment_id, secrets, actor, now, written)


def _log_failure(environment_id):
    """Log the exception being handled, at most once a minute: a failure
    that persists would otherwise log a traceback per fetch."""
    global _failure_logged_at
    now = time.monotonic()
    if _failure_logged_at is None or now - _failure_logged_at >= FAILURE_LOG_SECONDS:
        _failure_logged_at = now
        logger.exception(
            "Could not write the read log for environment %s; "
            "logging reads per secret",
            environment_id,
        )


def log_secret_read(
    secrets,
    user=None,
    service_account_token=None,
    ip_address=None,
    user_agent=None,
):
    """Log one read event per environment the secrets belong to. Logs one
    SecretEvent per secret instead if SECRET_READ_LOG_PARTITIONING is off,
    or if the read log can't be written."""
    secrets = list(secrets)
    if not secrets:
        return

    def log_per_secret(some):
        log_secret_events_bulk(
            some, SecretEvent.READ, user, service_account_token, ip_address, user_agent
        )

    if not settings.SECRET_READ_LOG_PARTITIONING:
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
    now = timezone.now()

    by_environment = {}
    for secret in secrets:
        by_environment.setdefault(str(secret.environment_id), []).append(secret)

    for environment_id, fetched in by_environment.items():
        # The set stores ids as uuid
        if not all(_is_canonical_uuid(secret.id) for secret in fetched):
            log_per_secret(fetched)
            continue
        try:
            _log_fetch(environment_id, fetched, actor, now)
        except Exception:
            _log_failure(environment_id)
            log_per_secret(fetched)


EVENT_REF_PREFIX = "re"


def event_ref(event):
    """The event's id on the logs page and in log streams. Carries the
    timestamp, which the primary key lookup needs."""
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
    except (OSError, OverflowError, TypeError, ValueError):
        return None


def page_after(before, before_id):
    """Filters for the (SecretEvent, SecretReadEvent) rows that follow the
    entry with that timestamp and id in the logs list. The list is ordered
    newest first; at one instant, fetches come before secret events, and
    each kind is ordered by id, descending."""
    older = Q(timestamp__lt=before)
    not_newer = Q(timestamp__lte=before)
    ref = parse_event_ref(before_id)
    if ref is not None:
        same_instant = Q(timestamp=before, id__lt=ref[1])
        return not_newer, (older | same_instant) & not_newer
    if before_id:
        same_instant = Q(timestamp=before, id__lt=before_id)
        return (older | same_instant) & not_newer, older
    return older, older


def set_key(event):
    """The primary key of the set an event points at."""
    return (
        event.environment_id,
        bytes(event.digest),
        utc_date(event.timestamp),
        event.retention_class,
    )


def read_sets(events):
    """{set_key(event): (secret ids, versions)} for the events' sets."""
    by_partition = {}
    for environment_id, digest, bucket, retention_class in {
        set_key(event) for event in events
    }:
        by_partition.setdefault((retention_class, bucket), []).append(
            (environment_id, digest)
        )

    found = {}
    with connection.cursor() as cursor:
        # A statement per partition, in chunks: one statement for every key
        # would probe each key in each partition
        for (retention_class, bucket), pairs in by_partition.items():
            for start in range(0, len(pairs), READ_SETS_CHUNK):
                cursor.execute(
                    "SELECT environment_id, digest, secret_ids::text[], versions "
                    f"FROM {SETS_TABLE} WHERE retention_class = %s AND bucket = %s "
                    "AND (environment_id, digest) IN %s",
                    [
                        retention_class,
                        bucket,
                        tuple(pairs[start : start + READ_SETS_CHUNK]),
                    ],
                )
                for environment_id, digest, ids, versions in cursor.fetchall():
                    key = (environment_id, bytes(digest), bucket, retention_class)
                    found[key] = (ids, versions)
    return found


def delete_environment_read_logs(
    environment_id,
    *,
    before=None,
    batch_size=DELETE_BATCH_SIZE,
    sleep_ms=0,
    deadline=None,
):
    """Delete an environment's read events, oldest first in batches, then
    its sets. With `before`, only what is older than that time. Stops once
    `deadline` (a `time.monotonic()` value) has passed. Returns
    `(events deleted, finished)`."""
    older = ' AND "timestamp" < %s' if before is not None else ""
    bound = [before] if before is not None else []
    deleted = 0
    while True:
        if deadline is not None and time.monotonic() >= deadline:
            return deleted, False
        with connection.cursor() as cursor:
            # Bounded by the batch's last timestamp, so the delete prunes to
            # the leaves it touches
            cursor.execute(
                f'SELECT "timestamp" FROM {EVENTS_TABLE} '
                f"WHERE environment_id = %s{older} "
                'ORDER BY "timestamp" OFFSET %s LIMIT 1',
                [environment_id, *bound, batch_size - 1],
            )
            last = cursor.fetchone()
            if last is None:
                cursor.execute(
                    f"DELETE FROM {EVENTS_TABLE} WHERE environment_id = %s{older}",
                    [environment_id, *bound],
                )
                deleted += cursor.rowcount
                break
            cursor.execute(
                f"DELETE FROM {EVENTS_TABLE} "
                'WHERE environment_id = %s AND "timestamp" <= %s',
                [environment_id, last[0]],
            )
            deleted += cursor.rowcount
        if sleep_ms:
            time.sleep(sleep_ms / 1000.0)

    with connection.cursor() as cursor:
        # The day `before` falls in keeps its sets: later events use them
        cursor.execute(
            f"DELETE FROM {SETS_TABLE} WHERE environment_id = %s"
            + (" AND bucket < %s" if before is not None else ""),
            [environment_id, *([utc_date(before)] if before is not None else [])],
        )
    return deleted, True


def keeps_longer(plan, retention_class, retain_days):
    """Whether `plan` keeps reads longer than `retention_class`. In
    `retain_days`, None or a missing class is forever."""
    if plan not in RETENTION_CLASSES or plan == retention_class:
        return False
    kept = retain_days.get(retention_class)
    if kept is None:
        return False
    longer = retain_days.get(plan)
    return longer is None or longer > kept


def upgraded_reads(leaf, retain_days):
    """Reads in an event leaf whose organisation is now on a plan that keeps
    them longer: {plan: {environment id: rows}}."""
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
    """Move the reads `upgraded_reads` found into their organisation's
    current plan's partitions. Returns the number of events moved."""
    now = now or timezone.now()
    events, sets = SECRET_READ_TABLES
    moved = 0
    for plan, environments in upgraded.items():
        environment_ids = list(environments)
        last_day = leaf.end - timedelta(days=1)
        for start, end in windows_between(plan, leaf.start, last_day):
            target = Leaf(events, plan, events.leaf_name(plan, start), start, end)
            if is_expired(target, now, retain_days):
                continue
            ensure_leaves(SECRET_READ_TABLES, plan, start, end)
            first, after = max(start, leaf.start), min(end, leaf.end)
            with transaction.atomic():
                with connection.cursor() as cursor:
                    # Sets before the events that point at them
                    cursor.execute(
                        f"INSERT INTO {SETS_TABLE} (environment_id, digest, "
                        "bucket, retention_class, secret_ids, versions) "
                        "SELECT environment_id, digest, bucket, %s, secret_ids, "
                        f"versions FROM {SETS_TABLE} WHERE retention_class = %s "
                        "AND bucket >= %s AND bucket < %s "
                        "AND environment_id = ANY(%s) ON CONFLICT DO NOTHING",
                        [plan, leaf.retention_class, first, after, environment_ids],
                    )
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
