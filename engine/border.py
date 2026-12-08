"""A US waypoint that pulls a route back across the border it should not have crossed.

OSRM has no border avoidance, so Detroit to Buffalo cuts through Ontario and Seattle to
Bangor follows it, then clips Quebec. Stations abroad are not in the price file, so the
planner routes once more through a point on the US side of the foreign stretch.

The point sits on the perpendicular bisector of the chord between where the route
leaves and re-enters the US, at the smallest offset that is on US land, not in Canada
or Mexico and at least MIN_INLAND_MILES from the coast or border. A point that far
inland cannot be reached through the neighbour, so the router has to stay in the US.
"""

import math

import numpy as np

from engine import boundary
from engine.corridor import RouteLine
from engine.geo import haversine_miles

MIN_INLAND_MILES = 10.0
MIN_OFFSET_MILES = 40.0
# Fractions of half the chord, tried in order on both sides of it.
OFFSET_FRACTIONS = (0.3, 0.45, 0.6, 0.8, 1.0, 1.3)
_MILES_PER_DEGREE_LAT = 69.0


def foreign_span(line: RouteLine) -> tuple[int, int] | None:
    """Indices of the last US point before the first foreign one and the first US point
    after the last, so one waypoint covers every foreign stretch on the route."""
    foreign = np.flatnonzero(line.foreign)
    if not len(foreign):
        return None
    last = len(line.lat) - 1
    return max(int(foreign[0]) - 1, 0), min(int(foreign[-1]) + 1, last)


def bypass_waypoint(line: RouteLine) -> tuple[float, float] | None:
    """(lat, lng) of a US waypoint around the route's foreign span, or None."""
    span = foreign_span(line)
    if span is None:
        return None
    entry, exit_ = span
    lat1, lng1 = float(line.lat[entry]), float(line.lng[entry])
    lat2, lng2 = float(line.lat[exit_]), float(line.lng[exit_])
    mid_lat, mid_lng = (lat1 + lat2) / 2, (lng1 + lng2) / 2
    # A local flat projection is plenty: we only need a direction and a rough offset.
    shrink = math.cos(math.radians(mid_lat))
    dx, dy = (lng2 - lng1) * shrink, lat2 - lat1
    length = math.hypot(dx, dy)
    if length == 0:
        return None
    normal_x, normal_y = -dy / length, dx / length
    half_chord = haversine_miles(lat1, lng1, lat2, lng2) / 2
    for fraction in OFFSET_FRACTIONS:
        offset = max(MIN_OFFSET_MILES, fraction * half_chord) / _MILES_PER_DEGREE_LAT
        for side in (1, -1):
            lat = mid_lat + side * normal_y * offset
            lng = mid_lng + side * normal_x * offset / shrink
            if _usable(lat, lng):
                return lat, lng
    return None


def _usable(lat: float, lng: float) -> bool:
    return (
        boundary.contains(lat, lng)
        and not bool(boundary.foreign_many([lat], [lng])[0])
        and boundary.distance_to_edge_miles(lat, lng) >= MIN_INLAND_MILES
    )
