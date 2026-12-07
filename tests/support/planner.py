"""Planner fixtures shared by the integration and adversarial suites.

A small synthetic corridor across Kansas (five stations, one price each) and a fake
routing provider that draws a straight line and counts its calls.
"""

from datetime import UTC, datetime
from decimal import Decimal

import numpy as np
import pytest
from django.core.cache import cache

from apps.planner import services
from apps.stations import index as station_index
from apps.stations.models import ImportBatch, Locality, Place, PriceObservation, Station
from engine.geo import haversine_miles
from providers.factory import ProviderChoice
from providers.ports import LatLng, Route

LAT = 38.5
WEST, EAST = -100.0, -94.7  # about 287 miles apart
# (opis_id, city, lng, price): cheapest in the middle, dearest near the start.
STATIONS = [
    (101, "Alpha", -99.5, "3.900"),
    (102, "Bravo", -98.5, "3.200"),
    (103, "Charlie", -97.5, "2.800"),
    (104, "Delta", -96.5, "3.400"),
    (105, "Echo", -95.5, "3.000"),
]


class FakeProvider:
    name = "fake"
    attribution = "Routing: fake | Map data © OpenStreetMap contributors"

    def __init__(self) -> None:
        self.calls = 0
        self.error: Exception | None = None

    def route(self, start: LatLng, finish: LatLng) -> Route:
        self.calls += 1
        if self.error is not None:
            raise self.error
        lat = np.linspace(start.lat, finish.lat, 60)
        lng = np.linspace(start.lng, finish.lng, 60)
        miles = haversine_miles(start.lat, start.lng, finish.lat, finish.lng)
        return Route(lat=lat, lng=lng, distance_miles=miles, duration_hours=miles / 60)


_REAL_PROVIDER = services._provider


@pytest.fixture
def planner_state():
    """Empty caches and a station index rebuilt from whatever the test puts in the DB."""
    cache.clear()
    station_index.reset_index()
    _REAL_PROVIDER.cache_clear()
    yield
    station_index.reset_index()
    _REAL_PROVIDER.cache_clear()


@pytest.fixture
def provider(monkeypatch, planner_state) -> FakeProvider:
    fake = FakeProvider()
    monkeypatch.setattr(services, "_provider", lambda: ProviderChoice(fake, ()))
    return fake


def add_place(
    geoid: str, name: str, lng: float, *, lat: float = LAT, state: str = "KS", aland: float = 3.0
) -> Place:
    """An incorporated Census place that requests can name as "Name, ST"."""
    return Place.objects.create(
        geoid=geoid,
        kind="place",
        state_id=state,
        name=f"{name} city",
        name_key=name.upper(),
        full_key=f"{name.upper()} CITY",
        incorporated=True,
        aland_sqmi=aland,
        lat=lat,
        lng=lng,
    )


def add_station(
    batch: ImportBatch,
    opis_id: int,
    city: str,
    lng: float,
    *prices: str,
    lat: float = LAT + 0.005,  # about a third of a mile off the route
    confidence: str = "high",
) -> Station:
    """A station in its own locality, priced once per entry in prices."""
    locality = Locality.objects.create(
        state_id="KS",
        name_key=city.upper(),
        display_name=city,
        method="census_place",
        confidence=confidence,
        lat=lat,
        lng=lng,
        uncertainty_mi=1.0,
        candidate_count=1,
        candidate_spread_mi=0.0,
    )
    station = Station.objects.create(
        opis_id=opis_id, name=f"{city.upper()} FUEL", address="I-70", locality=locality, rack_id=1
    )
    for price in prices:
        PriceObservation.objects.create(
            batch=batch, station=station, raw_name=station.name, price=Decimal(price)
        )
    return station


@pytest.fixture
def corridor(db, planner_state) -> ImportBatch:
    add_place("2000001", "Westend", WEST)
    add_place("2000002", "Eastend", EAST)
    now = datetime.now(UTC)
    batch = ImportBatch.objects.create(
        source_filename="synthetic.csv",
        sha256="a" * 64,
        gazetteer_vintage="2024",
        rows_total=len(STATIONS),
        rows_loaded=len(STATIONS),
        status="succeeded",
        is_current=True,
        started_at=now,
        finished_at=now,
    )
    for opis_id, city, lng, price in STATIONS:
        add_station(batch, opis_id, city, lng, price)
    return batch
