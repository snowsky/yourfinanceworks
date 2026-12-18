"""Short-lived shared state (login MFA sessions, device-code sessions).

Uses Redis when REDIS_URL is configured so every API worker sees the same state (nginx
round-robins requests across workers, so per-process dicts break multi-step flows).
Falls back to a per-process in-memory store for single-process/dev deployments.

Values are JSON-serialisable dicts. Each namespace can keep a per-owner index so all of
an owner's entries can be dropped at once (e.g. "void this user's MFA logins").
"""

import json
import logging
import secrets
import threading
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional, Tuple

logger = logging.getLogger(__name__)

_lock = threading.Lock()
# (namespace, key) -> (expires_at, value)
_memory: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}
# (namespace, owner) -> set of keys
_memory_index: Dict[Tuple[str, str], set] = {}


def _redis():
    from core.utils.rate_limiter import _get_redis

    return _get_redis()


def _rkey(namespace: str, key: str) -> str:
    return f"ss:{namespace}:{key}"


def _ridx(namespace: str, owner: str) -> str:
    return f"ss:{namespace}:owner:{owner}"


def _prune_memory(now: float) -> None:
    for k in [k for k, (exp, _) in _memory.items() if exp <= now]:
        _memory.pop(k, None)


def put(namespace: str, key: str, value: Dict[str, Any], ttl_seconds: int, owner: Optional[str] = None) -> None:
    """Store value under key for ttl_seconds (>= 1), optionally indexed by owner."""
    ttl = max(1, int(ttl_seconds))
    r = _redis()
    if r is not None:
        try:
            pipe = r.pipeline()
            pipe.set(_rkey(namespace, key), json.dumps(value), ex=ttl)
            if owner is not None:
                idx = _ridx(namespace, owner)
                # The owner index must outlive every entry in it: never shorten its TTL
                # (otherwise delete_owner could miss a longer-lived entry).
                current = r.ttl(idx)
                pipe.sadd(idx, key)
                # (+1: TTL is reported in whole seconds, so carrying it over can lose up to 1s.)
                pipe.expire(idx, max(ttl, current + 1 if current and current > 0 else 0))
            pipe.execute()
            return
        except Exception as e:
            logger.warning(f"shared_state: Redis put failed ({e}); using in-memory store")
    now = time.time()
    with _lock:
        _prune_memory(now)
        _memory[(namespace, key)] = (now + ttl, json.loads(json.dumps(value)))
        if owner is not None:
            _memory_index.setdefault((namespace, owner), set()).add(key)


def get(namespace: str, key: str) -> Optional[Dict[str, Any]]:
    r = _redis()
    if r is not None:
        try:
            raw = r.get(_rkey(namespace, key))
            return json.loads(raw) if raw else None
        except Exception as e:
            logger.warning(f"shared_state: Redis get failed ({e}); using in-memory store")
    now = time.time()
    with _lock:
        entry = _memory.get((namespace, key))
        if entry is None or entry[0] <= now:
            _memory.pop((namespace, key), None)
            return None
        return json.loads(json.dumps(entry[1]))


def ttl_remaining(namespace: str, key: str) -> int:
    """Seconds until expiry (0 when missing/expired)."""
    r = _redis()
    if r is not None:
        try:
            ttl = r.ttl(_rkey(namespace, key))
            return max(0, int(ttl)) if ttl and ttl > 0 else 0
        except Exception as e:
            logger.warning(f"shared_state: Redis ttl failed ({e}); using in-memory store")
    with _lock:
        entry = _memory.get((namespace, key))
        return max(0, int(entry[0] - time.time())) if entry else 0


def delete(namespace: str, key: str) -> None:
    r = _redis()
    if r is not None:
        try:
            r.delete(_rkey(namespace, key))
            return
        except Exception as e:
            logger.warning(f"shared_state: Redis delete failed ({e}); using in-memory store")
    with _lock:
        _memory.pop((namespace, key), None)


def delete_owner(namespace: str, owner: str) -> None:
    """Delete every entry indexed under owner."""
    r = _redis()
    if r is not None:
        try:
            idx = _ridx(namespace, owner)
            keys = r.smembers(idx) or []
            pipe = r.pipeline()
            for k in keys:
                pipe.delete(_rkey(namespace, k))
            pipe.delete(idx)
            pipe.execute()
            return
        except Exception as e:
            logger.warning(f"shared_state: Redis delete_owner failed ({e}); using in-memory store")
    with _lock:
        for k in _memory_index.pop((namespace, owner), set()):
            _memory.pop((namespace, k), None)


def pop(namespace: str, key: str) -> Optional[Dict[str, Any]]:
    """Atomically read and delete: of concurrent callers (any worker), only one gets the value."""
    r = _redis()
    if r is not None:
        try:
            raw = r.getdel(_rkey(namespace, key))
            return json.loads(raw) if raw else None
        except Exception as e:
            logger.warning(f"shared_state: Redis pop failed ({e}); using in-memory store")
    now = time.time()
    with _lock:
        entry = _memory.pop((namespace, key), None)
        if entry is None or entry[0] <= now:
            return None
        return entry[1]


class StateBusy(Exception):
    """Another request held the entry's lock for longer than we were willing to wait."""


# Striped in-process locks (fixed pool, so a lock is never dropped while waited on).
_memory_locks = [threading.Lock() for _ in range(64)]
_RELEASE_LUA = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"


@contextmanager
def locked(namespace: str, key: str, wait_seconds: float = 5.0, hold_seconds: int = 10) -> Iterator[None]:
    """Serialize read-modify-write of one entry across requests (and workers, with Redis).

    Holders must re-read the entry inside the block. ``hold_seconds`` bounds how long a
    crashed holder can block others; raises StateBusy after ``wait_seconds``.
    """
    deadline = time.monotonic() + wait_seconds
    r = _redis()
    if r is not None:
        token = secrets.token_hex(16)
        lock_key = f"ss:{namespace}:lock:{key}"
        try:
            while not r.set(lock_key, token, nx=True, ex=hold_seconds):
                if time.monotonic() >= deadline:
                    raise StateBusy(f"{namespace} entry is busy")
                time.sleep(0.02)
        except StateBusy:
            raise
        except Exception as e:
            logger.warning(f"shared_state: Redis lock failed ({e}); using in-process lock")
            r = None
        if r is not None:
            try:
                yield
            finally:
                try:
                    r.eval(_RELEASE_LUA, 1, lock_key, token)
                except Exception as e:
                    logger.warning(f"shared_state: Redis unlock failed ({e}); lock expires in {hold_seconds}s")
            return
    mlock = _memory_locks[hash((namespace, key)) % len(_memory_locks)]
    if not mlock.acquire(timeout=max(0.0, deadline - time.monotonic())):
        raise StateBusy(f"{namespace} entry is busy")
    try:
        yield
    finally:
        mlock.release()
