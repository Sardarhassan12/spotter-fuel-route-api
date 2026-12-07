"""Contiguous-US outline (Census cartographic boundary, 1:5M, public domain).

A lat/lng box admits Toronto, Monterrey, the Atlantic and Lake Michigan; this outline
rejects them and keeps edge cases such as Point Roberts, Key West and Eastport.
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
OUTLINE_FILE = Path(__file__).resolve().parents[1] / "data" / "reference" / "conus_5m.geojson"


@cache
def _outline() -> Any:
    document = json.loads(OUTLINE_FILE.read_text(encoding="utf-8"))
    geometry = shapely.geometry.shape(document)
    shapely.prepare(geometry)
    return geometry


def contains(lat: float, lng: float) -> bool:
    return bool(shapely.contains_xy(_outline(), lng, lat))


def contains_many(lat: ArrayLike, lng: ArrayLike) -> NDArray[np.bool_]:
    return np.asarray(shapely.contains_xy(_outline(), np.asarray(lng), np.asarray(lat)))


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
