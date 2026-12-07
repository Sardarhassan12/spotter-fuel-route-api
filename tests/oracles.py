"""Exact reference solvers used only by tests (scipy HiGHS)."""

import numpy as np
from scipy.optimize import linprog

from engine.domain import StopOption, VehicleProfile


def lp_optimum(
    options: list[StopOption], route_miles: float, vehicle: VehicleProfile, start_fuel: float
) -> float | None:
    """Exact minimum cost when every station is on the route (no detour, no margin).

    Variables: miles of fuel bought at each option. Fuel on arrival everywhere must be
    non-negative and fuel after buying must fit in the tank. None when infeasible.
    """
    n = len(options)
    if n == 0:
        return 0.0 if start_fuel >= route_miles else None
    markers = np.array([o.mile for o in options])
    stops = np.append(markers, route_miles)
    rows, bounds = [], []
    for k in range(n + 1):  # arrival at node k: start + bought before k - mile_k >= 0
        row = np.zeros(n)
        row[:k] = -1
        rows.append(row)
        bounds.append(start_fuel - stops[k])
    for i in range(n):  # after buying at i: start + bought up to i - mile_i <= capacity
        row = np.zeros(n)
        row[: i + 1] = 1
        rows.append(row)
        bounds.append(vehicle.max_range_miles - start_fuel + markers[i])
    result = linprog(
        np.array([o.price for o in options]) / vehicle.mpg,
        A_ub=np.array(rows),
        b_ub=np.array(bounds),
        bounds=[(0, vehicle.max_range_miles)] * n,
        method="highs",
    )
    return float(result.fun) if result.status == 0 else None
