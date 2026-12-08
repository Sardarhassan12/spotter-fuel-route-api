import json
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.planner.api.throttles import PlanThrottle
from apps.stations.models import ImportBatch
from providers import errors as provider_errors
from tests.support.planner import WEST, add_place, add_station

URL = "/api/v1/fuel-plans"
TRIP = {"start": "Westend, KS", "finish": "Eastend, Kansas"}

pytestmark = pytest.mark.django_db


@pytest.fixture
def client() -> APIClient:
    return APIClient()


def post(client, body, **extra):
    raw = body if isinstance(body, str | bytes) else json.dumps(body)
    return client.generic("POST", URL, raw, content_type="application/json", **extra)


def test_full_tank_needs_no_stop(client, corridor, provider):
    response = post(client, TRIP)
    body = response.json()
    assert response.status_code == 200
    assert body["fuel_stops"] == []
    totals = body["totals"]
    assert totals["purchased_fuel_cost_usd"] == "0.00"
    # No stop, but the trip still burns fuel: the headline prices every gallon of it.
    assert totals["start_tank"]["price_basis"] == "corridor_median"
    burned = Decimal(totals["gallons_used"]) * Decimal(totals["start_tank"]["price_per_gallon"])
    assert abs(Decimal(totals["total_fuel_cost_usd"]) - burned) <= Decimal("0.02")
    assert 280 < body["route"]["distance_miles"] < 295
    assert "Server-Timing" in response.headers


def test_low_start_fuel_buys_at_the_cheapest_reachable_stations(client, corridor, provider):
    body = post(client, {**TRIP, "options": {"start_fuel_miles": 100}}).json()
    stops = body["fuel_stops"]
    assert stops[0]["station"]["opis_id"] == 102
    assert 103 in [s["station"]["opis_id"] for s in stops]
    totals = body["totals"]
    assert sum(Decimal(s["cost"]) for s in stops) == Decimal(totals["purchased_fuel_cost_usd"])
    assert Decimal(totals["total_fuel_cost_usd"]) == (
        Decimal(totals["start_tank"]["value_usd"])
        + Decimal(totals["purchased_fuel_cost_usd"])
        - Decimal(totals["end_tank"]["value_usd"])
    )
    assert totals["start_tank"]["gallons"] == "10.000"
    # Alpha is 27 miles from the start, outside the origin window.
    assert totals["start_tank"]["price_basis"] == "first_stop"
    assert totals["start_tank"]["price_per_gallon"] == stops[0]["price_per_gallon"]
    for stop in stops:
        expected = Decimal(stop["gallons"]) * Decimal(stop["price_per_gallon"])
        assert abs(Decimal(stop["cost"]) - expected) <= Decimal("0.01")
    assert body["map_url"].startswith("/maps/")


def test_repeat_request_is_served_from_cache(client, corridor, provider):
    first = post(client, TRIP).json()
    second = post(client, TRIP).json()
    assert provider.calls == 1
    assert second["plan_id"] == first["plan_id"]
    assert second["meta"]["cache_hit"] is True
    assert second["meta"]["routing_api_calls"] == 0


def test_other_options_reuse_the_cached_route(client, corridor, provider):
    post(client, TRIP)
    body = post(client, {**TRIP, "options": {"start_fuel_miles": 150}}).json()
    assert provider.calls == 1
    assert body["meta"]["routing_api_calls"] == 0


def test_plan_can_be_fetched_by_id(client, corridor, provider):
    plan_id = post(client, TRIP).json()["plan_id"]
    assert client.get(f"{URL}/{plan_id}").json()["plan_id"] == plan_id
    missing = client.get(f"{URL}/fp_{'0' * 24}")
    assert missing.status_code == 404
    assert missing.json()["code"] == "plan_not_found"


def test_coordinates_are_accepted(client, corridor, provider):
    body = {"start": {"lat": 38.5, "lng": -100.0}, "finish": {"lat": 38.5, "lng": -94.7}}
    assert post(client, body).status_code == 200


