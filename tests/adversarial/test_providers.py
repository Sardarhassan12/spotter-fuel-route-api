"""Routing-provider failure modes found by break-testing (EXT-1, EXT-3)."""

import json

import numpy as np
import pytest
from rest_framework.test import APIClient

from providers.errors import NoRoute
from providers.ports import Route
from tests.support.planner import add_place

pytestmark = [pytest.mark.adversarial, pytest.mark.django_db]


def post(body):
    return APIClient().post("/api/v1/fuel-plans", json.dumps(body), content_type="application/json")


THROUGH_ONTARIO = Route(
    lat=np.array([42.33, 42.30, 42.6, 42.9, 42.89]),
    lng=np.array([-83.05, -82.9, -81.0, -79.1, -78.88]),
    distance_miles=256.0,
    duration_hours=4.0,
)

# Toledo, Cleveland and Erie: the US road the detour should find.
SOUTH_OF_LAKE_ERIE = Route(
    lat=np.array([42.33, 41.65, 41.50, 41.69, 42.13, 42.89]),
    lng=np.array([-83.05, -83.54, -81.69, -80.74, -80.08, -78.88]),
    distance_miles=365.0,
    duration_hours=5.5,
)


def _detroit_and_buffalo():
    add_place("2622000", "Detroit", -83.05, lat=42.33, state="MI")
    add_place("3611000", "Buffalo", -78.88, lat=42.89, state="NY")


def test_ext1_route_through_canada_is_rerouted_through_a_us_waypoint(
    corridor, provider, monkeypatch
):
    # OSRM has no border avoidance: Detroit to Buffalo runs about 230 of 256 miles in
    # Ontario. The planner routes once more through a point south of Lake Erie.
    _detroit_and_buffalo()
    seen_via = []

    def ontario_first(start, finish, via=()):
        provider.calls += 1
        seen_via.extend(via)
        return SOUTH_OF_LAKE_ERIE if via else THROUGH_ONTARIO

    monkeypatch.setattr(provider, "route", ontario_first)
    response = post({"start": "Detroit, MI", "finish": "Buffalo, NY"})
    body = response.json()
    assert response.status_code == 200
    assert provider.calls == 2
    assert body["meta"]["routing_api_calls"] == 2
    assert "route_rerouted_inside_usa" in body["warnings"]
    assert "route_outside_usa" not in body["warnings"]
    assert body["route"]["outside_usa_miles"] < 10  # straight test segments clip the lake
    (via,) = seen_via
    assert 40.5 < via.lat < 42.0 and -82.0 < via.lng < -79.5  # Ohio or Pennsylvania
    assert body["route"]["via_points"] == [[via.lng, via.lat]]

    again = post({"start": "Detroit, MI", "finish": "Buffalo, NY"}).json()
    assert provider.calls == 2
    assert again["meta"]["routing_api_calls"] == 0
    assert again["route"]["via_points"] == body["route"]["via_points"]


def test_ext1_route_that_stays_abroad_fails_with_a_dedicated_code(corridor, provider, monkeypatch):
    _detroit_and_buffalo()

    def always_ontario(start, finish, via=()):
        provider.calls += 1
        return THROUGH_ONTARIO

    monkeypatch.setattr(provider, "route", always_ontario)
    response = post({"start": "Detroit, MI", "finish": "Buffalo, NY"})
    body = response.json()
    assert response.status_code == 422
    assert body["code"] == "route_leaves_usa"
    assert provider.calls == 2  # never more than one detour
    assert "route_outside_usa" in body["warnings"]
    assert body["meta"]["routing_api_calls"] == 2
    assert body["route"]["outside_usa_miles"] > 150


def test_ext1_failed_detour_call_keeps_the_answer_honest(corridor, provider, monkeypatch):
    _detroit_and_buffalo()

    def detour_fails(start, finish, via=()):
        provider.calls += 1
        if via:
            raise NoRoute("no route through the waypoint")
        return THROUGH_ONTARIO

    monkeypatch.setattr(provider, "route", detour_fails)
    body = post({"start": "Detroit, MI", "finish": "Buffalo, NY"}).json()
    assert body["code"] == "route_leaves_usa"
    assert provider.calls == 2


def test_ext3_dense_provider_geometry_is_simplified_before_it_is_returned(
    corridor, provider, monkeypatch
):
    # OSRM's full New York to LA geometry is 34,837 points and 790 KB.
    lat = np.full(35_000, 38.5) + np.sin(np.linspace(0, 40, 35_000)) * 1e-5
    lng = np.linspace(-100.0, -94.7, 35_000)
    dense = Route(lat=lat, lng=lng, distance_miles=287.0, duration_hours=4.5)
    monkeypatch.setattr(provider, "route", lambda start, finish, via=(): dense)
    body = post({"start": "Westend, KS", "finish": "Eastend, KS"}).json()
    assert len(body["route"]["geometry"]["coordinates"]) < 5_000
    assert body["route"]["distance_miles"] == 287.0
