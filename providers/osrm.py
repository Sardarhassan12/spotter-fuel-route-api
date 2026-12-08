"""OSRM public demo server: keyless, so a fresh clone works without signing up.

The demo has no SLA and asks for light use, so it is a fallback for development and
review, flagged in every response, not a production dependency.
"""

from collections.abc import Sequence

import httpx

from providers.errors import (
    NoRoadNearLocation,
    NoRoute,
    RoutingBadResponse,
    RoutingUnavailable,
)
from providers.http import parse_json, validated_route
from providers.ports import LatLng, Route


class OsrmProvider:
    name = "osrm"
    attribution = "Routing: OSRM demo server | Map data © OpenStreetMap contributors"

    def __init__(self, client: httpx.Client, base_url: str, snap_radius_m: int) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._snap_radius_m = snap_radius_m

    def route(self, start: LatLng, finish: LatLng, via: Sequence[LatLng] = ()) -> Route:
        points = [start, *via, finish]
        coordinates = ";".join(f"{p.lng},{p.lat}" for p in points)
        try:
            response = self._client.get(
                f"{self._base_url}/route/v1/driving/{coordinates}",
                params={
                    "overview": "full",
                    "geometries": "geojson",
                    "steps": "false",
                    "radiuses": ";".join([str(self._snap_radius_m)] * len(points)),
                },
            )
        except httpx.TimeoutException as exc:
            raise RoutingUnavailable("osrm timeout") from exc
        except httpx.TransportError as exc:
            raise RoutingUnavailable("osrm connection failed") from exc

        if response.status_code == 429:
            raise RoutingUnavailable("osrm rate limit", 60)
        if response.status_code >= 500:
            raise RoutingUnavailable(f"osrm server error {response.status_code}")
        payload = parse_json(response)
        code = payload.get("code") if isinstance(payload, dict) else None
        if code == "NoSegment":
            raise NoRoadNearLocation("osrm NoSegment")
        if code == "NoRoute":
            raise NoRoute("osrm NoRoute")
        if code != "Ok":
            raise RoutingBadResponse(f"osrm code {code!r}")
        try:
            best = payload["routes"][0]
            return validated_route(
                best["geometry"]["coordinates"], best["distance"], best["duration"]
            )
        except (KeyError, IndexError, TypeError) as exc:
            raise RoutingBadResponse("osrm response missing routes") from exc
