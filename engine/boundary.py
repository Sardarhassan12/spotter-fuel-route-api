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
from numpy.typing import ArrayLike, NDArray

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
