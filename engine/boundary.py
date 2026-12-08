"""Contiguous-US outline (Census cartographic boundary, 1:5M, public domain).

A lat/lng box admits Toronto, Monterrey, the Atlantic and Lake Michigan; this outline
rejects them and keeps edge cases such as Point Roberts, Key West and Eastport.

The outline is land only, so a bridge over the Bay, the Keys or New York harbour is
"outside" it without leaving the country. Foreign is therefore a second, explicit test:
outside the US outline and inside Canada or Mexico (Natural Earth 1:50M, public domain).
"""

import json
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import shapely
import shapely.ops
from numpy.typing import ArrayLike, NDArray

from engine.geo import haversine_miles

_SHORE_STEP_DEGREES = 0.0005
REFERENCE_DIR = Path(__file__).resolve().parents[1] / "data" / "reference"
OUTLINE_FILE = REFERENCE_DIR / "conus_5m.geojson"
NEIGHBOURS_FILE = REFERENCE_DIR / "neighbours_50m.geojson"


def _load(path: Path) -> Any:
    document = json.loads(path.read_text(encoding="utf-8"))
    geometry = shapely.geometry.shape(document.get("geometry", document))
    shapely.prepare(geometry)
    return geometry


@cache
def _outline() -> Any:
    return _load(OUTLINE_FILE)


@cache
def _neighbours() -> Any:
    return _load(NEIGHBOURS_FILE)


def contains(lat: float, lng: float) -> bool:
    return bool(shapely.contains_xy(_outline(), lng, lat))


def contains_many(lat: ArrayLike, lng: ArrayLike) -> NDArray[np.bool_]:
    return np.asarray(shapely.contains_xy(_outline(), np.asarray(lng), np.asarray(lat)))


def foreign_many(lat: ArrayLike, lng: ArrayLike) -> NDArray[np.bool_]:
    """True where a point is in Canada or Mexico rather than on US land or water."""
    lat, lng = np.asarray(lat), np.asarray(lng)
    outside = ~contains_many(lat, lng)
    foreign = np.zeros(outside.shape, dtype=bool)
    if outside.any():
        foreign[outside] = shapely.contains_xy(_neighbours(), lng[outside], lat[outside])
    return foreign


def distance_to_edge_miles(lat: float, lng: float) -> float:
    """Approximate distance from a point to the outline's edge (coast or border)."""
    degrees = float(_outline().boundary.distance(shapely.Point(lng, lat)))
    # A degree of longitude is shorter than one of latitude; cos(lat) keeps this an
    # underestimate, which is the safe side for "far enough inland".
    return degrees * 69.0 * float(np.cos(np.radians(lat)))


def nearest_inside(lat: float, lng: float) -> tuple[float, float, float]:
    """A point just inside the outline closest to (lat, lng), and its distance in miles.

    Census internal points of some coastal cities lie offshore (San Francisco's sits
    near the Farallon Islands), so a named place may need moving onto land.
    """
    _, edge = shapely.ops.nearest_points(shapely.Point(lng, lat), _outline())
    direction = np.array([edge.x - lng, edge.y - lat])
    norm = float(np.hypot(*direction)) or 1.0
    step = direction / norm * _SHORE_STEP_DEGREES
    # The nearest point lies on the boundary itself, which contains_xy reports as
    # outside, so walk a few metres further inland.
    for k in range(1, 20):
        inside_lng, inside_lat = edge.x + step[0] * k, edge.y + step[1] * k
        if contains(inside_lat, inside_lng):
            return inside_lat, inside_lng, haversine_miles(lat, lng, inside_lat, inside_lng)
    return edge.y, edge.x, haversine_miles(lat, lng, edge.y, edge.x)
