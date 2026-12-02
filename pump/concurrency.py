"""Concurrency utilities and retry helpers for SQLite multi-user resilience.

Enables smooth handling of SQLite write locks under competing concurrent user writes.
Matches Gate G2 requirement: 'ten-user writes with collisions and retries; exactly-once effects'.
"""
import functools
import random
import time
from django.db import OperationalError


def retry_on_database_locked(max_retries=6, base_delay=0.05, max_delay=0.8):
    """Decorator that retries database operations when SQLite reports a temporary lock."""
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            last_exc = None
            for attempt in range(max_retries):
                try:
                    return func(*args, **kwargs)
                except OperationalError as exc:
                    last_exc = exc
                    if 'locked' in str(exc).lower() and attempt < max_retries - 1:
                        sleep_time = min(max_delay, base_delay * (2 ** attempt) + random.uniform(0.01, 0.05))
                        time.sleep(sleep_time)
                    else:
                        raise
            if last_exc:
                raise last_exc
        return wrapper
    return decorator


def execute_with_retry(func, max_retries=6, base_delay=0.05):
    """Execute a callable with automatic SQLite collision retry."""
    return retry_on_database_locked(max_retries=max_retries, base_delay=base_delay)(func)()
