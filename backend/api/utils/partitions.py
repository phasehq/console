"""Log tables partitioned by retention class (the organisation's plan), then
by time. A window of rows expires by dropping its leaf."""

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone

from django.conf import settings
from django.db import connections, transaction

logger = logging.getLogger(__name__)

RETENTION_CLASSES = ("FR", "PR", "EN")

DAY, WEEK, MONTH = "day", "week", "month"

CLOUD_WINDOWS = {"FR": DAY, "PR": WEEK, "EN": MONTH}

# Windows created ahead of the current one
WINDOWS_AHEAD = {DAY: 3, WEEK: 1, MONTH: 1}

# Advisory lock ids
CREATE_LOCK_ID = 7441922001
DROP_LOCK_ID = 7441922002

CREATE_LOCK_TIMEOUT = "3s"
DROP_LOCK_TIMEOUT = "30s"

# SQLSTATE: a row with no partition, and a leaf that overlaps another
NO_PARTITION = "23514"
OVERLAP = "42P17"

_BOUNDS = re.compile(r"FROM \('([^']+)'\) TO \('([^']+)'\)")


@dataclass(frozen=True)
class PartitionedTable:
    name: str
    # Column the time level is partitioned on
    key: str
    key_is_date: bool = False

    def class_table(self, retention_class):
        return f"{self.name}_{retention_class.lower()}"

    def leaf_name(self, retention_class, start):
        return f"{self.class_table(retention_class)}_{start:%Y%m%d}"

    def bound(self, day):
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

# Tables in a group get leaves with the same bounds
PARTITIONED_GROUPS = (SECRET_READ_TABLES,)


def window_kind(retention_class):
    if settings.APP_HOST == "cloud":
        return CLOUD_WINDOWS[retention_class]
    return MONTH


def window(kind, day):
    """The [start, end) dates of the window that holds `day`."""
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
    """The class's windows that hold a day in [first_day, last_day]."""
    kind = window_kind(retention_class)
    found = []
    start, end = window(kind, first_day)
    while start <= last_day:
        found.append((start, end))
        start, end = window(kind, end)
    return found


def class_partition_sql(table, retention_class, quote):
    return (
        f"CREATE TABLE IF NOT EXISTS {quote(table.class_table(retention_class))} "
        f"PARTITION OF {quote(table.name)} "
        f"FOR VALUES IN ('{retention_class}') "
        f"PARTITION BY RANGE ({quote(table.key)})"
    )


def leaf_sql(table, retention_class, start, end, quote):
    # Attached, not created with PARTITION OF, which locks the parent
    parent = quote(table.class_table(retention_class))
    leaf = quote(table.leaf_name(retention_class, start))
    return [
        # Not IF NOT EXISTS: a table left over under this name must not be
        # attached with whatever rows it holds
        f"CREATE TABLE {leaf} "
        f"(LIKE {parent} INCLUDING DEFAULTS INCLUDING CONSTRAINTS)",
        f"ALTER TABLE {parent} ATTACH PARTITION {leaf} "
        f"FOR VALUES FROM ('{table.bound(start)}') TO ('{table.bound(end)}')",
    ]


def pg_code(error):
    return getattr(getattr(error, "__cause__", None), "pgcode", None)


def is_missing_partition(error, tables):
    """Whether a write failed because its row has no leaf."""
    cause = getattr(error, "__cause__", None)
    if getattr(cause, "pgcode", None) != NO_PARTITION:
        return False
    # CHECK constraints share the SQLSTATE, but name a constraint
    diag = getattr(cause, "diag", None)
    if diag is None or getattr(diag, "constraint_name", None):
        return False
    parents = {table.name for table in tables} | {
        table.class_table(retention_class)
        for table in tables
        for retention_class in RETENTION_CLASSES
    }
    return getattr(diag, "table_name", None) in parents


_LEAVES = (
    "SELECT c.relname, p.relname, pg_get_expr(c.relpartbound, c.oid), "
    "i.inhdetachpending FROM pg_inherits i "
    "JOIN pg_class c ON c.oid = i.inhrelid "
    "JOIN pg_class p ON p.oid = i.inhparent "
    "WHERE p.relname = ANY(%s) AND pg_table_is_visible(p.oid)"
)


def ensure_leaves(tables, retention_class, start, end, using="default"):
    """Create the leaf for [start, end) on each table that lacks it. Returns
    the names created."""
    connection = connections[using]
    quote = connection.ops.quote_name
    try:
        with transaction.atomic(using=using):
            with connection.cursor() as cursor:
                cursor.execute(f"SET LOCAL lock_timeout = '{CREATE_LOCK_TIMEOUT}'")
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [CREATE_LOCK_ID])
                cursor.execute(
                    _LEAVES, [[table.class_table(retention_class) for table in tables]]
                )
                attached = {row[0]: row[2] for row in cursor.fetchall()}
                created = []
                for table in tables:
                    name = table.leaf_name(retention_class, start)
                    if name in attached:
                        if f"TO ('{table.bound(end)}')" not in attached[name]:
                            logger.warning(
                                "%s exists with other bounds: %s", name, attached[name]
                            )
                        continue
                    for statement in leaf_sql(
                        table, retention_class, start, end, quote
                    ):
                        cursor.execute(statement)
                    created.append(name)
    except Exception as error:
        if pg_code(error) == OVERLAP:
            logger.warning(
                "No %s leaf created for %s to %s: it overlaps a leaf of another size",
                retention_class,
                start,
                end,
            )
            return []
        raise
    return created


def ensure_partitions(tables, now=None, using="default"):
    """Create the current and upcoming windows' leaves for every class."""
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
    """The date of a bound as Postgres prints it. None unless midnight UTC."""
    if len(literal) == 10:
        return date.fromisoformat(literal)
    if literal[10:] != " 00:00:00+00":
        return None
    return date.fromisoformat(literal[:10])


def leaves(table, using="default"):
    """The table's leaves, oldest first."""
    by_parent = {
        table.class_table(retention_class): retention_class
        for retention_class in RETENTION_CLASSES
    }
    with connections[using].cursor() as cursor:
        cursor.execute(_LEAVES, [list(by_parent)])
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


def detached_leaves(table, using="default"):
    """Names of leaves that were detached and never dropped: a drop run that
    was interrupted between the two."""
    pattern = f"^{table.name}_({'|'.join(RETENTION_CLASSES).lower()})_[0-9]{{8}}$"
    with connections[using].cursor() as cursor:
        cursor.execute(
            "SELECT c.relname FROM pg_class c "
            "WHERE c.relkind = 'r' AND c.relname ~ %s AND pg_table_is_visible(c.oid) "
            "AND NOT EXISTS (SELECT 1 FROM pg_inherits i WHERE i.inhrelid = c.oid) "
            "ORDER BY c.relname",
            [pattern],
        )
        return [row[0] for row in cursor.fetchall()]


def drop_detached_leaf(name, using="default"):
    connection = connections[using]
    with connection.cursor() as cursor:
        cursor.execute(f"DROP TABLE {connection.ops.quote_name(name)}")


def is_expired(leaf, now, retain_days):
    """Whether the whole leaf is past its class's retention. Never true for
    the current window or the one before it."""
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
    """Detach the leaf concurrently, then drop it. A detach that times out
    leaves the leaf pending, for the next call to finish."""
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
    """Take the session lock for a drop run. False if another run holds it."""
    with connections[using].cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [DROP_LOCK_ID])
        return cursor.fetchone()[0]


def release_drop_lock(using="default"):
    with connections[using].cursor() as cursor:
        cursor.execute("SELECT pg_advisory_unlock(%s)", [DROP_LOCK_ID])
