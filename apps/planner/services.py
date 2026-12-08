"""plan_trip(): resolve, route, find stations, optimise. Orchestration only.

The algorithms live in engine/, vendor calls in providers/, and the response shape in
presenters.py; this module wires them together, times each stage and caches results.
"""

import json
import logging
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import cache
from typing import Any

import numpy as np
import shapely
from django.conf import settings
from django.core.cache import cache as django_cache
from django.urls import reverse
from django.utils.crypto import salted_hmac

from apps.planner import errors, map_tokens, presenters
from apps.planner.locations import Location, resolve_location
from apps.planner.route_cache import FetchedRoute, cached_route, consume_budget
from apps.stations import index as station_index
from apps.stations.index import StationIndex
from common.timing import StageTimer
from engine import border
from engine import errors as engine_errors
from engine.corridor import CorridorHit, RouteLine, build_route_line, find_hits
from engine.domain import Gap, Purchase, StopOption, VehicleProfile
from engine.geo import miles_for_chord, unit_vectors
from engine.optimizer import plan_fuel_stops
from providers.errors import ProviderError
from providers.factory import ProviderChoice, choose_provider
from providers.ports import LatLng, Route, RoutingProvider

logger = logging.getLogger(__name__)

ALGORITHM = "dp-1mi-safe"
# Part of every plan id: changing the algorithm must not serve plans cached by the old one.
ALGORITHM_VERSION = "2"
# Best-effort plans: stand-in stops inside a coverage gap, and their optimiser price per
# gallon, far above any real price so they are used only to cross the gap.
GAP_STOP_STEP_MILES = 10.0
# Fuel kept in hand when a stand-in is placed where the tank would run low: covers the
# detour and position margins of the listed station before the gap.
GAP_STAND_IN_SLACK_MILES = 25
GAP_PENALTY_PRICE = 100.0


@dataclass(frozen=True, slots=True)
class PlanRequest:
    start: str | dict[str, float]
    finish: str | dict[str, float]
    start_fuel_miles: float | None = None
    corridor_miles: float | None = None
    strict: bool = False