def test_same_start_and_finish_needs_no_route(client, corridor, provider):
    body = post(client, {"start": "Westend, KS", "finish": "Westend KS"}).json()
    assert body["route"]["distance_miles"] == 0.0
    assert provider.calls == 0


def test_zero_start_fuel_names_the_first_station(client, corridor, provider):
    response = post(client, {**TRIP, "options": {"start_fuel_miles": 0}})
    body = response.json()
    assert response.status_code == 422
    assert body["code"] == "insufficient_start_fuel"
    assert body["first_station"]["opis_id"] == 101


def test_strict_gap_returns_every_stretch_with_route_and_map(client, corridor, provider, settings):
    settings.FUEL = {**settings.FUEL, "MAX_RANGE_MILES": 40, "DEFAULT_START_FUEL_MILES": 40}
    response = post(client, {**TRIP, "options": {"strict": True}})
    body = response.json()
    assert response.status_code == 422
    assert body["code"] == "no_feasible_plan"
    assert body["gaps"]
    assert body["route"]["geometry"]["type"] == "LineString"
    assert body["map_url"].startswith("/maps/")


def test_gaps_by_default_give_a_best_effort_plan_that_says_so(client, corridor, provider, settings):
    settings.FUEL = {**settings.FUEL, "MAX_RANGE_MILES": 40, "DEFAULT_START_FUEL_MILES": 40}
    response = post(client, TRIP)
    body = response.json()
    assert response.status_code == 200
    assert body["coverage_gaps"]
    assert "coverage_gaps_estimated" in body["warnings"]
    kinds = {stop["kind"] for stop in body["fuel_stops"]}
    assert kinds == {"listed", "estimated"}
    assert [s["sequence"] for s in body["fuel_stops"]] == list(
        range(1, len(body["fuel_stops"]) + 1)
    )
    miles = [s["mile_marker"] for s in body["fuel_stops"]]
    assert miles == sorted(miles)
    for stop in body["fuel_stops"]:
        if stop["kind"] == "estimated":
            assert stop["price_basis"] == "nearest_listed_station"
            assert stop["nearest_listed_station"]["opis_id"]
    totals = body["totals"]
    assert totals["includes_estimates"] is True
    estimated = sum(Decimal(s["cost"]) for s in body["fuel_stops"] if s["kind"] == "estimated")
    assert Decimal(totals["estimated_fuel_cost_usd"]) == estimated
    assert Decimal(totals["purchased_fuel_cost_usd"]) == sum(
        Decimal(s["cost"]) for s in body["fuel_stops"]
    )


def test_strict_must_be_a_json_boolean(client, corridor, provider):
    body = post(client, {**TRIP, "options": {"strict": "yes"}}).json()
    assert body["code"] == "validation_error"


@pytest.mark.parametrize(
    ("raw", "status", "code"),
    [
        ('{"start": NaN}', 400, "invalid_json"),
        ("[1, 2]", 400, "invalid_json"),
        ("{bad", 400, "invalid_json"),
        (json.dumps({**TRIP, "extra": 1}), 422, "validation_error"),
        (json.dumps({"start": {"lat": True, "lng": -97.0}, "finish": "Eastend, KS"}), 422,
         "validation_error"),
        (json.dumps({"start": {"lat": "38.5", "lng": -97.0}, "finish": "Eastend, KS"}), 422,
         "validation_error"),
        (json.dumps({**TRIP, "options": {"start_fuel_miles": 501}}), 422, "validation_error"),
        (json.dumps({**TRIP, "options": {"corridor_miles": 0.5}}), 422, "validation_error"),
        (json.dumps({"start": "  ", "finish": "Eastend, KS"}), 422, "validation_error"),
        (json.dumps({"start": "Westend\x00, KS", "finish": "Eastend, KS"}), 422,
         "validation_error"),
    ],
)  # fmt: skip
def test_bad_requests_get_problem_details(client, corridor, provider, raw, status, code):
    response = post(client, raw)
    body = response.json()
    assert response.status_code == status
    assert response["Content-Type"] == "application/problem+json"
    assert body["code"] == code
    assert body["request_id"].startswith("req_")
    assert provider.calls == 0


