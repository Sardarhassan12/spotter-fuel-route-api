import json
import re

import pytest
from django.core import signing
from rest_framework.test import APIClient

from apps.planner import map_tokens

pytestmark = pytest.mark.django_db

TRIP = {"start": "Westend, KS", "finish": "Eastend, KS", "options": {"start_fuel_miles": 100}}


@pytest.fixture
def client() -> APIClient:
    return APIClient()


def plan(client, body=TRIP):
    return client.post("/api/v1/fuel-plans", json.dumps(body), content_type="application/json")


def test_map_page_shows_route_stops_and_attribution(client, corridor, provider):
    map_url = plan(client).json()["map_url"]
    response = client.get(map_url)
    html = response.content.decode()
    assert response.status_code == 200
    assert "BRAVO FUEL" in html
    assert "OpenStreetMap contributors" in html
    assert "planner/vendor/leaflet/leaflet.js" in html
    data = json.loads(re.search(r'id="map-data"[^>]*>(.*?)</script>', html, re.S).group(1))
    assert data["stops"] and len(data["route"]) >= 2


def test_map_page_sets_a_strict_csp_with_a_nonce(client, corridor, provider):
    response = client.get(plan(client).json()["map_url"])
    policy = response["Content-Security-Policy"]
    nonce = re.search(r"'nonce-([^']+)'", policy).group(1)
    assert "default-src 'none'" in policy
    assert "https://tile.openstreetmap.org" in policy
    assert "unsafe-inline" not in policy
    scripts = re.findall(r"<script[^>]*src=[^>]*>", response.content.decode())
    assert scripts and all(f'nonce="{nonce}"' in tag for tag in scripts)
    assert response["X-Frame-Options"] == "DENY"
    assert response["Referrer-Policy"] == "strict-origin-when-cross-origin"


def test_station_names_cannot_inject_markup(client, corridor, provider):
    from apps.stations.models import Station

    Station.objects.filter(opis_id=102).update(name="</script><img src=x onerror=alert(1)>")
    from apps.stations import index

    index.reset_index()
    html = client.get(plan(client).json()["map_url"]).content.decode()
    assert "<img src=x" not in html
    assert "</script><img" not in html


def test_map_recomputes_after_the_plan_cache_is_gone(client, corridor, provider):
    from django.core.cache import cache

    map_url = plan(client).json()["map_url"]
    cache.clear()
    assert client.get(map_url).status_code == 200


def test_strict_infeasible_trip_still_draws_the_route_and_gaps(
    client, corridor, provider, settings
):
    settings.FUEL = {**settings.FUEL, "MAX_RANGE_MILES": 40, "DEFAULT_START_FUEL_MILES": 40}
    trip = {"start": "Westend, KS", "finish": "Eastend, KS", "options": {"strict": True}}
    body = plan(client, trip).json()
    response = client.get(body["map_url"])
    assert response.status_code == 422
    assert "No listed station reachable between mile" in response.content.decode()


def test_best_effort_map_shows_gaps_and_estimated_stops(client, corridor, provider, settings):
    settings.FUEL = {**settings.FUEL, "MAX_RANGE_MILES": 40, "DEFAULT_START_FUEL_MILES": 40}
    body = plan(client, {"start": "Westend, KS", "finish": "Eastend, KS"}).json()
    response = client.get(body["map_url"])
    page = response.content.decode()
    assert response.status_code == 200
    assert "No listed station reachable between mile" in page
    assert "Unlisted station (estimate)" in page
    assert '"estimated": true' in page


def test_tampered_and_expired_links(client, corridor, provider, settings):
    map_url = plan(client).json()["map_url"]
    tampered = client.get(map_url[:-3] + "abc")
    assert tampered.status_code == 400
    settings.PLANNER = {**settings.PLANNER, "MAP_TOKEN_MAX_AGE": -1}
    assert client.get(map_url).status_code == 410


def test_valid_signature_with_a_bad_payload_is_400(client, corridor):
    token = map_tokens.make_token({"start": "nope"})
    assert client.get(f"/maps/{token}").status_code == 400
    assert signing.dumps({}, salt="other")  # a different salt is a bad signature too
    assert client.get(f"/maps/{signing.dumps({}, salt='other')}").status_code == 400


def test_map_access_lines_are_not_logged():
    import logging

    from common.logging import OmitMapPathsFilter

    record = logging.LogRecord("django.server", 20, "", 0, '"GET /maps/abc HTTP/1.1" 200', (), None)
    assert OmitMapPathsFilter().filter(record) is False
