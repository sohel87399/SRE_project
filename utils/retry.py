"""
Retry decorator with exponential back-off.

Usage:
    @retry(max_attempts=3, base_delay=1.0)
    def call_api(...):
        ...
"""

import time
import functools
import logging
from typing import Callable, Type, Tuple, Any

logger = logging.getLogger("retry")


def retry(
    max_attempts: int = 3,
    base_delay: float = 1.0,
    backoff: float = 2.0,
    exceptions: Tuple[Type[Exception], ...] = (Exception,),
) -> Callable:
    """
    Decorator that retries the wrapped function on the given exception types.

    Args:
        max_attempts: Maximum number of total attempts (including the first).
        base_delay:   Seconds to wait before the first retry.
        backoff:      Multiplier applied to delay after each retry.
        exceptions:   Exception types that trigger a retry.
    """
    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            delay = base_delay
            last_exc: Exception = Exception("Unknown error")

            for attempt in range(1, max_attempts + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as exc:
                    last_exc = exc
                    if attempt == max_attempts:
                        logger.error(
                            "%s failed after %d attempts: %s",
                            func.__name__, max_attempts, exc,
                        )
                        raise

                    # Honour Retry-After if the exception carries it
                    retry_after = getattr(exc, "retry_after", None)
                    wait = float(retry_after) if retry_after else delay

                    logger.warning(
                        "%s attempt %d/%d failed (%s). Retrying in %.1fs…",
                        func.__name__, attempt, max_attempts, exc, wait,
                    )
                    time.sleep(wait)
                    delay *= backoff

            raise last_exc  # unreachable, but satisfies type checkers

        return wrapper
    return decorator
