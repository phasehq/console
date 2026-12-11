"""Time partitions for log tables that are written often and expire by age.

A partitioned table is split twice: by retention class (the organisation's
plan when the row was written), then by time. Rows of one class and one
window share a leaf table, so expiring them is dropping that leaf: no row
deletes, no dead tuples, and the space goes back to the filesystem at once.

Tables of one group get leaves with the same bounds, so what belongs
together expires together.

There is no default partition. With one, a leaf could not be detached
without blocking the table, and a missing leaf would go unnoticed. An
insert that finds no leaf fails with SQLSTATE 23514 instead; see
``is_missing_partition``.

The tables have no foreign keys: with one, attaching a leaf waits for writes
on the referenced table, and dropping one waits for its readers.
"""

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone

from django.conf import settings
from django.db import connections, transaction

logger = logging.getLogger(__name__)

# Organisation plan codes
RETENTION_CLASSES = ("FR", "PR", "EN")

DAY, WEEK, MONTH = "day", "week", "month"

# On cloud a class's window follows how soon its rows expire. Self-hosted
# instances keep everything, so one size serves all three.
CLOUD_WINDOWS = {"FR": DAY, "PR": WEEK, "EN": MONTH}

# Windows created ahead of the current one, so a worker that is down for a
# while does not leave writes without a leaf.
WINDOWS_AHEAD = {DAY: 3, WEEK: 1, MONTH: 1}

# Serialises leaf creation across processes. An arbitrary constant.
CREATE_LOCK_ID = 7441922001
# Held for a whole drop run, so two purges don't interleave.
DROP_LOCK_ID = 7441922002

# Attaching takes a lock that only other partition changes conflict with.
CREATE_LOCK_TIMEOUT = "3s"
# A detach waits for the transactions that were reading the table when it
# began. It blocks nobody meanwhile, so it can wait longer.
DROP_LOCK_TIMEOUT = "30s"

# Postgres: check_violation, which a row with no partition raises
NO_PARTITION = "23514"
# Postgres: invalid_object_definition, raised when a new leaf would overlap one
OVERLAP = "42P17"

_BOUNDS = re.compile(r"FROM \('([^']+)'\) TO \('([^']+)'\)")


@dataclass(frozen=True)
class PartitionedTable:
    name: str
    # The column of the time level
    key: str
    key_is_date: bool = False

    def class_table(self, retention_class):
        return f"{self.name}_{retention_class.lower()}"

    def leaf_name(self, retention_class, start):
        return f"{self.class_table(retention_class)}_{start:%Y%m%d}"

    def bound(self, day):
        """A window edge as a literal. Explicitly UTC: a bare timestamp
        would be read in the session's time zone."""
        if self.key_is_date:
            return day.isoformat()
        return f"{day.isoformat()} 00:00:00+00"


@dataclass(frozen=True)
class Leaf:
    table: PartitionedTable
    retention_class: str
    name: str
    start: date
    end: date
    detach_pending: bool = False

    @property
    def parent(self):
        return self.table.class_table(self.retention_class)

    @property
    def window(self):
        return (self.retention_class, self.start, self.end)


SECRET_READ_EVENTS = PartitionedTable("api_secretreadevent", "timestamp")
SECRET_READ_SETS = PartitionedTable("api_secretreadset", "bucket", key_is_date=True)
SECRET_READ_TABLES = (SECRET_READ_EVENTS, SECRET_READ_SETS)

# Every group the maintenance job keeps leaves for
PARTITIONED_GROUPS = (SECRET_READ_TABLES,)


def window_kind(retention_class):
    if settings.APP_HOST == "cloud":
        return CLOUD_WINDOWS[retention_class]
    return MONTH


def window(kind, day):
    """The [start, end) dates of the window that holds `day`. Windows start
    at midnight UTC; weeks start on Monday."""
    if kind == DAY:
        return day, day + timedelta(days=1)
    if kind == WEEK:
        start = day - timedelta(days=day.weekday())
        return start, start + timedelta(days=7)
    if kind == MONTH:
        start = day.replace(day=1)
        return start, (start + timedelta(days=32)).replace(day=1)
    raise ValueError(f"Unknown window '{kind}'")


