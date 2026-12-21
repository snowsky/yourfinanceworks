"""Rate limiter with Redis backend and in-memory fallback.

Uses Redis INCR + EXPIRE (fixed window) when REDIS_URL is configured.
Falls back to an in-memory sliding-window deque when Redis is unavailable.
The in-memory store is NOT shared across processes — use Redis for
multi-instance deployments.
"""
import time
import logging
from collections import defaultdict, deque
from typing import Dict, Optional

logger = logging.getLogger(__name__)

_redis_client = None
_redis_checked = False  # avoid re-checking on every call after first failure

_in_memory_store: Dict[str, deque] = defaultdict(deque)


def _get_redis():
    global _redis_client, _redis_checked
    if _redis_checked:
        return _redis_client
    _redis_checked = True
    try:
        import redis as redis_lib
        from config import config
        if not config.REDIS_URL:
            logger.warning(
                "REDIS_URL is not set; rate limiter is using an in-memory store "
                "which is NOT shared across processes. This makes brute-force "
                "protection ineffective in multi-instance deployments."
            )
            return None
        client = redis_lib.from_url(
            config.REDIS_URL,
            socket_connect_timeout=2,
            socket_timeout=2,
            decode_responses=True,
        )
        client.ping()
        _redis_client = client
        logger.info("Rate limiter: Redis backend connected")
    except Exception as e:
        logger.warning(
            f"Rate limiter: Redis unavailable ({e}), falling back to in-memory store. "
            "Brute-force protection will not work across multiple instances."
        )
    return _redis_client


def record_and_check(key: str, max_attempts: int, window_seconds: int) -> bool:
    """Record one attempt for *key* and return True if the limit is exceeded.

    The caller should raise HTTP 429 when this returns True.
    The limit allows exactly *max_attempts* within *window_seconds*; the
    (max_attempts + 1)th call within the window will return True.
    """
    r = _get_redis()
    if r is not None:
        try:
            redis_key = f"rl:{key}"
            # Create the window with its expiry first (NX), then count, in one round trip:
            # a separate INCR then EXPIRE could leave a key with no TTL (permanent lockout).
            pipe = r.pipeline()
            pipe.set(redis_key, 0, ex=window_seconds, nx=True)
            pipe.incr(redis_key)
            count = pipe.execute()[1]
            return count > max_attempts
        except Exception as e:
            logger.warning(f"Redis rate limit check failed, falling back to in-memory: {e}")

    # In-memory sliding-window fallback
    attempts = _in_memory_store[key]
    cutoff = time.time() - window_seconds
    while attempts and attempts[0] < cutoff:
        attempts.popleft()
    is_limited = len(attempts) >= max_attempts
    attempts.append(time.time())
    return is_limited


def is_limited(key: str, max_attempts: int, window_seconds: int) -> bool:
    """True when *key* already has *max_attempts* recorded in the window. Records nothing.

    Pair with :func:`record_attempt` to count only the attempts that failed, so
    correct attempts never use up the allowance.
    """
    r = _get_redis()
    if r is not None:
        try:
            value = r.get(f"rl:{key}")
            return value is not None and int(value) >= max_attempts
        except Exception as e:
            logger.warning(f"Redis rate limit read failed, falling back to in-memory: {e}")

    attempts = _in_memory_store[key]
    cutoff = time.time() - window_seconds
    while attempts and attempts[0] < cutoff:
        attempts.popleft()
    return len(attempts) >= max_attempts


def record_attempt(key: str, window_seconds: int) -> None:
    """Count one attempt for *key* without checking the limit."""
    r = _get_redis()
    if r is not None:
        try:
            redis_key = f"rl:{key}"
            pipe = r.pipeline()
            pipe.set(redis_key, 0, ex=window_seconds, nx=True)
            pipe.incr(redis_key)
            pipe.execute()
            return
        except Exception as e:
            logger.warning(f"Redis rate limit write failed, falling back to in-memory: {e}")

    _in_memory_store[key].append(time.time())
