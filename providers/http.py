"""One pooled HTTP client per provider, with strict timeouts and no redirects."""

import math
from typing import Any

import httpx
import numpy as np

from providers.errors import RoutingBadResponse
from providers.ports import Route

MAX_ROUTE_POINTS = 200_000
MAX_RESPONSE_BYTES = 20 * 1024 * 1024


def build_client(user_agent: str, connect_timeout: float, read_timeout: float) -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": user_agent, "Accept": "application/json"},
        timeout=httpx.Timeout(read_timeout, connect=connect_timeout),
        follow_redirects=False,
        # Retries apply to connection errors only, never to an answered request.
        transport=httpx.HTTPTransport(retries=1),
    )


def parse_json(response: httpx.Response) -> Any:
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise RoutingBadResponse("response body too large")
    try:
        return response.json()
    except ValueError as exc:
        raise RoutingBadResponse("response is not JSON") from exc


def validated_route(coordinates: Any, distance_m: Any, duration_s: Any) -> Route:
    """Treat provider output as untrusted: check shape, ranges and size before use."""
    if not isinstance(coordinates, list) or not 2 <= len(coordinates) <= MAX_ROUTE_POINTS:
        raise RoutingBadResponse("geometry missing or of unexpected size")
    try:
        points = np.asarray(coordinates, dtype=np.float64)
        distance, duration = float(distance_m), float(duration_s)
    except (TypeError, ValueError) as exc:
        raise RoutingBadResponse("non-numeric geometry or summary") from exc
    if points.ndim != 2 or points.shape[-1] < 2 or not np.isfinite(points).all():
        raise RoutingBadResponse("geometry is not a list of [lng, lat] pairs")
    lng, lat = points[:, 0], points[:, 1]
    if np.abs(lat).max() > 90 or np.abs(lng).max() > 180:
        raise RoutingBadResponse("geometry coordinates out of range")
    if not (math.isfinite(distance) and distance >= 0 and math.isfinite(duration)):
        raise RoutingBadResponse("invalid distance or duration")
    return Route(
        lat=lat.copy(),
        lng=lng.copy(),
        distance_miles=distance / 1609.344,
        duration_hours=duration / 3600,
    )