def utc_date(instant):
    return instant.astimezone(dt_timezone.utc).date()


def window_of(retention_class, instant):
    return window(window_kind(retention_class), utc_date(instant))


def windows_between(retention_class, first_day, last_day):
    """Each window of the class that holds a day in [first_day, last_day]."""
    kind = window_kind(retention_class)
    found = []
    start, end = window(kind, first_day)
    while start <= last_day:
        found.append((start, end))
        start, end = window(kind, end)
    return found


def class_partition_sql(table, retention_class, quote):
    """The class level: a partition of the root that is itself partitioned by
    time. Runs once, in the migration, while the table is still unused."""
    return (
        f"CREATE TABLE IF NOT EXISTS {quote(table.class_table(retention_class))} "
        f"PARTITION OF {quote(table.name)} "
        f"FOR VALUES IN ('{retention_class}') "
        f"PARTITION BY RANGE ({quote(table.key)})"
    )


def leaf_sql(table, retention_class, start, end, quote):
    """A leaf, in two statements. Created on its own and then attached:
    `CREATE TABLE ... PARTITION OF` would lock the parent against reads and
    writes, where attaching leaves both running."""
    parent = quote(table.class_table(retention_class))
    leaf = quote(table.leaf_name(retention_class, start))
    return [
        f"CREATE TABLE IF NOT EXISTS {leaf} "
        f"(LIKE {parent} INCLUDING DEFAULTS INCLUDING CONSTRAINTS)",
        f"ALTER TABLE {parent} ATTACH PARTITION {leaf} "
        f"FOR VALUES FROM ('{table.bound(start)}') TO ('{table.bound(end)}')",
    ]


def pg_code(error):
    return getattr(getattr(error, "__cause__", None), "pgcode", None)


def is_missing_partition(error, tables):
    """Whether a write failed because its row has no leaf. The same SQLSTATE
    covers every CHECK constraint, so the table has to be one of ours and no
    constraint may be named."""
    cause = getattr(error, "__cause__", None)
    if getattr(cause, "pgcode", None) != NO_PARTITION:
        return False
    diag = getattr(cause, "diag", None)
    if diag is None or getattr(diag, "constraint_name", None):
        return False
    parents = {table.name for table in tables} | {
        table.class_table(retention_class)
        for table in tables
        for retention_class in RETENTION_CLASSES
    }
    return getattr(diag, "table_name", None) in parents


def _attached(cursor, parents):
    cursor.execute(
        "SELECT c.relname FROM pg_inherits i "
        "JOIN pg_class c ON c.oid = i.inhrelid "
        "JOIN pg_class p ON p.oid = i.inhparent "
        "WHERE p.relname = ANY(%s)",
        [list(parents)],
    )
    return {row[0] for row in cursor.fetchall()}


def ensure_leaves(tables, retention_class, start, end, using="default"):
    """Create the leaf for [start, end) on each table that lacks it. Returns
    the names created. Nothing is created if a leaf of another size already
    covers the window."""
    connection = connections[using]
    quote = connection.ops.quote_name
    try:
        with transaction.atomic(using=using):
            with connection.cursor() as cursor:
                cursor.execute(f"SET LOCAL lock_timeout = '{CREATE_LOCK_TIMEOUT}'")
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [CREATE_LOCK_ID])
                attached = _attached(
                    cursor, [table.class_table(retention_class) for table in tables]
                )
                created = []
                for table in tables:
                    name = table.leaf_name(retention_class, start)
                    if name in attached:
                        continue
                    for statement in leaf_sql(
                        table, retention_class, start, end, quote
                    ):
                        cursor.execute(statement)
                    created.append(name)
    except Exception as error:
        if pg_code(error) == OVERLAP:
            logger.warning(
                "No %s leaf created for %s to %s: a leaf of another size covers it",
                retention_class,
                start,
                end,
            )
            return []
        raise
    return created