@dataclass(frozen=True, slots=True)
class Trip:
    """A fully resolved request: what a plan id and a map token are derived from."""

    start: Location
    finish: Location
    start_fuel_miles: float
    corridor_miles: float
    # True: answer 422 no_feasible_plan at a coverage gap instead of estimating a stop.
    strict: bool = False

    def payload(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "Trip":
        return cls(
            start=Location(**payload["start"]),
            finish=Location(**payload["finish"]),
            start_fuel_miles=float(payload["start_fuel_miles"]),
            corridor_miles=float(payload["corridor_miles"]),
            strict=bool(payload.get("strict", False)),
        )


@dataclass(frozen=True, slots=True)
class PlanResult:
    body: dict[str, Any]
    timer: StageTimer


def plan_trip(request: PlanRequest) -> PlanResult:
    timer = StageTimer()
    with timer.stage("geocode"):
        start = resolve_location(request.start, "start")
        finish = resolve_location(request.finish, "finish")
    fuel = settings.FUEL
    trip = Trip(
        start=_rounded(start),
        finish=_rounded(finish),
        start_fuel_miles=(
            fuel["DEFAULT_START_FUEL_MILES"]
            if request.start_fuel_miles is None
            else request.start_fuel_miles
        ),
        corridor_miles=(
            fuel["CORRIDOR_BASE_MILES"]
            if request.corridor_miles is None
            else request.corridor_miles
        ),
        strict=request.strict,
    )
    return plan_for(trip, timer)


def plan_for(trip: Trip, timer: StageTimer | None = None) -> PlanResult:
    """Plan a resolved trip, serving the cached plan when the inputs and prices match."""
    timer = timer or StageTimer()
    index = _index()
    plan_id = make_plan_id(trip, index.batch_sha256)
    cached = django_cache.get(f"plan:{plan_id}")
    if cached is not None:
        cached["meta"] = {**cached["meta"], "routing_api_calls": 0, "cache_hit": True}
        cached["meta"]["timings_ms"] = timer.timings_ms
        return PlanResult(cached, timer)

    body = _compute(trip, plan_id, index, timer)
    ttl = settings.PLANNER["PLAN_CACHE_TTL"]
    body["expires_at"] = _utc_iso(datetime.now(UTC) + timedelta(seconds=ttl))
    django_cache.set(f"plan:{plan_id}", body, timeout=ttl)
    logger.info(
        "plan computed",
        extra={
            "plan_id": plan_id,
            "distance_miles": body["route"]["distance_miles"],
            "stops": body["totals"]["stops"],
            "provider": body["meta"]["provider"],
            "routing_api_calls": body["meta"]["routing_api_calls"],
            "timings_ms": timer.timings_ms,
        },
    )
    return PlanResult(body, timer)


def cached_plan(plan_id: str) -> dict[str, Any] | None:
    plan: dict[str, Any] | None = django_cache.get(f"plan:{plan_id}")
    return plan


def make_plan_id(trip: Trip, batch_sha256: str) -> str:
    """HMAC of the resolved request, the price batch and the algorithm version.

    Including the batch means a re-import never serves yesterday's prices from cache.
    """
    canonical = json.dumps(
        {"trip": trip.payload(), "batch": batch_sha256, "algorithm": ALGORITHM_VERSION},
        sort_keys=True,
        separators=(",", ":"),
    )
    secret = settings.PLANNER["PLAN_ID_SECRET"] or None
    digest = salted_hmac("planner.plan-id", canonical, secret=secret, algorithm="sha256")
    return f"fp_{digest.hexdigest()[:24]}"


def map_url_for(trip: Trip) -> str:
    return reverse("planner:map", args=[map_tokens.make_token(trip.payload())])


def _compute(trip: Trip, plan_id: str, index: StationIndex, timer: StageTimer) -> dict[str, Any]:
    fuel = settings.FUEL
    vehicle = VehicleProfile(fuel["MAX_RANGE_MILES"], fuel["MPG"], fuel["RESERVE_MILES"])
    context = presenters.PlanContext(
        plan_id=plan_id,
        trip_labels=(trip.start.label, trip.finish.label),
        state_assumed=(trip.start.state_assumed, trip.finish.state_assumed),
        strict=trip.strict,
        vehicle=vehicle,
        start_fuel_miles=trip.start_fuel_miles,
        corridor_miles=trip.corridor_miles,
        algorithm=ALGORITHM,
        map_url=map_url_for(trip),
        timer=timer,
    )
    a, b = LatLng(trip.start.lat, trip.start.lng), LatLng(trip.finish.lat, trip.finish.lng)
    if a == b:
        # Same point after rounding: nothing to route and nothing to buy.
        return presenters.zero_distance(context, a)

    choice = _provider()
    config = {**settings.ROUTING, "ROUTE_CACHE_TTL": settings.PLANNER["ROUTE_CACHE_TTL"]}
    with timer.stage("route"):
        lookup = cached_route(
            choice.provider.name, a, b, lambda: _fetch_route(choice.provider, a, b, config), config
        )
    route = lookup.route
    warnings = [*_location_warnings(trip), *choice.warnings]
    if lookup.via:
        warnings.append("route_rerouted_inside_usa")

    with timer.stage("corridor"):
        line = build_route_line(route.lat, route.lng, route.distance_miles)
        hits = _eligible_hits(line, index, trip.corridor_miles)
        options_hits = cheapest_per_mile(hits, index)
        options = [_stop_option(hit, index) for hit in options_hits]

    route_view = presenters.RouteView(route, line, choice.provider, lookup)
    if _leaves_usa(line):
        # Stations abroad are not in the price file and fuel bought there is not
        # comparable, so a plan through Canada or Mexico is not one we can stand behind.
        warnings.append("route_outside_usa")
        raise presenters.route_leaves_usa(context, route_view, warnings)
    estimated: list[tuple[presenters.EstimatedStop, Purchase]] = []
    gaps: list[Gap] = []
    with timer.stage("optimize"):
        try:
            purchases = plan_fuel_stops(
                options, route.distance_miles, vehicle, trip.start_fuel_miles
            )
        except engine_errors.NoFeasiblePlan as exc:
            if trip.strict:
                raise presenters.no_feasible_plan(context, route_view, exc.gaps, warnings) from exc
            gaps = exc.gaps
            try:
                purchases, estimated = _best_effort(
                    options, line, index, gaps, route.distance_miles, vehicle, trip.start_fuel_miles
                )
            except engine_errors.DomainError as inner:
                # Too little starting fuel even for a stand-in: the strict answer is right.
                raise presenters.no_feasible_plan(context, route_view, gaps, warnings) from inner
            warnings.append("coverage_gaps_estimated")
        except engine_errors.InsufficientStartFuel as exc:
            first = options_hits[exc.option_index]
            raise presenters.insufficient_start_fuel(
                context, index.records[first.station_index], exc
            ) from exc

    return presenters.plan_body(
        context,
        route_view,
        index,
        stops=[(options_hits[p.option_index], options[p.option_index], p) for p in purchases],
        corridor_hits=hits,
        warnings=warnings,
        estimated=estimated,
        gaps=gaps,
    )


def _best_effort(
    options: list[StopOption],
    line: RouteLine,
    index: StationIndex,
    gaps: list[Gap],
    route_miles: float,
    vehicle: VehicleProfile,
    start_fuel_miles: float,
) -> tuple[list[Purchase], list[tuple[presenters.EstimatedStop, Purchase]]]:
    """Plan across coverage gaps with stand-in stops priced as a last resort.

    Stand-ins sit on the route inside each gap at a penalty price no real station comes
    near, so the optimiser buys the least it can there: just enough to reach the next
    listed station. The response prices those gallons at the nearest listed station
    and marks them as estimates.

    The optimiser has no per-stop cost, so many stand-ins would let it split a top-up
    into several small ones. The first layout therefore puts one stand-in where the
    tank would run low and then one per tankful; a 10-mile grid is the fallback.
    """
    sparse = _sparse_gap_miles(gaps, vehicle.max_range_miles, start_fuel_miles)
    try:
        return _plan_with_stand_ins(
            options, line, index, sparse, route_miles, vehicle, start_fuel_miles
        )
    except engine_errors.DomainError:
        dense = _dense_gap_miles(gaps)
        return _plan_with_stand_ins(
            options, line, index, dense, route_miles, vehicle, start_fuel_miles
        )


def _plan_with_stand_ins(
    options: list[StopOption],
    line: RouteLine,
    index: StationIndex,
    gap_miles: list[float],
    route_miles: float,
    vehicle: VehicleProfile,
    start_fuel_miles: float,
) -> tuple[list[Purchase], list[tuple[presenters.EstimatedStop, Purchase]]]:
    stand_ins = [_estimated_stop(line, index, mile) for mile in gap_miles]
    merged = sorted(
        [(o.mile, o, i) for i, o in enumerate(options)]
        + [
            (s.mile, StopOption(s.mile, GAP_PENALTY_PRICE, 0.0, 0.0), len(options) + k)
            for k, s in enumerate(stand_ins)
        ],
        key=lambda item: (item[0], item[2]),
    )
    plan = plan_fuel_stops([o for _, o, _ in merged], route_miles, vehicle, start_fuel_miles)
    listed, estimated = [], []
    for purchase in plan:
        source = merged[purchase.option_index][2]
        if source < len(options):
            listed.append(Purchase(source, purchase.miles))
        else:
            estimated.append((stand_ins[source - len(options)], purchase))
    return listed, estimated


def _sparse_gap_miles(gaps: list[Gap], capacity: int, start_fuel: float) -> list[float]:
    """Where the tank runs low inside each gap, then every tankful after that."""
    miles: list[float] = []
    step = capacity - GAP_STAND_IN_SLACK_MILES
    for gap in gaps:
        fuel = start_fuel if gap.from_mile == 0 else capacity
        mile = gap.from_mile + fuel - GAP_STAND_IN_SLACK_MILES
        found = False
        while gap.from_mile < mile < gap.to_mile:
            miles.append(mile)
            found = True
            mile += step
        if not found:
            miles.append((gap.from_mile + gap.to_mile) / 2)
    return miles


def _dense_gap_miles(gaps: list[Gap]) -> list[float]:
    miles: list[float] = []
    for gap in gaps:
        inside = np.arange(gap.from_mile + GAP_STOP_STEP_MILES, gap.to_mile, GAP_STOP_STEP_MILES)
        miles.extend(inside.tolist() or [(gap.from_mile + gap.to_mile) / 2])
    return miles


def _estimated_stop(line: RouteLine, index: StationIndex, mile: float) -> presenters.EstimatedStop:
    route_index = min(int(np.searchsorted(line.miles, mile)), len(line.miles) - 1)
    vector = unit_vectors([line.lat[route_index]], [line.lng[route_index]])
    chord, station = index.tree.query(vector[0])
    return presenters.EstimatedStop(
        mile=float(line.miles[route_index]),
        route_index=route_index,
        station_index=int(station),
        distance_mi=float(miles_for_chord(chord)),
    )


def _location_warnings(trip: Trip) -> list[str]:
    return [
        f"{field}_state_assumed"
        for field, location in (("start", trip.start), ("finish", trip.finish))
        if location.state_assumed
    ]


def _leaves_usa(line: RouteLine) -> bool:
    limit: float = settings.FUEL["OUTSIDE_USA_WARN_MILES"]
    return line.outside_us_miles > limit


def _fetch_route(
    provider: RoutingProvider, a: LatLng, b: LatLng, config: dict[str, Any]
) -> FetchedRoute:
    """One routing call, plus one more through a US waypoint if the route leaves the US.

    Never more than two calls. The second is kept only if it spends fewer miles abroad;
    either way the caller sees how many calls were made.
    """
    first = _simplified(provider.route(a, b))
    line = build_route_line(first.lat, first.lng, first.distance_miles)
    if not _leaves_usa(line):
        return FetchedRoute(first)
    waypoint = border.bypass_waypoint(line)
    if waypoint is None:
        return FetchedRoute(first)
    via = LatLng(round(waypoint[0], 4), round(waypoint[1], 4))
    consume_budget(config)
    try:
        second = _simplified(provider.route(a, b, via=(via,)))
    except ProviderError as exc:
        logger.warning("border detour failed", extra={"error": type(exc).__name__})
        return FetchedRoute(first, calls=2)
    second_line = build_route_line(second.lat, second.lng, second.distance_miles)
    if second_line.outside_us_miles < line.outside_us_miles:
        return FetchedRoute(second, calls=2, via=(via,))
    return FetchedRoute(first, calls=2)


def _eligible_hits(
    line: RouteLine, index: StationIndex, corridor_miles: float
) -> list[CorridorHit]:
    fuel = settings.FUEL
    hits = find_hits(
        line,
        index.tree,
        index.vectors,
        index.uncertainty_mi,
        base_miles=corridor_miles,
        max_uncertainty_miles=fuel["CORRIDOR_MAX_UNCERTAINTY_MILES"],
        pass_split_miles=fuel["PASS_SPLIT_MILES"],
    )
    # Low-confidence cities have candidates hundreds of miles apart: never a stop.
    eligible = index.eligible(fuel["STOP_CONFIDENCE_MIN"])
    return [hit for hit in hits if eligible[hit.station_index]]


def cheapest_per_mile(hits: list[CorridorHit], index: StationIndex) -> list[CorridorHit]:
    """Keep one station per 1-mile bucket: the DP grid cannot tell them apart anyway.

    Ties: lower detour, then further along, then lower opis_id, so the choice does not
    depend on input order.
    """
    best: dict[int, tuple[tuple[Decimal, float, float, int], CorridorHit]] = {}
    for hit in hits:
        record = index.records[hit.station_index]
        rank = (record.price, hit.distance_mi, -hit.mile, record.opis_id)
        bucket = int(hit.mile)
        if bucket not in best or rank < best[bucket][0]:
            best[bucket] = (rank, hit)
    return [hit for _, (_, hit) in sorted(best.items())]


def _stop_option(hit: CorridorHit, index: StationIndex) -> StopOption:
    record = index.records[hit.station_index]
    margin = min(record.uncertainty_mi, settings.FUEL["POSITION_MARGIN_CAP_MILES"])
    return StopOption(
        mile=hit.mile, price=float(record.price), detour_miles=hit.distance_mi, margin_miles=margin
    )


def _simplified(route: Route) -> Route:
    """Drop points that change the line by less than about 50 m before caching it."""
    line = shapely.LineString(np.column_stack([route.lng, route.lat]))
    coords = np.asarray(
        line.simplify(settings.FUEL["GEOMETRY_SIMPLIFY_DEGREES"], preserve_topology=False).coords
    )
    return Route(
        lat=np.ascontiguousarray(coords[:, 1]),
        lng=np.ascontiguousarray(coords[:, 0]),
        distance_miles=route.distance_miles,
        duration_hours=route.duration_hours,
    )


def _rounded(location: Location) -> Location:
    # Two decimals is about a kilometre: enough for routing, coarse enough to share cache
    # entries and to keep exact addresses out of tokens and keys.
    digits = settings.FUEL["COORD_PRECISION"]
    return Location(
        round(location.lat, digits),
        round(location.lng, digits),
        location.label,
        location.state_assumed,
    )


def _index() -> StationIndex:
    try:
        return station_index.get_index()
    except station_index.DataNotLoaded as exc:
        raise errors.DataNotLoaded(
            "No fuel prices are loaded; run the import_stations command."
        ) from exc


@cache
def _provider() -> ProviderChoice:
    """One provider and HTTP client per process, so TLS sessions are reused."""
    return choose_provider(settings.ROUTING, settings.HTTP_USER_AGENT)


def _utc_iso(moment: datetime) -> str:
    return moment.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
