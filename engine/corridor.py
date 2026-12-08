"""Stations near the route, with a mile marker and an honest detour estimate.

Route points are densified to half a mile, which bounds a station's marker error to a
quarter mile, below the optimiser's 1-mile grid, so no segment projection is needed.
"""

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy.spatial import cKDTree

from engine import boundary
from engine.geo import (
    chord_for_miles,
    densify,
    miles_for_chord,
    unit_vectors,
)

DENSIFY_STEP_MILES = 0.5


@dataclass(frozen=True, slots=True)
class RouteLine:
    lat: NDArray[np.float64]
    lng: NDArray[np.float64]
    # Cumulative miles, scaled so the last point equals the provider's distance: stops
    # and totals then agree with what the routing provider reports.
    miles: NDArray[np.float64]
    # On US land: only these points can have station candidates.
    inside_us: NDArray[np.bool_]
    # In Canada or Mexico. Water (bridges, causeways) is neither, so it never counts.
    foreign: NDArray[np.bool_]

    @property
    def outside_us_miles(self) -> float:
        """Miles driven in another country, not over US water."""
        step = np.diff(self.miles)
        both_foreign = self.foreign[:-1] & self.foreign[1:]
        return float(step[both_foreign].sum())


@dataclass(frozen=True, slots=True)
class CorridorHit:
    station_index: int
    mile: float
    distance_mi: float
    route_index: int


def build_route_line(
    lat: NDArray[np.float64], lng: NDArray[np.float64], provider_miles: float
) -> RouteLine:
    dense_lat, dense_lng, cumulative = densify(lat, lng, DENSIFY_STEP_MILES)
    scale = provider_miles / cumulative[-1] if cumulative[-1] > 0 else 1.0
    return RouteLine(
        lat=dense_lat,
        lng=dense_lng,
        miles=cumulative * scale,
        inside_us=boundary.contains_many(dense_lat, dense_lng),
        foreign=boundary.foreign_many(dense_lat, dense_lng),
    )


def find_hits(
    route: RouteLine,
    tree: cKDTree,
    station_vectors: NDArray[np.float64],
    uncertainty_mi: NDArray[np.float64],
    *,
    base_miles: float,
    max_uncertainty_miles: float,
    pass_split_miles: float,
) -> list[CorridorHit]:
    """Stations within base_miles plus their own capped uncertainty of the route.

    Points outside the US have no candidates: reaching a US station from a Canadian
    stretch means crossing a border. A station seen again more than pass_split_miles
    later along the route (an out-and-back) is a separate candidate for each pass.
    """
    inside = np.flatnonzero(route.inside_us)
    if not len(inside):
        return []
    route_vectors = unit_vectors(route.lat[inside], route.lng[inside])
    radius = chord_for_miles(base_miles + max_uncertainty_miles)
    neighbours = tree.query_ball_point(route_vectors, r=radius)
    counts = np.fromiter((len(n) for n in neighbours), dtype=np.int64, count=len(neighbours))
    if not counts.sum():
        return []
    route_idx = np.repeat(inside, counts)
    station_idx = np.concatenate([np.asarray(n, dtype=np.int64) for n in neighbours if n])
    vectors = unit_vectors(route.lat[route_idx], route.lng[route_idx])
    distance = miles_for_chord(np.linalg.norm(vectors - station_vectors[station_idx], axis=1))
    allowed = base_miles + np.minimum(uncertainty_mi[station_idx], max_uncertainty_miles)
    keep = distance <= allowed
    route_idx, station_idx, distance = route_idx[keep], station_idx[keep], distance[keep]

    order = np.lexsort((route.miles[route_idx], station_idx))
    route_idx, station_idx, distance = route_idx[order], station_idx[order], distance[order]
    mile = route.miles[route_idx]
    new_group = np.ones(len(order), dtype=bool)
    new_group[1:] = (np.diff(station_idx) != 0) | (np.diff(mile) > pass_split_miles)
    group_starts = np.flatnonzero(new_group)

    hits = []
    for start, end in zip(group_starts, [*group_starts[1:], len(order)], strict=True):
        nearest = start + int(np.argmin(distance[start:end]))
        hits.append(
            CorridorHit(
                station_index=int(station_idx[nearest]),
                mile=float(mile[nearest]),
                distance_mi=float(distance[nearest]),
                route_index=int(route_idx[nearest]),
            )
        )
    hits.sort(key=lambda h: (h.mile, h.station_index))
    return hits