def test_oversized_body_is_413(client, corridor, provider):
    response = post(client, json.dumps({**TRIP, "pad": "x" * 20_000}))
    assert response.status_code == 413
    assert response.json()["code"] == "body_too_large"


def test_form_bodies_are_415(client, corridor, provider):
    response = client.post(URL, {"start": "a"}, format="multipart")
    assert response.status_code == 415
    assert response.json()["code"] == "unsupported_media_type"


@pytest.mark.parametrize(
    ("start", "code"),
    [
        ("Nowhere, KS", "location_not_found"),
        ("Just a string", "location_not_found"),
        ("Anchorage, AK", "location_outside_usa"),
        ("Toronto, ON", "location_outside_usa"),
        ({"lat": 43.65, "lng": -79.38}, "location_outside_usa"),
    ],
)
def test_locations_that_cannot_be_planned(client, corridor, provider, start, code):
    response = post(client, {"start": start, "finish": "Eastend, KS"})
    assert response.status_code == 422
    assert response.json()["code"] == code


def test_swapped_coordinates_get_a_hint(client, corridor, provider):
    body = post(client, {"start": {"lat": -80.0, "lng": 40.44}, "finish": "Eastend, KS"}).json()
    assert body["code"] == "location_outside_usa"
    assert "swapped" in body["detail"]


def test_long_input_is_not_echoed(client, corridor, provider):
    marker = "<script>" + "z" * 300
    body = post(client, {"start": marker, "finish": "Eastend, KS"}).content.decode()
    assert "<script>" not in body and "zzzz" not in body


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (provider_errors.RoutingUnavailable("down", retry_after_seconds=7), 503,
         "routing_unavailable"),
        (provider_errors.RoutingMisconfigured("401"), 503, "routing_misconfigured"),
        (provider_errors.RoutingBadResponse("schema"), 502, "routing_bad_response"),
        (provider_errors.NoRoute("none"), 422, "no_route"),
        (provider_errors.NoRoadNearLocation("snap"), 422, "no_road_near_location"),
        (provider_errors.RouteTooLong("2004"), 422, "route_too_long"),
    ],
)  # fmt: skip
def test_provider_failures_map_to_stable_codes(client, corridor, provider, error, status, code):
    provider.error = error
    response = post(client, TRIP)
    body = response.json()
    assert response.status_code == status
    assert body["code"] == code
    assert "down" not in body["detail"] and "schema" not in body["detail"]
    if status == 503 and code == "routing_unavailable":
        assert response["Retry-After"] == "7"


def test_negative_answers_are_cached(client, corridor, provider):
    provider.error = provider_errors.NoRoute("none")
    post(client, TRIP)
    post(client, TRIP)
    assert provider.calls == 1


def test_upstream_budget_is_enforced(client, corridor, provider, settings):
    settings.ROUTING = {**settings.ROUTING, "BUDGET_PER_MINUTE": 1}
    assert post(client, TRIP).status_code == 200
    response = post(client, {"start": "Eastend, KS", "finish": "Westend, KS"})
    assert response.status_code == 503
    assert response.json()["code"] == "upstream_budget_exhausted"
    assert int(response["Retry-After"]) >= 1


def test_throttle_cannot_be_dodged_with_forwarded_for(client, corridor, provider, monkeypatch):
    monkeypatch.setattr(PlanThrottle, "THROTTLE_RATES", {"plans": "2/min"})
    codes = [post(client, TRIP, HTTP_X_FORWARDED_FOR=f"10.0.0.{n}").status_code for n in range(4)]
    assert codes[:2] == [200, 200]
    assert codes[2:] == [429, 429]


def test_api_key_is_required_when_configured(client, corridor, provider, settings):
    settings.PLANNER = {**settings.PLANNER, "API_KEYS": ["secret-one"]}
    denied = post(client, TRIP)
    assert denied.status_code == 401
    assert denied.json()["code"] == "invalid_api_key"
    assert post(client, TRIP, HTTP_X_API_KEY="secret-one").status_code == 200


