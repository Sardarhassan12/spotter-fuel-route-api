"""The textbook "next cheaper station, else fill up" rule (Khuller, Malekian, Mestre).

Optimal only when stations sit exactly on the route. Production does not use it (see
engine.optimizer); the tests use it as an oracle and a lower bound for the DP.
"""

from collections.abc import Sequence

from engine.domain import Gap, StopOption, VehicleProfile
from engine.errors import NoFeasiblePlan

# Reachability slack in miles. It matches the primal feasibility tolerance of HiGHS, the
# solver behind the LP oracle, so a station a few float ulps past the fuel on hand is
# reachable for both or none (HiGHS accepts up to about 1e-7). The generators put stations
# on a 0.1-mile grid, so no real gap ever falls inside this slack.
_EPSILON = 1e-7


def greedy_plan(
    options: Sequence[StopOption],
    route_miles: float,
    vehicle: VehicleProfile,
    start_fuel_miles: float,
) -> tuple[list[tuple[int, float]], float]:
    """Return (purchases as (option index, miles bought), cost) on the on-route model."""
    capacity = float(vehicle.max_range_miles)
    miles = [0.0, *(o.mile for o in options), route_miles]
    prices = [0.0, *(o.price for o in options), 0.0]
    last = len(miles) - 1

    # The starting tank behaves like free fuel that cannot be topped up.
    reach = min(start_fuel_miles, capacity)
    in_range = [j for j in range(1, last + 1) if miles[j] <= reach + _EPSILON]
    if not in_range:
        raise NoFeasiblePlan([Gap(0.0, miles[1])])
    if last in in_range:
        return [], 0.0
    here = min(in_range, key=lambda j: (prices[j], -miles[j]))
    fuel = start_fuel_miles - miles[here]

    purchases: list[tuple[int, float]] = []
    while here != last:
        ahead = [
            j for j in range(here + 1, last + 1) if miles[j] - miles[here] <= capacity + _EPSILON
        ]
        if not ahead:
            raise NoFeasiblePlan([Gap(miles[here], miles[here + 1])])
        cheaper = next((j for j in ahead if prices[j] < prices[here]), None)
        if cheaper is not None:
            need = max(0.0, miles[cheaper] - miles[here] - fuel)
            nxt = cheaper
        else:
            need = capacity - fuel
            nxt = min(ahead, key=lambda j: (prices[j], -miles[j]))
        if need > _EPSILON:
            purchases.append((here - 1, need))
        fuel += need - (miles[nxt] - miles[here])
        here = nxt
    cost = sum(prices[i + 1] * bought / vehicle.mpg for i, bought in purchases)
    return purchases, cost
