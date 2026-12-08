"""OpenRouteService directions via api.heigit.org (the old host was retired in 2026)."""

import logging
from collections.abc import Sequence
from typing import Any

import httpx

from providers.errors import (
    NoRoadNearLocation,
    NoRoute,
    RouteTooLong,
    RoutingBadResponse,
    RoutingMisconfigured,
    RoutingUnavailable,
)
from providers.http import parse_json, validated_route
from providers.ports import LatLng, Route

logger = logging.getLogger(__name__)

# ORS error codes worth a specific answer; everything else is "unavailable".
_POINT_NOT_ROUTABLE = 2010
_ROUTE_NOT_FOUND = 2009
_EXCEEDS_LIMIT = 2004
_OPTION_REJECTED = 2003


class OpenRouteServiceProvider:
    name = "openrouteservice"
    attribution = "Routing: openrouteservice.org by HeiGIT | Map data © OpenStreetMap contributors"

    def __init__(
        self,
        client: httpx.Client,
        base_url: str,
        api_key: str,
        snap_radius_m: int,
        avoid_borders: bool,
    ) -> None:
        self._client = client
        self._url = f"{base_url.rstrip('/')}/v2/directions/driving-car/geojson"
        self._api_key = api_key
        self._snap_radius_m = snap_radius_m
        self._avoid_borders = avoid_borders

    def route(self, start: LatLng, finish: LatLng, via: Sequence[LatLng] = ()) -> Route:
        points = [start, *via, finish]
        body: dict[str, Any] = {
            # ORS takes [lng, lat]; the conversion happens here and nowhere else.
            "coordinates": [[p.lng, p.lat] for p in points],
            # Never -1 (unlimited): an Atlantic point once snapped 496 km onto land.
            "radiuses": [self._snap_radius_m] * len(points),
            "instructions": False,
        }
        if self._avoid_borders:
            body["options"] = {"avoid_borders": "controlled"}
        response = self._post(body)
        if self._avoid_borders and _error_code(response) == _OPTION_REJECTED:
            # avoid_borders is a preference; the US border check after routing still runs.
            logger.warning("ors rejected avoid_borders; retrying without it")
            body.pop("options")
            response = self._post(body)
        return self._parse(response)

    def _post(self, body: dict[str, Any]) -> httpx.Response:
        try:
            return self._client.post(self._url, json=body, headers={"Authorization": self._api_key})
        except httpx.TimeoutException as exc:
            raise RoutingUnavailable("ors timeout") from exc
        except httpx.TransportError as exc:
            raise RoutingUnavailable("ors connection failed") from exc

    def _parse(self, response: httpx.Response) -> Route:
        status = response.status_code
        if status in (401, 403):
            raise RoutingMisconfigured(f"ors refused the key ({status})")
        if status == 429:
            retry_after = response.headers.get("Retry-After", "60")
            raise RoutingUnavailable(
                "ors rate limit", int(retry_after) if retry_after.isdigit() else 60
            )
        if status >= 500:
            raise RoutingUnavailable(f"ors server error {status}")
        if status != 200:
            code = _error_code(response)
            if code == _POINT_NOT_ROUTABLE:
                raise NoRoadNearLocation("ors 2010")
            if code == _ROUTE_NOT_FOUND:
                raise NoRoute("ors 2009")
            if code == _EXCEEDS_LIMIT:
                raise RouteTooLong("ors 2004")
            raise RoutingBadResponse(f"ors status {status} code {code}")

        payload = parse_json(response)
        try:
            feature = payload["features"][0]
            summary = feature["properties"]["summary"]
            return validated_route(
                feature["geometry"]["coordinates"],
                summary.get("distance", 0.0),
                summary.get("duration", 0.0),
            )
        except (KeyError, IndexError, TypeError) as exc:
            raise RoutingBadResponse("ors response missing features") from exc


def _error_code(response: httpx.Response) -> int | None:
    if response.status_code == 200:
        return None
    try:
        error = response.json().get("error")
        return int(error["code"]) if isinstance(error, dict) else None
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
