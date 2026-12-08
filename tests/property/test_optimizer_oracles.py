"""Property tests: the production DP against exact and greedy oracles."""

import math
import random

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from engine.domain import StopOption, VehicleProfile
from engine.errors import InsufficientStartFuel, NoFeasiblePlan
from engine.optimizer import plan_fuel_stops
from tests.oracles import lp_optimum
from tests.support.greedy import greedy_plan

VEHICLE = VehicleProfile(max_range_miles=500, mpg=10)


@st.composite
def trips(draw, with_offsets=False):
    # Lengths are drawn in tenths of a mile, so every position sits on a 0.1-mile grid.
    # Raw floats produced stations at 6e-8 miles, which the oracles disagree about because
    # their reachability tolerances differ.
    route = draw(st.integers(min_value=500, max_value=25000)) / 10
    count = draw(st.integers(min_value=0, max_value=25))
    options = []
    for _ in range(count):
        detour = draw(st.floats(0, 8)) if with_offsets else 0.0
        margin = draw(st.floats(0, 10)) if with_offsets else 0.0
        mile = draw(st.integers(min_value=0, max_value=round(route * 10))) / 10
        price = round(draw(st.floats(2.6, 6.4)), 3)
        options.append(StopOption(mile, price, detour, margin))
    options.sort(key=lambda o: (o.mile, o.price))
    start = draw(st.sampled_from([0, 120, 250, 500]))
    return options, route, start


def cost(options, purchases):
    return sum(options[p.option_index].price * p.miles / VEHICLE.mpg for p in purchases)


@settings(max_examples=300, deadline=None)
@given(trips())
def test_greedy_equals_the_exact_lp(trip):
    options, route, start = trip
    exact = lp_optimum(options, route, VEHICLE, start)
    try:
        _, greedy_cost = greedy_plan(options, route, VEHICLE, start)
    except NoFeasiblePlan:
        assert exact is None
        return
    assert exact is not None
    assert greedy_cost == pytest.approx(exact, abs=1e-6)


@settings(max_examples=300, deadline=None)
@given(trips())
def test_dp_is_within_grid_error_of_the_lp_and_never_below_it(trip):
    options, route, start = trip
    exact = lp_optimum(options, route, VEHICLE, start)
    try:
        purchases = plan_fuel_stops(options, route, VEHICLE, start)
    except (NoFeasiblePlan, InsufficientStartFuel):
        # Integer legs can only make the DP stricter than the continuous LP.
        return
    assert exact is not None
    dp_cost = cost(options, purchases)
    stops = len(purchases) + 1
    assert dp_cost >= exact - 1e-6
    assert dp_cost <= exact + stops * 6.4 / VEHICLE.mpg + 1e-6


@settings(max_examples=300, deadline=None)
@given(trips(with_offsets=True), st.randoms(use_true_random=False))
def test_dp_plan_never_runs_dry_when_stations_shift_within_their_margin(trip, rng: random.Random):
    options, route, start = trip
    try:
        purchases = plan_fuel_stops(options, route, VEHICLE, start)
    except (NoFeasiblePlan, InsufficientStartFuel):
        return
    assert_never_dry(options, purchases, route, start, rng)


def assert_never_dry(options, purchases, route, start, rng):
    fuel, at, previous_offroute = float(start), 0.0, 0.0
    for purchase in purchases:
        option = options[purchase.option_index]
        true_mile = option.mile + rng.uniform(-1, 1) * option.margin_miles
        detour = rng.uniform(0, option.detour_miles)
        fuel -= abs(true_mile - at) + previous_offroute + detour
        assert fuel >= -1e-9
        fuel = min(VEHICLE.max_range_miles, fuel + purchase.miles)
        at, previous_offroute = true_mile, detour
    fuel -= abs(route - at) + previous_offroute
    assert fuel >= -1e-9
    assert math.isfinite(fuel)
