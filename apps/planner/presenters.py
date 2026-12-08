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
# The starting tank is priced like a fill-up at a station this close to the start.
ORIGIN_WINDOW_MILES = 25.0
PRICE_DATA_NOTE = "as supplied in the assessment CSV; no date or fuel type in the file"


@dataclass(frozen=True, slots=True)
class PlanContext:
    plan_id: str
    trip_labels: tuple[str, str]
    state_assumed: tuple[bool, bool]
    strict: bool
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


@dataclass(frozen=True, slots=True)
class EstimatedStop:
    """Fuel bought where the price file has no reachable station (best-effort plans).

    Priced at the nearest listed station's price, which is an estimate and says so.
    """

    mile: float
    route_index: int
    station_index: int
    distance_mi: float


def plan_body(
    context: PlanContext,
    view: RouteView,
    index: StationIndex,
    stops: Sequence[tuple[CorridorHit, StopOption, Purchase]],
    corridor_hits: Sequence[CorridorHit],
    warnings: list[str],
    estimated: Sequence[tuple[EstimatedStop, Purchase]] = (),
    gaps: Sequence[Gap] = (),
) -> dict[str, Any]:
    mpg = Decimal(context.vehicle.mpg)
    entries: list[tuple[float, Decimal, dict[str, Any]]] = []
    spent, bought, detour_miles, estimated_spent = Decimal(0), Decimal(0), Decimal(0), Decimal(0)
    for hit, option, purchase in stops:
        record = index.records[hit.station_index]
        gallons = Decimal(purchase.miles) / mpg
        cost = to_cents(gallons * record.price)
        spent += cost
        bought += gallons
        detour_miles += Decimal(str(round(2 * option.detour_miles, 1)))
        entries.append(
            (
                hit.mile,
                record.price,
                {
                    "kind": "listed",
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
                },
            )
        )
    for stop, purchase in estimated:
        nearest = index.records[stop.station_index]
        gallons = Decimal(purchase.miles) / mpg
        cost = to_cents(gallons * nearest.price)
        spent += cost
        estimated_spent += cost
        bought += gallons
        entries.append(
            (
                stop.mile,
                nearest.price,
                {
                    "kind": "estimated",
                    "station": None,
                    "map_point": _point(view.line, stop.route_index),
                    "mile_marker": round(stop.mile, 1),
                    "price_per_gallon": price_text(nearest.price),
                    "price_basis": "nearest_listed_station",
                    "nearest_listed_station": {
                        **_station(nearest),
                        "distance_miles": round(stop.distance_mi, 1),
                    },
                    "gallons": str(to_gallons(gallons)),
                    "cost": str(cost),
                    "note": "no station in the price file is reachable here; buy at any "
                    "station on the road, this cost is an estimate",
                },
            )
        )
    entries.sort(key=lambda entry: entry[0])
    fuel_stops = [
        {"sequence": sequence, **body} for sequence, (_, _, body) in enumerate(entries, start=1)
    ]

    used = (Decimal(str(round(view.route.distance_miles, 1))) + detour_miles) / mpg
    paid = [price for _, price, _ in entries]
    tanks = _tanks(context, index, corridor_hits, paid, bought, used)
    totals = _totals(spent, bought, used, tanks, len(fuel_stops))
    totals["estimated_fuel_cost_usd"] = str(to_cents(estimated_spent))
    totals["includes_estimates"] = bool(estimated)
    return {
        "plan_id": context.plan_id,
        **_endpoints(context),
        "route": route_summary(view),
        "fuel_stops": fuel_stops,
        "coverage_gaps": [_gap(view.line, gap) for gap in gaps],
        "totals": totals,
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
        **_endpoints(context),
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
        "coverage_gaps": [],
        "totals": {
            **_totals(Decimal(0), Decimal(0), Decimal(0), _Tanks.empty(), 0),
            "estimated_fuel_cost_usd": "0.00",
            "includes_estimates": False,
        },
        "assumptions": _assumptions(context),
        "map_url": context.map_url,
        "warnings": [
            *(
                f"{name}_state_assumed"
                for name, assumed in zip(("start", "finish"), context.state_assumed, strict=True)
                if assumed
            ),
            "same_start_and_finish",
        ],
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


@dataclass(frozen=True, slots=True)
class _Tanks:
    """Fuel already in the tank at the start, and what is left at the finish."""

    start_gallons: Decimal
    start_price: Decimal
    start_basis: str
    end_gallons: Decimal
    end_price: Decimal

    @classmethod
    def empty(cls) -> "_Tanks":
        return cls(Decimal(0), Decimal(0), "none", Decimal(0), Decimal(0))


def _tanks(
    context: PlanContext,
    index: StationIndex,
    corridor_hits: Sequence[CorridorHit],
    paid: Sequence[Decimal],
    bought: Decimal,
    used: Decimal,
) -> _Tanks:
    """Price the starting tank like fuel bought at the origin, and credit what is left.

    The starting tank is valued at the cheapest station within ORIGIN_WINDOW_MILES of
    the start, as if the driver had filled up there; failing that at the first stop's
    price, then the corridor median, then the file's median. Fuel left at the finish
    is the last fuel bought, so it is credited at the last stop's price.
    """
    mpg = Decimal(context.vehicle.mpg)
    start_gallons = Decimal(str(context.start_fuel_miles)) / mpg
    near_origin = [
        index.records[h.station_index].price for h in corridor_hits if h.mile <= ORIGIN_WINDOW_MILES
    ]
    if near_origin:
        start_price, basis = min(near_origin), "origin_station"
    elif paid:
        start_price, basis = paid[0], "first_stop"
    elif corridor_hits:
        start_price = median(index.records[h.station_index].price for h in corridor_hits)
        basis = "corridor_median"
    else:
        start_price, basis = index.median_price, "dataset_median"
    end_gallons = max(Decimal(0), start_gallons + bought - used)
    end_price = paid[-1] if paid else start_price
    return _Tanks(start_gallons, start_price, basis, end_gallons, end_price)


def _totals(
    spent: Decimal, bought: Decimal, used: Decimal, tanks: _Tanks, stops: int
) -> dict[str, Any]:
    """total = starting tank + purchases - fuel left at the finish: every gallon burned.

    Each part is rounded to the cent first, so the three published figures add up.
    """
    start_value = to_cents(tanks.start_gallons * tanks.start_price)
    end_value = to_cents(tanks.end_gallons * tanks.end_price)
    purchased = to_cents(spent)
    return {
        "total_fuel_cost_usd": str(start_value + purchased - end_value),
        "purchased_fuel_cost_usd": str(purchased),
        "start_tank": {
            "gallons": str(to_gallons(tanks.start_gallons)),
            "price_per_gallon": price_text(tanks.start_price),
            "price_basis": tanks.start_basis,
            "value_usd": str(start_value),
        },
        "end_tank": {
            "gallons": str(to_gallons(tanks.end_gallons)),
            "price_per_gallon": price_text(tanks.end_price),
            "value_usd": str(end_value),
        },
        "gallons_used": str(to_gallons(used)),
        "gallons_purchased": str(to_gallons(bought)),
        "stops": stops,
    }


def _endpoints(context: PlanContext) -> dict[str, Any]:
    return {
        name: {"label": label, "state_assumed": assumed}
        for name, label, assumed in zip(
            ("start", "finish"), context.trip_labels, context.state_assumed, strict=True
        )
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
        gaps=[_gap(view.line, gap) for gap in gaps],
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
        "strict": context.strict,
        "optimizer": context.algorithm,
        "end_fuel": "reserve, plus any unused position margin",
        "total_fuel_cost": (
            "every gallon burned: the starting tank priced at the cheapest station within "
            f"{ORIGIN_WINDOW_MILES:g} route miles of the start (else the first stop), plus "
            "purchases, minus fuel left at the finish at the last stop's price"
        ),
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


def _gap(line: RouteLine, gap: Gap) -> dict[str, Any]:
    return {
        "from_mile": round(gap.from_mile, 1),
        "to_mile": round(gap.to_mile, 1),
        "from_point": _point_at_mile(line, gap.from_mile),
        "to_point": _point_at_mile(line, gap.to_mile),
    }


def _point_at_mile(line: RouteLine, mile: float) -> list[float]:
    """[lng, lat] like GeoJSON, interpolated along the route."""
    lat = float(np.interp(mile, line.miles, line.lat))
    lng = float(np.interp(mile, line.miles, line.lng))
    return [round(lng, GEOMETRY_DIGITS), round(lat, GEOMETRY_DIGITS)]
