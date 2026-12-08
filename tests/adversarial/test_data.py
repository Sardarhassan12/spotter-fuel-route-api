"""Price-file and positioning failure modes found by break-testing (DATA-1 to DATA-6)."""

import json
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.planner.locations import resolve_location
from apps.stations.importers.load import import_stations
from apps.stations.importers.nominatim import NominatimCache
from apps.stations.importers.parse import parse_price, repair_mojibake
from apps.stations.keys import place_keys
from apps.stations.models import ImportBatch, Locality
from tests.support.planner import add_station

pytestmark = [pytest.mark.adversarial, pytest.mark.django_db]

URL = "/api/v1/fuel-plans"
TRIP = {"start": "Westend, KS", "finish": "Eastend, KS"}


def post(body):
    return APIClient().post(URL, json.dumps(body), content_type="application/json")


def test_data1_trip_one_mile_beyond_the_tank_with_no_usable_station_is_422_in_strict_mode(
    corridor, provider, settings
):
    # San Francisco to San Diego is 500.9 miles with no station on the way: infeasible by
    # 0.9 miles. The answer must say where the uncovered stretch is, with route and map.
    settings.FUEL = {**settings.FUEL, "MAX_RANGE_MILES": 286, "DEFAULT_START_FUEL_MILES": 286}
    Locality.objects.update(confidence="low")
    response = post({**TRIP, "options": {"strict": True}})
    body = response.json()
    assert response.status_code == 422
    assert body["code"] == "no_feasible_plan"
    ((start, end),) = [(g["from_mile"], g["to_mile"]) for g in body["gaps"]]
    assert start == 0.0 and end == pytest.approx(body["route"]["distance_miles"], abs=0.1)
    assert body["map_url"].startswith("/maps/")


def test_data1_same_trip_by_default_buys_the_missing_mile_as_an_estimate(
    corridor, provider, settings
):
    settings.FUEL = {**settings.FUEL, "MAX_RANGE_MILES": 286, "DEFAULT_START_FUEL_MILES": 286}
    Locality.objects.update(confidence="low")
    response = post(TRIP)
    body = response.json()
    assert response.status_code == 200
    assert "coverage_gaps_estimated" in body["warnings"]
    ((stop),) = body["fuel_stops"]
    assert stop["kind"] == "estimated" and stop["station"] is None
    # Only the shortfall is bought at the stand-in, never a tankful.
    assert Decimal(stop["gallons"]) <= Decimal("1.0")
    assert body["totals"]["includes_estimates"] is True
    assert body["totals"]["estimated_fuel_cost_usd"] == stop["cost"]
    assert body["coverage_gaps"][0]["from_mile"] == 0.0


def test_data2_low_confidence_station_is_never_a_stop(corridor, provider):
    # A city name with candidates hundreds of miles apart cannot be trusted as a stop,
    # however cheap: Charlie is the cheapest station on the corridor.
    Locality.objects.filter(name_key="CHARLIE").update(confidence="low")
    body = post({**TRIP, "options": {"start_fuel_miles": 100}}).json()
    assert body["fuel_stops"]
    assert 103 not in [stop["station"]["opis_id"] for stop in body["fuel_stops"]]


def test_data3_consolidated_city_names_resolve(small_gazetteer):
    # Census calls them "Nashville-Davidson metropolitan government (balance)" and
    # "Boise City city"; people type Nashville and Boise.
    assert resolve_location("Nashville, TN", "start").lat == pytest.approx(36.1716)
    assert resolve_location("Boise, ID", "start").lat == pytest.approx(43.6007)
    assert place_keys("Carson City city", "25")[0] == "CARSON CITY"


def test_data4_station_with_several_prices_is_planned_on_the_lowest(corridor, provider):
    # 597 stations carry several prices in the file (one from $3.199 to $4.099).
    add_station(corridor, 106, "Bravo East", -98.45, "3.100", "4.099")
    body = post({**TRIP, "options": {"start_fuel_miles": 100}}).json()
    (stop,) = [s for s in body["fuel_stops"] if s["station"]["opis_id"] == 106]
    assert stop["price_per_gallon"] == "3.100"
    assert stop["price_range_in_file"] == ["3.100", "4.099"]


def test_data5_reimporting_an_older_file_makes_it_current_again(small_gazetteer, price_file):
    cache = NominatimCache({})
    first = price_file("9,KWIK TRIP #796,I-94 EXIT 143,Tomah,WI,420,3.287", name="a.csv")
    second = price_file("9,KWIK TRIP #796,I-94 EXIT 143,Tomah,WI,420,3.399", name="b.csv")
    a = import_stations(first, cache).batch
    import_stations(second, cache)
    again = import_stations(first, cache)
    assert again.reused
    assert ImportBatch.objects.get(is_current=True).pk == a.pk


@pytest.mark.parametrize("text", ["1e1", "NaN", "-0", "3.1234567890123", "0.000", "25.00", "3,10"])
def test_data6_price_must_be_a_plain_bounded_decimal(text):
    assert parse_price(text) is None


def test_data6_double_encoded_names_are_repaired():
    assert repair_mojibake("STUCKEYâ€™S") == "STUCKEY’S"
    assert parse_price("3.00733333") == Decimal("3.00733333")
