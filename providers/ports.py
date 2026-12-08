"""What the planner needs from a routing service, independent of the vendor."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from numpy.typing import NDArray


@dataclass(frozen=True, slots=True)
class LatLng:
    lat: float
    lng: float


@dataclass(frozen=True, slots=True)
class Route:
    lat: NDArray[np.float64]
    lng: NDArray[np.float64]
    distance_miles: float
    duration_hours: float


class RoutingProvider(Protocol):
    name: str
    attribution: str

    def route(self, start: LatLng, finish: LatLng, via: Sequence[LatLng] = ()) -> Route:
        """One routing call, through any via points in order.

        Raises a providers.errors.ProviderError subclass on failure.
        """
        ...
