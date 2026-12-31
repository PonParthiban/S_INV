"""Distributed-ready sliding-window rate limiter (Redis Lua + dev memory fallback).

- When `REDIS_URL` is configured (or `RATE_LIMIT_BACKEND=redis`), enforces atomic
  sliding-window limits across multiple backend workers/replicas via a Redis Lua script.
- In production, missing or unreachable Redis fails safely with HTTP 503 rather than
  silently falling back to per-process in-memory limits.
- Keys are SHA-256 hashed so raw emails, tokens, passwords, or JWTs never enter Redis.
"""
from collections import deque
from dataclasses import dataclass
import hashlib
import ipaddress
import logging
import math
import threading
import time
import uuid

from fastapi import HTTPException, Request, status
import redis
from redis.exceptions import RedisError

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_MAX_TRACKED_KEYS = 4096
_PRUNE_INTERVAL_SECONDS = 30.0

# Atomic sliding-window Lua script using sorted sets (scores = epoch ms).
_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local max_requests = tonumber(ARGV[3])
local member = ARGV[4]

local cutoff = now_ms - window_ms
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local current = redis.call('ZCARD', key)

if current >= max_requests then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  local retry_ms = window_ms
  if oldest and #oldest >= 2 then
    retry_ms = math.max(1000, tonumber(oldest[2]) + window_ms - now_ms)
  end
  redis.call('PEXPIRE', key, window_ms)
  return {0, math.ceil(retry_ms / 1000)}
end

redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms)
return {1, 0}
"""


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
        stale_cutoff = now - 120.0
        stale_keys = [
            key for key, bucket in self._buckets.items() if not bucket or bucket[-1] <= stale_cutoff
        ]
        for key in stale_keys:
            del self._buckets[key]
        self._last_prune = now


def _build_redis_client(redis_url: str) -> redis.Redis:
    """Create a Redis client supporting auth and TLS (`rediss://`) configuration."""
    settings = get_settings()
    kwargs: dict[str, object] = {
        "decode_responses": True,
        "socket_connect_timeout": 2,
        "socket_timeout": 2,
    }
    if redis_url.strip().startswith("rediss://"):
        kwargs["ssl_cert_reqs"] = settings.normalized_redis_ssl_cert_reqs
        ca_certs = settings.redis_ssl_ca_certs.strip()
        if ca_certs:
            kwargs["ssl_ca_certs"] = ca_certs
    return redis.Redis.from_url(redis_url, **kwargs)


class RedisSlidingWindowRateLimiter:
    def __init__(self, redis_url: str) -> None:
        self._redis_url = redis_url
        self._client = _build_redis_client(redis_url)
        self._script = self._client.register_script(_SLIDING_WINDOW_LUA)

    def ping(self) -> bool:
        return bool(self._client.ping())

    def check(self, key: str, max_requests: int, window_seconds: float) -> RateLimitResult:
        if max_requests <= 0 or window_seconds <= 0:
            return RateLimitResult(allowed=True, retry_after=0)

        now_ms = int(time.time() * 1000)
        window_ms = int(window_seconds * 1000)
        member = f"{now_ms}:{uuid.uuid4().hex}"
        allowed, retry_after = self._script(
            keys=[key],
            args=[now_ms, window_ms, max_requests, member],
        )
        return RateLimitResult(allowed=bool(int(allowed)), retry_after=int(retry_after))

    def close(self) -> None:
        self._client.close()


_limiter = SlidingWindowRateLimiter()
_redis_lock = threading.Lock()
_redis_limiter: RedisSlidingWindowRateLimiter | None = None
_redis_limiter_url: str | None = None


def _hash_bucket_key(bucket_key: str) -> str:
    digest = hashlib.sha256(bucket_key.encode("utf-8")).hexdigest()[:32]
    return f"sp:rl:{digest}"


def _get_redis_limiter(redis_url: str) -> RedisSlidingWindowRateLimiter:
    global _redis_limiter, _redis_limiter_url
    with _redis_lock:
        if _redis_limiter is not None and _redis_limiter_url == redis_url:
            return _redis_limiter
        if _redis_limiter is not None:
            try:
                _redis_limiter.close()
            except Exception:
                pass
        _redis_limiter = RedisSlidingWindowRateLimiter(redis_url)
        _redis_limiter_url = redis_url
        return _redis_limiter


def reset_rate_limiter() -> None:
    global _redis_limiter, _redis_limiter_url
    _limiter.reset()
    with _redis_lock:
        if _redis_limiter is not None:
            try:
                _redis_limiter.close()
            except Exception:
                pass
        _redis_limiter = None
        _redis_limiter_url = None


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


def _check_rate_limit(bucket_key: str, max_requests: int, window_seconds: float) -> RateLimitResult:
    settings = get_settings()
    hashed_key = _hash_bucket_key(bucket_key)
    backend = settings.normalized_rate_limit_backend
    redis_url = settings.redis_url.strip()

    use_redis = backend == "redis" or (backend == "auto" and bool(redis_url))
    if settings.is_production and not use_redis:
        logger.error("Production rate limiting requires Redis but no REDIS_URL is configured")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Rate limiting service is unavailable.",
        )

    if use_redis:
        if not redis_url:
            logger.error("RATE_LIMIT_BACKEND=redis requires REDIS_URL to be configured")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Rate limiting service is unavailable.",
            )
        try:
            return _get_redis_limiter(redis_url).check(
                hashed_key,
                max_requests=max_requests,
                window_seconds=window_seconds,
            )
        except RedisError:
            logger.warning("Redis rate limiter unavailable")
            if settings.is_production or not settings.rate_limit_allow_memory_fallback:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Rate limiting service is temporarily unavailable.",
                )

    return _limiter.check(hashed_key, max_requests=max_requests, window_seconds=window_seconds)


def check_redis_health() -> str:
    """Return 'ok', 'unavailable', or 'disabled' for health checks."""
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return "disabled"
    backend = settings.normalized_rate_limit_backend
    redis_url = settings.redis_url.strip()
    use_redis = backend == "redis" or (backend == "auto" and bool(redis_url))
    if not use_redis:
        return "disabled"
    if not redis_url:
        return "unavailable"
    try:
        return "ok" if _get_redis_limiter(redis_url).ping() else "unavailable"
    except RedisError:
        logger.warning("Redis health check failed")
        return "unavailable"


def enforce_rate_limit(
    bucket_key: str,
    max_requests: int,
    window_seconds: float = 60.0,
) -> None:
    """Raise HTTP 429 with Retry-After when the sliding-window limit is exceeded."""
    if not get_settings().rate_limit_enabled:
        return
    result = _check_rate_limit(bucket_key, max_requests=max_requests, window_seconds=window_seconds)
    if not result.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
            headers={"Retry-After": str(result.retry_after)},
        )
