import logging
import math
import threading
import time
from collections import defaultdict, deque
from fastapi import HTTPException, Request, status

logger = logging.getLogger(__name__)


class SlidingWindowRateLimiter:
    """
    Thread-safe in-memory Sliding Window Log rate limiter.
    Tracks request timestamps per client key and enforces max_requests per window_seconds.
    """

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def is_allowed(
        self,
        key: str,
        max_requests: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        """
        Checks if a request for `key` is within the allowed rate limit.

        Returns:
            (allowed: bool, retry_after_seconds: int)
        """
        now = time.monotonic()
        cutoff = now - window_seconds

        with self._lock:
            bucket = self._buckets[key]

            # Evict timestamps outside the active sliding window
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= max_requests:
                oldest = bucket[0]
                retry_after = max(1, math.ceil((oldest + window_seconds) - now))
                return False, retry_after

            bucket.append(now)
            return True, 0


# Shared singleton rate limiter instance
rate_limiter = SlidingWindowRateLimiter()


def _extract_client_ip(request: Request) -> str:
    """Extracts client IP, respecting X-Forwarded-For when behind a reverse proxy."""
    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    if request.client:
        return request.client.host
    return "unknown"


def rate_limit(max_requests: int, window_seconds: int, scope: str = "global"):
    """
    FastAPI dependency factory that enforces a sliding-window rate limit per client IP and scope.

    Usage:
        @router.post("/query", dependencies=[Depends(rate_limit(15, 60, scope="rag_query"))])
    """
    def _rate_limit_dependency(request: Request) -> None:
        client_ip = _extract_client_ip(request)
        key = f"{scope}:{client_ip}"
        allowed, retry_after = rate_limiter.is_allowed(
            key=key,
            max_requests=max_requests,
            window_seconds=window_seconds,
        )
        if not allowed:
            logger.warning(
                "Rate limit exceeded",
                extra={
                    "scope": scope,
                    "client_ip": client_ip,
                    "limit": max_requests,
                    "window_seconds": window_seconds,
                    "retry_after": retry_after,
                },
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded ({max_requests} requests per {window_seconds}s). Try again in {retry_after}s.",
                headers={"Retry-After": str(retry_after)},
            )

    return _rate_limit_dependency
