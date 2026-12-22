"""Postgres advisory lock for work that only one worker should do at a time.

The API runs several replicas and each runs the same background loop. A tick for a
tenant (reminders, workflows, payment reminders, digests) must not run in two places
at once or customers get duplicate emails.

The lock is held on its own autocommit connection for the length of the tick. It is
deliberately not taken on the work session: a session may hand its connection back to
the pool between commits, and a session-level advisory lock belongs to the connection.
On a database that is not Postgres (unit tests on SQLite) there is nothing to lock
against and the lock is always granted.
"""
import hashlib
import logging
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import text

logger = logging.getLogger(__name__)

# First half of the two-integer advisory key, so these locks cannot collide with
# other advisory locks in the same database (the second half is the tenant id).
TENANT_TICK_NAMESPACE = 7710201
TENANT_REVIEW_NAMESPACE = 7710202
EXTERNAL_TRANSACTION_NAMESPACE = 7710203
HOLDINGS_IMPORT_NAMESPACE = 7710204


@contextmanager
def advisory_lock(engine, namespace: int, key: int) -> Iterator[bool]:
    """Try to take the lock; yields True when held, False when another worker has it.

    Never blocks. The lock is released when the block exits.
    """
    if engine.dialect.name != "postgresql":
        yield True
        return

    conn = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    held = False
    try:
        held = bool(
            conn.execute(
                text("SELECT pg_try_advisory_lock(:ns, :key)"), {"ns": namespace, "key": key}
            ).scalar()
        )
        try:
            yield held
        finally:
            if held:
                try:
                    conn.execute(
                        text("SELECT pg_advisory_unlock(:ns, :key)"), {"ns": namespace, "key": key}
                    )
                except Exception:
                    # a lock left on a pooled connection would block this tenant until the
                    # process restarts: throw the connection away instead of pooling it
                    logger.exception("Could not release advisory lock (%s, %s); closing connection", namespace, key)
                    conn.invalidate()
    finally:
        conn.close()


class LockTimeout(Exception):
    """Another request held the lock for longer than the caller was willing to wait."""


def lock_until_commit(db, namespace: int, name: str, timeout_ms: int = 10_000) -> None:
    """Wait for an advisory lock on `name` and hold it until this transaction commits or rolls back.

    Use it to make "look for an existing row, then insert one" safe when two requests can
    arrive together: whoever gets the lock first inserts, the other waits, then finds the row.
    The lock belongs to the transaction on `db`, so it is released by the commit that saves
    the row; there is nothing to unlock. Raises LockTimeout after `timeout_ms`.
    A database that is not Postgres (unit tests on SQLite) has nothing to lock against.
    """
    if db.get_bind().dialect.name != "postgresql":
        return
    key = int.from_bytes(hashlib.sha256(name.encode()).digest()[:4], "big", signed=True)
    from sqlalchemy.exc import OperationalError

    try:
        db.execute(text(f"SET LOCAL lock_timeout = {int(timeout_ms)}"))
        db.execute(text("SELECT pg_advisory_xact_lock(:ns, :key)"), {"ns": namespace, "key": key})
    except OperationalError as exc:
        if getattr(getattr(exc, "orig", None), "pgcode", None) == "55P03":  # lock_not_available
            raise LockTimeout(name) from exc
        raise
