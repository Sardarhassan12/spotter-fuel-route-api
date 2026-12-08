"""Optimiser and corridor failure modes found by break-testing (ALG-1 to ALG-7)."""

from decimal import Decimal

import numpy as np
import pytest
from scipy.spatial import cKDTree

from engine.corridor import build_route_line, find_hits
from engine.domain import StopOption, VehicleProfile
from engine.errors import InsufficientStartFuel, NoFeasiblePlan
from engine.geo import unit_vectors
from engine.money import to_cents
from engine.optimizer import plan_fuel_stops
from tests.support.greedy import greedy_plan

pytestmark = pytest.mark.adversarial

VEHICLE = VehicleProfile(max_range_miles=500, mpg=10)
CORRIDOR = {"base_miles": 2.0, "max_uncertainty_miles": 10.0, "pass_split_miles": 20.0}


def lowest_fuel(options, purchases, route_miles, start_fuel):
    """Worst-case fuel on arrival anywhere, charging each stop its detour and margin twice.

    purchases are (option index, miles bought) in route order.
    """
    fuel, mile, off_route, lowest = float(start_fuel), 0.0, 0.0, float(start_fuel)
    for index, bought in purchases:
        stop = options[index]
        fuel -= stop.mile - mile + off_route + stop.off_route_miles
        lowest = min(lowest, fuel)
        fuel += bought
        mile, off_route = stop.mile, stop.off_route_miles
    fuel -= route_miles - mile + off_route
    return min(lowest, fuel)


def corridor_hits(lat, lng, provider_miles, stations):
    route = build_route_line(np.array(lat), np.array(lng), provider_miles)
    station_lat, station_lng = np.array(stations).T
    vectors = unit_vectors(station_lat, station_lng)
    return find_hits(route, cKDTree(vectors), vectors, np.zeros(len(stations)), **CORRIDOR)


def test_alg1_greedy_runs_dry_off_route_where_the_dp_plan_does_not():
    # Greedy buys exactly enough to reach the next cheaper station, so with the station a
    # few miles off the road every such leg ends below zero. The DP budgets that distance.
    options = [
        StopOption(mile=300, price=3.0, detour_miles=2.0, margin_miles=3.0),
        StopOption(mile=700, price=2.5, detour_miles=2.0, margin_miles=3.0),
    ]
    greedy, _ = greedy_plan(options, 1000, VEHICLE, 500)
    dp = [(p.option_index, p.miles) for p in plan_fuel_stops(options, 1000, VEHICLE, 500)]
    assert lowest_fuel(options, greedy, 1000, 500) < 0
    assert lowest_fuel(options, dp, 1000, 500) >= 0


def test_alg3_a_gap_is_reported_not_bridged_by_a_wider_search():
    options = [StopOption(mile=400, price=3.0, detour_miles=0.0, margin_miles=0.0)]
    with pytest.raises(NoFeasiblePlan) as caught:
        plan_fuel_stops(options, 1200, VEHICLE, 500)
    assert [(g.from_mile, g.to_mile) for g in caught.value.gaps] == [(400.0, 1200.0)]


def test_alg4_start_fuel_short_of_the_first_station_names_it():
    # Key West to Miami: the first station on the route is 51.5 miles in.
    options = [StopOption(mile=51.5, price=3.1, detour_miles=0.5, margin_miles=1.0)]
    with pytest.raises(InsufficientStartFuel) as caught:
        plan_fuel_stops(options, 160, VEHICLE, 30)
    assert caught.value.option_index == 0
    assert caught.value.mile == 51.5
    assert caught.value.needed_miles == 53


def test_alg5_out_and_back_station_is_a_candidate_on_each_pass():
    # 1,000 miles out and back past one station at about miles 250 and 750: one candidate
    # per station would be infeasible; one per pass is feasible with two stops.
    hits = corridor_hits([38.8, 38.8, 38.8], [-100.0, -90.85, -100.0], 1000.0, [(38.8, -95.4)])
    assert len(hits) == 2
    options = [StopOption(h.mile, 3.0, h.distance_mi, 0.0) for h in hits]
    purchases = plan_fuel_stops(options, 1000.0, VEHICLE, 500)
    assert [p.option_index for p in purchases] == [0, 1]


def test_alg6_station_behind_the_start_sits_at_mile_zero_with_its_full_detour():
    (hit,) = corridor_hits([38.8, 38.8], [-98.0, -96.0], 108.0, [(38.8, -98.02)])
    assert hit.mile == 0.0
    assert hit.distance_mi == pytest.approx(1.08, abs=0.05)


def test_alg7_money_is_decimal_and_rounds_half_up():
    # Float rounding gives 2.67 here; seven float stop costs summed to 899.3568...
    assert round(2.675, 2) == 2.67
    assert to_cents(Decimal("2.675")) == Decimal("2.68")
    lines = [to_cents(Decimal(g) * Decimal(p)) for g, p in [("30.4", "3.066"), ("29.1", "2.812")]]
    assert sum(lines) == Decimal("175.04")