def test_no_current_batch_is_503(client, corridor, provider):
    ImportBatch.objects.update(is_current=False)
    response = post(client, TRIP)
    assert response.status_code == 503
    assert response.json()["code"] == "data_not_loaded"
    assert client.get("/readyz").status_code == 503


def test_readyz_reports_loaded_stations(client, corridor):
    body = client.get("/readyz").json()
    assert body == {"status": "ready", "stations": 5, "price_batch": "a" * 12}


def test_new_batch_changes_the_plan_id(client, corridor, provider):
    first = post(client, TRIP).json()["plan_id"]
    ImportBatch.objects.filter(pk=corridor.pk).update(sha256="b" * 64)
    from apps.stations import index

    index.reset_index()
    assert post(client, TRIP).json()["plan_id"] != first


def test_total_cost_prices_the_starting_tank_at_the_origin_station(client, corridor, provider):
    add_station(corridor, 199, "Origin", WEST + 0.05, "3.500")
    body = post(client, TRIP).json()
    totals = body["totals"]
    assert totals["start_tank"] == {
        "gallons": "50.000",
        "price_per_gallon": "3.500",
        "price_basis": "origin_station",
        "value_usd": "175.00",
    }
    used = Decimal(totals["gallons_used"])
    assert Decimal(totals["end_tank"]["gallons"]) == Decimal("50.000") - used
    assert Decimal(totals["total_fuel_cost_usd"]) == pytest.approx(
        used * Decimal("3.5"), abs=Decimal("0.02")
    )
    assert Decimal(totals["total_fuel_cost_usd"]) > Decimal(totals["purchased_fuel_cost_usd"])


def test_total_cost_credits_fuel_left_at_the_finish(client, corridor, provider):
    body = post(client, {**TRIP, "options": {"start_fuel_miles": 30}}).json()
    totals = body["totals"]
    bought, used = Decimal(totals["gallons_purchased"]), Decimal(totals["gallons_used"])
    left = Decimal(totals["end_tank"]["gallons"])
    assert left == Decimal("3.000") + bought - used
    assert totals["end_tank"]["price_per_gallon"] == body["fuel_stops"][-1]["price_per_gallon"]


def test_plans_are_gzipped_for_clients_that_accept_it(client, corridor, provider):
    plain = post(client, TRIP)
    zipped = post(client, TRIP, HTTP_ACCEPT_ENCODING="gzip")
    assert zipped.headers["Content-Encoding"] == "gzip"
    assert "Accept-Encoding" in zipped.headers["Vary"]
    assert len(zipped.content) < len(plain.content)


def test_bare_city_name_in_one_state_needs_no_state(client, corridor, provider):
    body = post(client, {"start": "Westend", "finish": "Eastend, KS"}).json()
    assert body["start"] == {"label": "Westend, KS", "state_assumed": False}
    assert "start_state_assumed" not in body["warnings"]


def test_bare_city_name_takes_the_dominant_state_and_says_so(client, corridor, provider):
    add_place("4800001", "Westend", -97.0, lat=31.0, state="TX", aland=0.5)
    body = post(client, {"start": "westend", "finish": "Eastend, KS"}).json()
    assert body["start"] == {"label": "Westend, KS", "state_assumed": True}
    assert "start_state_assumed" in body["warnings"]


def test_bare_city_name_shared_by_similar_cities_lists_candidates(client, corridor, provider):
    add_place("4800001", "Westend", -97.0, lat=31.0, state="TX", aland=2.5)
    response = post(client, {"start": "Westend", "finish": "Eastend, KS"})
    body = response.json()
    assert response.status_code == 422
    assert body["code"] == "ambiguous_location"
    assert [c["name"] for c in body["candidates"]] == ["Westend, KS", "Westend, TX"]
    assert '"Westend, KS"' in body["detail"]


@pytest.mark.parametrize("value", ["66044", "66044-1234"])
def test_zip_code_alone_gets_a_specific_message(client, corridor, provider, value):
    body = post(client, {"start": value, "finish": "Eastend, KS"}).json()
    assert body["code"] == "location_not_found"
    assert "ZIP code" in body["detail"]
