"""In-memory sliding-window rate limiter with trusted-proxy IP resolution.

Note: This implementation requires zero external dependencies and works cleanly
in single-process Docker deployments and pytest. For multi-worker or multi-replica
production deployments, enforce shared rate limits at the reverse proxy or Redis.
"""
from collections import deque
from dataclasses import dataclass
import ipaddress
import math
import threading
import time

from fastapi import HTTPException, Request, status

from app.core.config import get_settings

_MAX_TRACKED_KEYS = 4096
_PRUNE_INTERVAL_SECONDS = 30.0


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    retry_after: int


class SlidingWindowRateLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}
        self._last_prune = time.monotonic()

    def check(self, key: str, max_requests: int, window_seconds: float) -> RateLimitResult:
        if max_requests <= 0 or window_seconds <= 0:
            return RateLimitResult(allowed=True, retry_after=0)

        now = time.monotonic()
        cutoff = now - window_seconds

        with self._lock:
            if (
                len(self._buckets) >= _MAX_TRACKED_KEYS
                or now - self._last_prune >= _PRUNE_INTERVAL_SECONDS
            ):
                self._prune_locked(now)

            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = deque()
                self._buckets[key] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= max_requests:
                retry_after = max(1, math.ceil(bucket[0] + window_seconds - now))
                return RateLimitResult(allowed=False, retry_after=retry_after)

            bucket.append(now)
            return RateLimitResult(allowed=True, retry_after=0)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
            self._last_prune = time.monotonic()

    def _prune_locked(self, now: float) -> None:
        # Remove empty buckets or buckets whose latest entry is older than 2 minutes.
        stale_cutoff = now - 120.0
        stale_keys = [
            key for key, bucket in self._buckets.items() if not bucket or bucket[-1] <= stale_cutoff
        ]
        for key in stale_keys:
            del self._buckets[key]
        self._last_prune = now


_limiter = SlidingWindowRateLimiter()


def reset_rate_limiter() -> None:
    _limiter.reset()


def _parse_trusted_networks(entries: list[str]) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for entry in entries:
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            continue
    return networks


def _is_ip_trusted(
    raw_ip: str,
    trusted_networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    try:
        addr = ipaddress.ip_address(raw_ip.strip())
    except ValueError:
        return False
    return any(addr in network for network in trusted_networks)


def get_client_ip(request: Request) -> str:
    """Resolve client IP safely, trusting X-Forwarded-For only from configured proxies."""
    direct_ip = request.client.host if request.client and request.client.host else "unknown"
    trusted_entries = get_settings().trusted_proxies_list
    if not trusted_entries:
        return direct_ip

    trusted_networks = _parse_trusted_networks(trusted_entries)
    if not trusted_networks or not _is_ip_trusted(direct_ip, trusted_networks):
        return direct_ip

    forwarded_for = request.headers.get("x-forwarded-for", "")
    if not forwarded_for:
        return direct_ip

    # Walk right-to-left to stop spoofing via client-prepended X-Forwarded-For entries.
    hops = [hop.strip() for hop in forwarded_for.split(",") if hop.strip()]
    for hop in reversed(hops):
        if not _is_ip_trusted(hop, trusted_networks):
            return hop

    return hops[0] if hops else direct_ip


def enforce_rate_limit(
    bucket_key: str,
    max_requests: int,
    window_seconds: float = 60.0,
) -> None:
    """Raise HTTP 429 with Retry-After when the sliding-window limit is exceeded."""
    if not get_settings().rate_limit_enabled:
        return
    result = _limiter.check(bucket_key, max_requests=max_requests, window_seconds=window_seconds)
    if not result.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
            headers={"Retry-After": str(result.retry_after)},
        )
