"""Cheapest fuel plan that cannot run dry: dynamic programming on a 1-mile fuel grid.

Stations sit at city centroids, so the classic greedy rule (buy just enough to reach the
next cheaper station) ends every leg at exactly zero fuel and ran dry in up to 99% of
simulated trips once real positions and detours were counted. Here each leg costs its
route distance plus the detour and position margin at both ends, rounded up to whole
miles, so a plan is never optimistic. Within that model the result is exact on the grid.

Nodes: 0 is the start (no purchase), 1..n the stop options in route order, n+1 the
destination. best[k][f] is the cheapest way to stand at node k with f miles in the tank.
Buying at k is a prefix minimum over f, so every edge costs O(range):
O(n * successors * range) overall, 3 to 120 ms on real cross-country routes.
"""

import math
from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

from engine.domain import Gap, Purchase, StopOption, VehicleProfile
from engine.errors import InsufficientStartFuel, NoFeasiblePlan

_EPSILON = 1e-9


def plan_fuel_stops(
    options: Sequence[StopOption],
    route_miles: float,
    vehicle: VehicleProfile,
    start_fuel_miles: float,
) -> list[Purchase]:
    """Return the purchases of the cheapest safe plan, in route order.

    options must be sorted by mile. Raises InsufficientStartFuel when only the starting
    tank is the problem, NoFeasiblePlan with every gap when no safe leg crosses one.
    """
    if route_miles <= 0:
        return []
    capacity = vehicle.max_range_miles
    start_fuel = min(capacity, math.floor(start_fuel_miles + _EPSILON))
    miles = np.array([0.0, *(o.mile for o in options), route_miles])
    prices = np.array([0.0, *(o.price for o in options), 0.0]) / vehicle.mpg
    off_route = np.array([0.0, *(o.off_route_miles for o in options), 0.0])

    grid = np.arange(capacity + 1)
    node_count = len(miles)
    best = np.full((node_count, capacity + 1), np.inf)
    best[0, start_fuel] = 0.0
    parent = np.full((node_count, capacity + 1), -1, dtype=np.int64)
    departed_with = np.zeros((node_count, capacity + 1), dtype=np.int64)
    arrived_with = np.zeros((node_count, capacity + 1), dtype=np.int64)

    for k in range(node_count - 1):
        row = best[k]
        if not np.isfinite(row).any():
            continue
        depart, source = _after_buying(row, prices[k], grid) if k else (row, grid)
        for j in range(k + 1, node_count):
            if miles[j] - miles[k] > capacity:
                break
            need = _leg_miles(miles, off_route, k, j)
            if need + vehicle.reserve_miles > capacity:
                continue
            arrive = np.full(capacity + 1, np.inf)
            arrive[: capacity + 1 - need] = depart[need:]
            arrive[: vehicle.reserve_miles] = np.inf
            better = arrive < best[j]
            if better.any():
                best[j, better] = arrive[better]
                parent[j, better] = k
                departed_with[j, better] = grid[better] + need
                arrived_with[j, better] = source[grid[better] + need]

    destination = node_count - 1
    if not np.isfinite(best[destination]).any():
        raise _explain_failure(miles, off_route, vehicle, start_fuel)

    purchases: list[Purchase] = []
    node, fuel = destination, int(np.argmin(best[destination]))
    while node != 0:
        k = int(parent[node, fuel])
        bought = int(departed_with[node, fuel] - arrived_with[node, fuel])
        if k > 0 and bought > 0:
            purchases.append(Purchase(option_index=k - 1, miles=bought))
        node, fuel = k, int(arrived_with[node, fuel])
    purchases.reverse()
    return purchases


def _leg_miles(miles: NDArray[np.float64], off_route: NDArray[np.float64], i: int, j: int) -> int:
    return math.ceil(float(miles[j] - miles[i] + off_route[i] + off_route[j]) - _EPSILON)


def _after_buying(
    row: NDArray[np.float64], price_per_mile: float, grid: NDArray[np.int64]
) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """Cheapest cost to leave with g miles, and the arrival level f <= g it came from."""
    shifted = row - price_per_mile * grid
    running_min = np.minimum.accumulate(shifted)
    source = np.maximum.accumulate(np.where(shifted <= running_min, grid, 0))
    return running_min + price_per_mile * grid, source


def _explain_failure(
    miles: NDArray[np.float64],
    off_route: NDArray[np.float64],
    vehicle: VehicleProfile,
    start_fuel: int,
) -> InsufficientStartFuel | NoFeasiblePlan:
    gaps = find_gaps(miles, off_route, vehicle, vehicle.max_range_miles)
    if not gaps and len(miles) > 2:
        needed = _leg_miles(miles, off_route, 0, 1) + vehicle.reserve_miles
        return InsufficientStartFuel(option_index=0, mile=float(miles[1]), needed_miles=needed)
    return NoFeasiblePlan(gaps or find_gaps(miles, off_route, vehicle, start_fuel))


def find_gaps(
    miles: NDArray[np.float64],
    off_route: NDArray[np.float64],
    vehicle: VehicleProfile,
    start_fuel: int,
) -> list[Gap]:
    """Every stretch that no safe leg can cross, assuming a full tank wherever we stop.

    After a gap the scan restarts at the next node, so one response lists all of them.
    """
    node_count = len(miles)
    reachable = np.zeros(node_count, dtype=bool)
    reachable[0] = True
    gaps: list[Gap] = []
    for k in range(node_count):
        if not reachable[k]:
            # Every earlier node is reachable by now, so the break is right before k.
            gaps.append(Gap(float(miles[k - 1]), float(miles[k])))
            reachable[k] = True
        fuel = start_fuel if k == 0 else vehicle.max_range_miles
        for j in range(k + 1, node_count):
            if miles[j] - miles[k] > fuel:
                break
            if _leg_miles(miles, off_route, k, j) + vehicle.reserve_miles <= fuel:
                reachable[j] = True
    return gaps
