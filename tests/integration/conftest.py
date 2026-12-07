"""A small synthetic corridor across Kansas and a fake routing provider."""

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


@pytest.fixture(autouse=True)
def _fresh_state():
    cache.clear()
    station_index.reset_index()
    _REAL_PROVIDER.cache_clear()
    yield
    station_index.reset_index()
    _REAL_PROVIDER.cache_clear()


@pytest.fixture
def provider(monkeypatch) -> FakeProvider:
    fake = FakeProvider()
    monkeypatch.setattr(services, "_provider", lambda: ProviderChoice(fake, ()))
    return fake


def _place(geoid: str, name: str, lng: float) -> None:
    Place.objects.create(
        geoid=geoid,
        kind="place",
        state_id="KS",
        name=f"{name} city",
        name_key=name.upper(),
        full_key=f"{name.upper()} CITY",
        incorporated=True,
        aland_sqmi=3.0,
        lat=LAT,
        lng=lng,
    )


@pytest.fixture
def corridor(db):
    _place("2000001", "Westend", WEST)
    _place("2000002", "Eastend", EAST)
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
        locality = Locality.objects.create(
            state_id="KS",
            name_key=city.upper(),
            display_name=city,
            method="census_place",
            confidence="high",
            lat=LAT + 0.005,  # about a third of a mile off the route
            lng=lng,
            uncertainty_mi=1.0,
            candidate_count=1,
            candidate_spread_mi=0.0,
        )
        station = Station.objects.create(
            opis_id=opis_id,
            name=f"{city.upper()} FUEL",
            address="I-70",
            locality=locality,
            rack_id=1,
        )
        PriceObservation.objects.create(
            batch=batch, station=station, raw_name=station.name, price=Decimal(price)
        )
    return batch
