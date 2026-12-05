import math
import threading
import time
from collections import defaultdict

from fastapi import HTTPException, Request

from app.core.config import settings


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter.

    Note: Single-process in-memory storage only. Multi-worker deployments
    require an external shared store (e.g. Redis) in a future task.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, list[float]] = defaultdict(list)
        self._last_prune: float = 0.0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
            self._last_prune = 0.0

    def prune(self, max_age_seconds: int = 300) -> int:
        """Remove keys whose timestamps have all expired."""
        now = time.monotonic()
        cutoff = now - max_age_seconds
        removed = 0
        with self._lock:
            stale_keys = [
                k for k, ts_list in self._hits.items()
                if not ts_list or ts_list[-1] <= cutoff
            ]
            for k in stale_keys:
                del self._hits[k]
                removed += 1
            self._last_prune = now
        return removed

    def check(self, key: str, max_requests: int, window_seconds: int) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            if len(self._hits) > 1000 and (now - self._last_prune) > 60:
                stale_keys = [
                    k for k, ts_list in self._hits.items()
                    if not ts_list or ts_list[-1] <= cutoff
                ]
                for k in stale_keys:
                    del self._hits[k]
                self._last_prune = now

            timestamps = [ts for ts in self._hits.get(key, []) if ts > cutoff]
            if len(timestamps) >= max_requests:
                self._hits[key] = timestamps
                oldest = timestamps[0]
                retry_after = max(1, math.ceil((oldest + window_seconds) - now))
                raise HTTPException(
                    status_code=429,
                    detail="Rate limit exceeded. Please try again later.",
                    headers={"Retry-After": str(retry_after)},
                )
            timestamps.append(now)
            self._hits[key] = timestamps


auth_rate_limiter = SlidingWindowRateLimiter()
api_rate_limiter = SlidingWindowRateLimiter()


def rate_limit_auth(scope: str):
    """FastAPI dependency enforcing rate limits per client IP and auth scope."""

    def _dependency(request: Request) -> None:
        client_ip = request.client.host if request.client else "unknown"
        auth_rate_limiter.check(
            key=f"{scope}:{client_ip}",
            max_requests=settings.AUTH_RATE_LIMIT_MAX,
            window_seconds=settings.AUTH_RATE_LIMIT_WINDOW_SECONDS,
        )

    return _dependency


def enforce_user_and_ip_rate_limit(
    request: Request,
    scope: str,
    user_id: str,
    max_requests: int,
    window_seconds: int,
) -> None:
    """Enforce per-user and per-IP rate limits on expensive AI/RAG/search routes."""
    client_ip = request.client.host if request.client else "unknown"
    api_rate_limiter.check(
        key=f"{scope}:user:{user_id}",
        max_requests=max_requests,
        window_seconds=window_seconds,
    )
    api_rate_limiter.check(
        key=f"{scope}:ip:{client_ip}",
        max_requests=max_requests * 2,
        window_seconds=window_seconds,
    )
