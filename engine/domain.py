"""Value objects passed between the engine and its callers."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class VehicleProfile:
    max_range_miles: int
    mpg: int
    reserve_miles: int = 0


@dataclass(frozen=True, slots=True)
class StopOption:
    """A place on the route where fuel can be bought.

    detour_miles is the distance from the route to the station's recorded position,
    paid once to reach it and once to rejoin. margin_miles is extra fuel kept for the
    station's true position being anywhere within its uncertainty.
    """

    mile: float
    price: float
    detour_miles: float
    margin_miles: float

    @property
    def off_route_miles(self) -> float:
        return self.detour_miles + self.margin_miles


@dataclass(frozen=True, slots=True)
class Purchase:
    option_index: int
    miles: int


@dataclass(frozen=True, slots=True)
class Gap:
    from_mile: float
    to_mile: float
