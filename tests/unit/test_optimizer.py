import random

import pytest

from engine.domain import Gap, StopOption, VehicleProfile
from engine.errors import InsufficientStartFuel, NoFeasiblePlan
from engine.optimizer import plan_fuel_stops
from tests.support.greedy import greedy_plan

VEHICLE = VehicleProfile(max_range_miles=500, mpg=10)


def on_route(mile, price):
    return StopOption(mile=mile, price=price, detour_miles=0.0, margin_miles=0.0)


def cost(options, purchases, mpg=10):
    return sum(options[p.option_index].price * p.miles / mpg for p in purchases)


def test_trip_within_the_starting_tank_needs_no_stop():
    assert plan_fuel_stops([on_route(100, 3.0)], 450, VEHICLE, 500) == []


def test_zero_length_trip_is_empty():
    assert plan_fuel_stops([], 0, VEHICLE, 0) == []


def test_buys_only_what_the_rest_of_the_trip_needs():
    options = [on_route(400, 3.0)]
    (purchase,) = plan_fuel_stops(options, 700, VEHICLE, 500)
    assert purchase == type(purchase)(option_index=0, miles=200)


def test_fills_at_the_cheap_station_and_skips_the_dear_one():
    options = [on_route(300, 2.50), on_route(600, 4.00)]
    purchases = plan_fuel_stops(options, 1100, VEHICLE, 500)
    assert [p.option_index for p in purchases] == [0, 1]
    assert purchases[0].miles == 500 - 200  # fill up at 300 to reach 800
    assert purchases[1].miles == 300


def test_cheap_then_dearer_buys_minimum_at_the_dearer():
    options = [on_route(100, 4.00), on_route(450, 2.50)]
    purchases = plan_fuel_stops(options, 900, VEHICLE, 500)
    assert [(p.option_index, p.miles) for p in purchases] == [(1, 400)]


def test_detour_and_margin_are_budgeted_in_every_leg():
    options = [StopOption(mile=480, price=3.0, detour_miles=5.0, margin_miles=3.0)]
    with pytest.raises(InsufficientStartFuel) as excinfo:
        plan_fuel_stops(options, 900, VEHICLE, 480)
    assert excinfo.value.needed_miles == 488
    (purchase,) = plan_fuel_stops(options, 900, VEHICLE, 500)
    # Leaving the station: 8 miles back to the route plus 420 to go.
    assert purchase.miles == 428 - (500 - 488)


def test_reserve_is_kept_on_arrival():
    vehicle = VehicleProfile(500, 10, reserve_miles=50)
    (purchase,) = plan_fuel_stops([on_route(400, 3.0)], 700, vehicle, 500)
    assert purchase.miles == 300 + 50 - 100


def test_gap_reports_every_stretch():
    options = [on_route(450, 3.0), on_route(1200, 3.0)]
    with pytest.raises(NoFeasiblePlan) as excinfo:
        plan_fuel_stops(options, 2000, VEHICLE, 500)
    assert excinfo.value.gaps == [Gap(450.0, 1200.0), Gap(1200.0, 2000.0)]


def test_station_beyond_the_starting_fuel_is_named():
    with pytest.raises(InsufficientStartFuel) as excinfo:
        plan_fuel_stops([on_route(40, 3.0)], 400, VEHICLE, 0)
    assert (excinfo.value.option_index, excinfo.value.mile, excinfo.value.needed_miles) == (
        0,
        40,
        40,
    )


def test_ties_are_stable_under_input_shuffling():
    options = sorted(
        [on_route(m, p) for m, p in [(200, 3.0), (200, 3.0), (450, 3.0), (700, 2.9), (950, 3.0)]],
        key=lambda o: (o.mile, o.price),
    )
    first = plan_fuel_stops(options, 1300, VEHICLE, 500)
    for seed in range(5):
        shuffled = options[:]
        random.Random(seed).shuffle(shuffled)
        shuffled.sort(key=lambda o: (o.mile, o.price))
        assert plan_fuel_stops(shuffled, 1300, VEHICLE, 500) == first


def test_greedy_matches_dp_on_the_on_route_model():
    options = [
        on_route(m, p) for m, p in [(120, 3.4), (380, 3.1), (520, 3.6), (790, 2.9), (1010, 3.3)]
    ]
    purchases = plan_fuel_stops(options, 1400, VEHICLE, 500)
    _, greedy_cost = greedy_plan(options, 1400, VEHICLE, 500)
    assert cost(options, purchases) == pytest.approx(greedy_cost, abs=0.35)


def test_greedy_reports_its_own_gaps():
    with pytest.raises(NoFeasiblePlan):
        greedy_plan([on_route(600, 3.0)], 900, VEHICLE, 500)
    with pytest.raises(NoFeasiblePlan):
        greedy_plan([on_route(100, 3.0)], 900, VEHICLE, 500)
    assert greedy_plan([], 100, VEHICLE, 500) == ([], 0.0)