def ensure_partitions(tables, now=None, using="default"):
    """Create the current window's leaves and the next few, for every class.
    Returns the names created."""
    today = utc_date(now or datetime.now(dt_timezone.utc))
    created = []
    for retention_class in RETENTION_CLASSES:
        kind = window_kind(retention_class)
        start, end = window(kind, today)
        for _ in range(WINDOWS_AHEAD[kind] + 1):
            created += ensure_leaves(tables, retention_class, start, end, using)
            start, end = window(kind, end)
    return created


def _bound_date(literal):
    """The date of a window edge as Postgres prints it, or None unless it is
    midnight UTC. A session in another time zone prints another instant."""
    if len(literal) == 10:
        return date.fromisoformat(literal)
    if literal[10:] != " 00:00:00+00":
        return None
    return date.fromisoformat(literal[:10])


def leaves(table, using="default"):
    """The table's leaves, oldest first. One whose bounds can't be read is
    left out, so nothing acts on it."""
    by_parent = {
        table.class_table(retention_class): retention_class
        for retention_class in RETENTION_CLASSES
    }
    with connections[using].cursor() as cursor:
        cursor.execute(
            "SELECT c.relname, p.relname, pg_get_expr(c.relpartbound, c.oid), "
            "i.inhdetachpending FROM pg_inherits i "
            "JOIN pg_class c ON c.oid = i.inhrelid "
            "JOIN pg_class p ON p.oid = i.inhparent "
            "WHERE p.relname = ANY(%s)",
            [list(by_parent)],
        )
        rows = cursor.fetchall()

    found = []
    for name, parent, bounds, detach_pending in rows:
        match = _BOUNDS.search(bounds or "")
        start = _bound_date(match.group(1)) if match else None
        end = _bound_date(match.group(2)) if match else None
        if start is None or end is None:
            logger.warning("Can't read the bounds of %s: %s", name, bounds)
            continue
        found.append(Leaf(table, by_parent[parent], name, start, end, detach_pending))
    return sorted(found, key=lambda leaf: (leaf.retention_class, leaf.start))


def is_expired(leaf, now, retain_days):
    """Whether every row the leaf can hold is older than its class's
    retention. Never the current window or the one before it, whatever the
    retention: those may still be written to, or be retried from."""
    days = retain_days.get(leaf.retention_class)
    if days is None:
        return False
    kind = window_kind(leaf.retention_class)
    current_start, _ = window(kind, utc_date(now))
    previous_start, _ = window(kind, current_start - timedelta(days=1))
    if leaf.end > previous_start:
        return False
    leaf_end = datetime.combine(leaf.end, time.min, tzinfo=dt_timezone.utc)
    return leaf_end <= now - timedelta(days=days)


def drop_leaf(leaf, using="default"):
    """Detach the leaf without blocking the table's readers or writers, then
    drop it. Can't run in a transaction. If the detach times out waiting for
    a long-running reader, the leaf is left pending: its rows are no longer
    visible through the table, and the next run finishes the job."""
    connection = connections[using]
    if connection.in_atomic_block:
        raise RuntimeError("A leaf can't be dropped inside a transaction")
    quote = connection.ops.quote_name
    step = "FINALIZE" if leaf.detach_pending else "CONCURRENTLY"
    with connection.cursor() as cursor:
        cursor.execute(f"SET lock_timeout = '{DROP_LOCK_TIMEOUT}'")
        try:
            cursor.execute(
                f"ALTER TABLE {quote(leaf.parent)} "
                f"DETACH PARTITION {quote(leaf.name)} {step}"
            )
            cursor.execute(f"DROP TABLE {quote(leaf.name)}")
        finally:
            cursor.execute("RESET lock_timeout")


def try_drop_lock(using="default"):
    """Take the lock for a drop run, for this session. False if another run
    holds it."""
    with connections[using].cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [DROP_LOCK_ID])
        return cursor.fetchone()[0]


def release_drop_lock(using="default"):
    with connections[using].cursor() as cursor:
        cursor.execute("SELECT pg_advisory_unlock(%s)", [DROP_LOCK_ID])
