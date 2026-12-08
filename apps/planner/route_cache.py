"""Route caching, single-flight and the upstream call budget, all through Django's cache.

With Redis as the cache every worker shares the budget and the lock; with the
in-memory cache they are per process, which prod settings refuse above one worker.
Negative answers (no route, no road) are cached briefly so a retry loop costs nothing.
A fetch may make a second upstream call (a border detour); each one is budgeted and
the cached entry remembers how many it took and through which waypoint.
"""

import logging
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from django.core.cache import cache

from apps.planner import errors
from providers import errors as provider_errors
from providers.ports import LatLng, Route

logger = logging.getLogger(__name__)

KEY_VERSION = "v2"
NEGATIVE_TTL_SECONDS = 3600
LOCK_TTL_SECONDS = 20
LOCK_POLL_SECONDS = 0.1
MINUTE, DAY = 60, 86_400

_NEGATIVE_ERRORS: dict[str, type[provider_errors.ProviderError]] = {
    "no_road_near_location": provider_errors.NoRoadNearLocation,
    "no_route": provider_errors.NoRoute,
    "route_too_long": provider_errors.RouteTooLong,
}


@dataclass(frozen=True, slots=True)
class FetchedRoute:
    """What a fetch produced: the route kept, the calls it took and any via points."""

    route: Route
    calls: int = 1
    via: tuple[LatLng, ...] = ()


@dataclass(frozen=True, slots=True)
class RouteLookup:
    route: Route
    cache_hit: bool
    upstream_calls: int
    via: tuple[LatLng, ...] = ()


def route_key(provider: str, start: LatLng, finish: LatLng) -> str:
    return (
        f"route:{KEY_VERSION}:{provider}:"
        f"{start.lat:.2f},{start.lng:.2f}:{finish.lat:.2f},{finish.lng:.2f}"
    )


def cached_route(
    provider: str,
    start: LatLng,
    finish: LatLng,
    fetch: Callable[[], FetchedRoute],
    config: Mapping[str, Any],
) -> RouteLookup:
    """Return the cached route, or fetch it once while concurrent callers wait.

    fetch is expected to return a route already simplified for storage. The first
    upstream call is budgeted here; fetch budgets any further call itself.
    """
    key = route_key(provider, start, finish)
    hit = _read(key)
    if hit is not None:
        return _from_cache(hit)

    lock_key, token = f"{key}:lock", secrets.token_hex(8)
    if not cache.add(lock_key, token, timeout=LOCK_TTL_SECONDS):
        # Long enough for a holder making two calls.
        wait = 2 * (config["READ_TIMEOUT_SECONDS"] + config["CONNECT_TIMEOUT_SECONDS"])
        hit = _wait_for(key, wait)
        if hit is not None:
            return _from_cache(hit)
        # The holder died or timed out; fetching ourselves beats failing the request.
    try:
        consume_budget(config)
        try:
            fetched = fetch()
        except tuple(_NEGATIVE_ERRORS.values()) as exc:
            code = next(c for c, cls in _NEGATIVE_ERRORS.items() if isinstance(exc, cls))
            cache.set(key, {"negative": code}, timeout=NEGATIVE_TTL_SECONDS)
            raise
        cache.set(
            key,
            {"route": fetched.route, "via": fetched.via},
            timeout=config["ROUTE_CACHE_TTL"],
        )
        return RouteLookup(
            fetched.route, cache_hit=False, upstream_calls=fetched.calls, via=fetched.via
        )
    finally:
        # Only the owner releases, so a slow holder cannot delete a newer holder's lock.
        if cache.get(lock_key) == token:
            cache.delete(lock_key)


def _read(key: str) -> dict[str, Any] | None:
    entry: dict[str, Any] | None = cache.get(key)
    if entry is None:
        return None
    if "negative" in entry:
        raise _NEGATIVE_ERRORS[entry["negative"]]("cached negative answer")
    return entry


def _from_cache(entry: dict[str, Any]) -> RouteLookup:
    return RouteLookup(
        entry["route"], cache_hit=True, upstream_calls=0, via=tuple(entry.get("via", ()))
    )


def _wait_for(key: str, seconds: float) -> dict[str, Any] | None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        time.sleep(LOCK_POLL_SECONDS)
        hit = _read(key)
        if hit is not None:
            return hit
    return None


def consume_budget(config: Mapping[str, Any], now: float | None = None) -> None:
    """Count one upstream call against our per-minute and per-day ceilings.

    The minute limit is a sliding window built from two fixed buckets, the previous
    one weighted by how much of it still overlaps the window. A fixed window alone
    allows twice the limit across a minute boundary.
    """
    now = time.time() if now is None else now
    minute, into_minute = divmod(now, MINUTE)
    day = int(now // DAY)
    current_key, previous_key = f"budget:m:{int(minute)}", f"budget:m:{int(minute) - 1}"
    day_key = f"budget:d:{day}"

    used_today = _increment(day_key, DAY + MINUTE)
    if used_today > config["BUDGET_PER_DAY"]:
        cache.decr(day_key)
        raise errors.UpstreamBudgetExhausted(
            "The daily routing budget is used up.",
            headers=errors.retry_after(int((day + 1) * DAY - now)),
        )
    used_now = _increment(current_key, 2 * MINUTE)
    previous = cache.get(previous_key, 0)
    estimate = previous * (1 - into_minute / MINUTE) + used_now
    if estimate > config["BUDGET_PER_MINUTE"]:
        cache.decr(current_key)
        cache.decr(day_key)
        raise errors.UpstreamBudgetExhausted(
            "The per-minute routing budget is used up.",
            headers=errors.retry_after(int(MINUTE - into_minute)),
        )


def _increment(key: str, ttl: int) -> int:
    cache.add(key, 0, timeout=ttl)
    try:
        return cache.incr(key)
    except ValueError:
        # Evicted between add and incr; start the bucket again.
        cache.set(key, 1, timeout=ttl)
        return 1
