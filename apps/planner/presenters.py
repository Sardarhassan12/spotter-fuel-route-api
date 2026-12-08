"""Shape plans and plan failures for the API. Money is Decimal and sent as strings."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from statistics import median
from typing import Any

import numpy as np

from apps.planner import errors
from apps.planner.route_cache import RouteLookup
from apps.stations.index import StationIndex
from apps.stations.selectors import StationRecord
from common.timing import StageTimer
from engine import errors as engine_errors
from engine.corridor import CorridorHit, RouteLine
from engine.domain import Gap, Purchase, StopOption, VehicleProfile
from engine.geo import encode_polyline
from engine.money import price_text, to_cents, to_gallons
from providers.ports import LatLng, Route, RoutingProvider

GEOMETRY_DIGITS = 5
ALTERNATIVE_WINDOW_MILES = 3.0
MAX_ALTERNATIVES = 3
PRICE_DATA_NOTE = "as supplied in the assessment CSV; no date or fuel type in the file"


@dataclass(frozen=True, slots=True)
class PlanContext:
    plan_id: str
    trip_labels: tuple[str, str]
    vehicle: VehicleProfile
    start_fuel_miles: float
    corridor_miles: float
    algorithm: str
    map_url: str
    timer: StageTimer


@dataclass(frozen=True, slots=True)
class RouteView:
    route: Route
    line: RouteLine
    provider: RoutingProvider
    lookup: RouteLookup


def plan_body(
    context: PlanContext,
    view: RouteView,
    index: StationIndex,
    stops: Sequence[tuple[CorridorHit, StopOption, Purchase]],
    corridor_hits: Sequence[CorridorHit],
    warnings: list[str],
) -> dict[str, Any]:
    mpg = Decimal(context.vehicle.mpg)
    fuel_stops = []
    spent, bought, detour_miles = Decimal(0), Decimal(0), Decimal(0)
    for sequence, (hit, option, purchase) in enumerate(stops, start=1):
        record = index.records[hit.station_index]
        gallons = Decimal(purchase.miles) / mpg
        cost = to_cents(gallons * record.price)
        spent += cost
        bought += gallons
        detour_miles += Decimal(str(round(2 * option.detour_miles, 1)))
        fuel_stops.append(
            {
                "sequence": sequence,
                "station": _station(record),
                "map_point": _point(view.line, hit.route_index),
                "position_precision": "city",
                "position_confidence": record.confidence,
                "mile_marker": round(hit.mile, 1),
                "distance_from_route_miles": round(option.detour_miles, 1),
                "detour_fuel_budgeted_miles": round(2 * option.detour_miles, 1),
                "position_margin_miles": round(option.margin_miles, 1),
                "price_per_gallon": price_text(record.price),
                **_price_range(record),
                "gallons": str(to_gallons(gallons)),
                "cost": str(cost),
                "alternatives": _alternatives(hit, corridor_hits, index),
            }
        )

    used = (Decimal(str(round(view.route.distance_miles, 1))) + detour_miles) / mpg
    if bought:
        basis, unit_price = "average_paid", spent / bought
    else:
        prices = [index.records[h.station_index].price for h in corridor_hits]
        basis = "corridor_median" if prices else "dataset_median"
        unit_price = median(prices) if prices else index.median_price
    return {
        "plan_id": context.plan_id,
        "start": {"label": context.trip_labels[0]},
        "finish": {"label": context.trip_labels[1]},
        "route": route_summary(view),
        "fuel_stops": fuel_stops,
        "totals": {
            "fuel_cost_usd": str(to_cents(spent)),
            "trip_fuel_cost_usd": str(to_cents(used * unit_price)),
            "trip_fuel_price_basis": basis,
            "gallons_purchased": str(to_gallons(bought)),
            "gallons_used": str(to_gallons(used)),
            "stops": len(fuel_stops),
        },
        "assumptions": _assumptions(context),
        "map_url": context.map_url,
        "warnings": warnings,
        "attribution": view.provider.attribution,
        "meta": {
            "provider": view.provider.name,
            "routing_api_calls": view.lookup.upstream_calls,
            "geocoding_api_calls": 0,
            "cache_hit": view.lookup.cache_hit,
            "stations_in_corridor": len(corridor_hits),
            "timings_ms": context.timer.timings_ms,
        },
    }


def zero_distance(context: PlanContext, point: LatLng) -> dict[str, Any]:
    coordinates = [[round(point.lng, GEOMETRY_DIGITS), round(point.lat, GEOMETRY_DIGITS)]] * 2
    return {
        "plan_id": context.plan_id,
        "start": {"label": context.trip_labels[0]},
        "finish": {"label": context.trip_labels[1]},
        "route": {
            "distance_miles": 0.0,
            "duration_hours": 0.0,
            "geometry": {"type": "LineString", "coordinates": coordinates},
            "polyline": encode_polyline(np.array([[point.lat, point.lng]] * 2)),
            "bbox": [*coordinates[0], *coordinates[0]],
            "outside_usa_miles": 0.0,
            "via_points": [],
        },
        "fuel_stops": [],
        "totals": {
            "fuel_cost_usd": "0.00",
            "trip_fuel_cost_usd": "0.00",
            "trip_fuel_price_basis": "dataset_median",
            "gallons_purchased": "0.000",
            "gallons_used": "0.000",
            "stops": 0,
        },
        "assumptions": _assumptions(context),
        "map_url": context.map_url,
        "warnings": ["same_start_and_finish"],
        "attribution": "Map data © OpenStreetMap contributors",
        "meta": {
            "provider": None,
            "routing_api_calls": 0,
            "geocoding_api_calls": 0,
            "cache_hit": False,
            "stations_in_corridor": 0,
            "timings_ms": context.timer.timings_ms,
        },
    }


def route_summary(view: RouteView) -> dict[str, Any]:
    lat, lng = view.route.lat, view.route.lng
    coordinates = np.round(np.column_stack([lng, lat]), GEOMETRY_DIGITS)
    return {
        "distance_miles": round(view.route.distance_miles, 1),
        "duration_hours": round(view.route.duration_hours, 2),
        "geometry": {"type": "LineString", "coordinates": coordinates.tolist()},
        "polyline": encode_polyline(np.column_stack([lat, lng])),
        "bbox": [
            round(float(lng.min()), GEOMETRY_DIGITS),
            round(float(lat.min()), GEOMETRY_DIGITS),
            round(float(lng.max()), GEOMETRY_DIGITS),
            round(float(lat.max()), GEOMETRY_DIGITS),
        ],
        "outside_usa_miles": round(view.line.outside_us_miles, 1),
        "via_points": [
            [round(p.lng, GEOMETRY_DIGITS), round(p.lat, GEOMETRY_DIGITS)] for p in view.lookup.via
        ],
    }


def no_feasible_plan(
    context: PlanContext, view: RouteView, gaps: list[Gap], warnings: list[str]
) -> errors.Problem:
    first = gaps[0]
    more = f" and {len(gaps) - 1} more stretch(es)" if len(gaps) > 1 else ""
    return errors.NoFeasiblePlan(
        f"The price list has no reachable station between mile {first.from_mile:.1f} and "
        f"mile {first.to_mile:.1f}{more}.",
        gaps=[
            {
                "from_mile": round(gap.from_mile, 1),
                "to_mile": round(gap.to_mile, 1),
                "from_point": _point_at_mile(view.line, gap.from_mile),
                "to_point": _point_at_mile(view.line, gap.to_mile),
            }
            for gap in gaps
        ],
        route=route_summary(view),
        map_url=context.map_url,
        warnings=warnings,
        attribution=view.provider.attribution,
        meta=_problem_meta(view),
    )


def route_leaves_usa(context: PlanContext, view: RouteView, warnings: list[str]) -> errors.Problem:
    miles = view.line.outside_us_miles
    return errors.RouteLeavesUsa(
        f"The driving route runs {miles:.0f} miles through Canada or Mexico and no US-only "
        "route was found; the price file only covers US stations. Try a start or finish "
        "further from the border.",
        route=route_summary(view),
        warnings=warnings,
        attribution=view.provider.attribution,
        meta=_problem_meta(view),
    )


def _problem_meta(view: RouteView) -> dict[str, Any]:
    return {
        "provider": view.provider.name,
        "routing_api_calls": view.lookup.upstream_calls,
        "cache_hit": view.lookup.cache_hit,
    }


def insufficient_start_fuel(
    context: PlanContext, record: StationRecord, exc: engine_errors.InsufficientStartFuel
) -> errors.Problem:
    return errors.InsufficientStartFuel(
        f"With {context.start_fuel_miles:g} miles of fuel the first reachable station, at mile "
        f"{exc.mile:.1f}, needs {exc.needed_miles} miles.",
        first_station=_station(record),
        mile_marker=round(exc.mile, 1),
        needed_start_fuel_miles=exc.needed_miles,
    )


def _assumptions(context: PlanContext) -> dict[str, Any]:
    return {
        "max_range_miles": context.vehicle.max_range_miles,
        "mpg": context.vehicle.mpg,
        "reserve_miles": context.vehicle.reserve_miles,
        "start_fuel_miles": context.start_fuel_miles,
        "corridor_base_miles": context.corridor_miles,
        "optimizer": context.algorithm,
        "end_fuel": "reserve, plus any unused position margin",
        "price_data": PRICE_DATA_NOTE,
    }


def _station(record: StationRecord) -> dict[str, Any]:
    return {
        "opis_id": record.opis_id,
        "name": record.name,
        "address": record.address,
        "city": record.city,
        "state": record.state,
    }


def _price_range(record: StationRecord) -> dict[str, Any]:
    if record.price_max == record.price:
        return {}
    return {"price_range_in_file": [price_text(record.price), price_text(record.price_max)]}


def _alternatives(
    chosen: CorridorHit, hits: Sequence[CorridorHit], index: StationIndex
) -> list[dict[str, Any]]:
    """Other stations a few miles either side, for a driver who prefers a known brand."""
    nearby = [
        hit
        for hit in hits
        if hit.station_index != chosen.station_index
        and abs(hit.mile - chosen.mile) <= ALTERNATIVE_WINDOW_MILES
    ]
    nearby.sort(key=lambda h: (index.records[h.station_index].price, h.distance_mi))
    return [
        {
            "opis_id": index.records[hit.station_index].opis_id,
            "name": index.records[hit.station_index].name,
            "city": index.records[hit.station_index].city,
            "mile_marker": round(hit.mile, 1),
            "price_per_gallon": price_text(index.records[hit.station_index].price),
        }
        for hit in nearby[:MAX_ALTERNATIVES]
    ]


def _point(line: RouteLine, route_index: int) -> dict[str, float]:
    return {
        "lat": round(float(line.lat[route_index]), GEOMETRY_DIGITS),
        "lng": round(float(line.lng[route_index]), GEOMETRY_DIGITS),
    }


def _point_at_mile(line: RouteLine, mile: float) -> list[float]:
    """[lng, lat] like GeoJSON, interpolated along the route."""
    lat = float(np.interp(mile, line.miles, line.lat))
    lng = float(np.interp(mile, line.miles, line.lng))
    return [round(lng, GEOMETRY_DIGITS), round(lat, GEOMETRY_DIGITS)]
