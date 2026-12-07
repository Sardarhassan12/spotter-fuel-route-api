"""Request-handling failure modes found by break-testing (API-1 to API-4)."""

import json

import pytest
from rest_framework.test import APIClient

from apps.planner import errors
from apps.planner.locations import resolve_location
from engine import boundary
from engine.geo import haversine_miles
from tests.support.planner import add_place

pytestmark = [pytest.mark.adversarial, pytest.mark.django_db]

URL = "/api/v1/fuel-plans"
FINISH = "Eastend, KS"


def post(body):
    raw = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    return APIClient().generic("POST", URL, raw.encode(), content_type="application/json")


# A bounding box (24 to 50 N, -125 to -66 E) admits all of these.
OUTSIDE = {
    "Toronto, ON": (43.65, -79.38),
    "Windsor, ON": (42.30, -83.03),
    "Tijuana, MX": (32.51, -117.04),
    "Atlantic Ocean": (35.0, -70.0),
    "Gulf of Mexico": (26.0, -90.0),
    "Lake Michigan": (43.5, -87.0),
    "Anchorage, AK": (61.22, -149.9),
    "Honolulu, HI": (21.31, -157.86),
    "San Juan, PR": (18.47, -66.11),
    "Null Island": (0.0, 0.0),
}
# Real US places at the edges of the outline.
INSIDE = {
    "Point Roberts, WA": (48.985, -123.068),
    "Key West, FL": (24.555, -81.78),
    "Eastport, ME": (44.906, -66.99),
}


@pytest.mark.parametrize("point", OUTSIDE.values(), ids=OUTSIDE.keys())
def test_api1_points_outside_the_contiguous_us_are_refused(corridor, provider, point):
    lat, lng = point
    response = post({"start": {"lat": lat, "lng": lng}, "finish": FINISH})
    assert response.status_code == 422
    assert response.json()["code"] == "location_outside_usa"
    assert provider.calls == 0


@pytest.mark.parametrize("point", INSIDE.values(), ids=INSIDE.keys())
def test_api1_edge_of_the_country_is_still_inside(point):
    assert boundary.contains(*point)


@pytest.mark.parametrize(
    "start",
    ["Westend KS", "Westend, Kansas", "Westend, KS 67501", "Westend, KS, USA", "Westend，KS",
     "  westend ,  ks  "],
)  # fmt: skip
def test_api2_common_spellings_of_a_city_and_state_resolve(corridor, provider, start):
    response = post({"start": start, "finish": FINISH})
    assert response.status_code == 200, response.json()
    assert response.json()["start"]["label"].casefold() == "westend, ks"


def test_api3_two_far_apart_cities_with_one_name_ask_for_coordinates(corridor, provider):
    # Springfield, OH has 13 Census candidates 284 miles apart; guessing would route the
    # driver to the wrong city.
    add_place("2000010", "Twin", -99.0)
    add_place("2000011", "Twin", -95.0, aland=9.0)
    response = post({"start": "Twin, KS", "finish": FINISH})
    body = response.json()
    assert response.status_code == 422
    assert body["code"] == "ambiguous_location"
    assert [c["lng"] for c in body["candidates"]] == [-95.0, -99.0]
    assert provider.calls == 0


@pytest.mark.parametrize(
    "raw",
    [
        '{"start": {"lat": 1e400, "lng": -97.0}, "finish": "Eastend, KS"}',
        '{"start": {"lat": true, "lng": -97.0}, "finish": "Eastend, KS"}',
        '{"start": {"lat": "38.5 ", "lng": -97.0}, "finish": "Eastend, KS"}',
        '{"start": {"lat": "٣٨", "lng": -97.0}, "finish": "Eastend, KS"}',
        '{"start": {"lat": 38.5, "lng": -97.0, "alt": 0}, "finish": "Eastend, KS"}',
    ],
    ids=["overflow-to-infinity", "bool", "string", "arabic-digits", "extra-field"],
)
def test_api4_coordinates_must_be_finite_json_numbers(corridor, provider, raw):
    response = post(raw)
    assert response.status_code in (400, 422)
    assert response.json()["code"] in ("invalid_json", "validation_error")
    assert provider.calls == 0


def test_api1_named_place_just_offshore_is_moved_onto_land(db):
    # The coarse outline puts some coastal towns' Census points up to 1.2 miles out to sea.
    add_place("1799990", "Shoreline", -87.60, lat=41.88, state="IL")
    add_place("1799991", "Offshore", -87.40, lat=41.88, state="IL")
    moved = resolve_location("Shoreline, IL", "start")
    assert boundary.contains(moved.lat, moved.lng)
    assert haversine_miles(41.88, -87.60, moved.lat, moved.lng) < 1.0
    with pytest.raises(errors.LocationOutsideUsa):
        resolve_location("Offshore, IL", "start")
