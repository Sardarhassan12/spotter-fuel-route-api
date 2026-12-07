"""Routing-provider failure modes found by break-testing (EXT-1, EXT-3)."""

import json

import numpy as np
import pytest
from rest_framework.test import APIClient

from providers.ports import Route
from tests.support.planner import add_place

pytestmark = [pytest.mark.adversarial, pytest.mark.django_db]


def post(body):
    return APIClient().post("/api/v1/fuel-plans", json.dumps(body), content_type="application/json")


def test_ext1_route_through_canada_still_plans_and_says_so(corridor, provider, monkeypatch):
    # OSRM has no border avoidance: Detroit to Buffalo runs about 230 of 256 miles in
    # Ontario. The trip needs no stop, so the plan stands, flagged route_outside_usa.
    add_place("2622000", "Detroit", -83.05, lat=42.33, state="MI")
    add_place("3611000", "Buffalo", -78.88, lat=42.89, state="NY")
    through_ontario = Route(
        lat=np.array([42.33, 42.30, 42.6, 42.9, 42.89]),
        lng=np.array([-83.05, -82.9, -81.0, -79.1, -78.88]),
        distance_miles=256.0,
        duration_hours=4.0,
    )
    monkeypatch.setattr(provider, "route", lambda start, finish: through_ontario)
    response = post({"start": "Detroit, MI", "finish": "Buffalo, NY"})
    body = response.json()
    assert response.status_code == 200
    assert "route_outside_usa" in body["warnings"]
    assert body["route"]["outside_usa_miles"] > 150
    assert body["fuel_stops"] == []


def test_ext3_dense_provider_geometry_is_simplified_before_it_is_returned(
    corridor, provider, monkeypatch
):
    # OSRM's full New York to LA geometry is 34,837 points and 790 KB.
    lat = np.full(35_000, 38.5) + np.sin(np.linspace(0, 40, 35_000)) * 1e-5
    lng = np.linspace(-100.0, -94.7, 35_000)
    dense = Route(lat=lat, lng=lng, distance_miles=287.0, duration_hours=4.5)
    monkeypatch.setattr(provider, "route", lambda start, finish: dense)
    body = post({"start": "Westend, KS", "finish": "Eastend, KS"}).json()
    assert len(body["route"]["geometry"]["coordinates"]) < 5_000
    assert body["route"]["distance_miles"] == 287.0
