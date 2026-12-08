import json

import httpx
import pytest
import respx

from providers.errors import (
    NoRoadNearLocation,
    NoRoute,
    RouteTooLong,
    RoutingBadResponse,
    RoutingMisconfigured,
    RoutingUnavailable,
)
from providers.factory import FALLBACK_WARNING, choose_provider
from providers.http import build_client
from providers.ors import OpenRouteServiceProvider
from providers.osrm import OsrmProvider
from providers.ports import LatLng

ORS_URL = "https://ors.test/v2/directions/driving-car/geojson"
OSRM_BASE = "https://osrm.test"
CHICAGO, DALLAS = LatLng(41.88, -87.63), LatLng(32.78, -96.8)
LINE = [[-87.63, 41.88], [-90.0, 38.6], [-96.8, 32.78]]
ORS_OK = {
    "type": "FeatureCollection",
    "features": [
        {
            "geometry": {"type": "LineString", "coordinates": LINE},
            "properties": {"summary": {"distance": 1_485_000.0, "duration": 49_000.0}},
        }
    ],
}
OSRM_OK = {
    "code": "Ok",
    "routes": [{"geometry": {"coordinates": LINE}, "distance": 1_485_000.0, "duration": 49_000.0}],
}
CONFIG = {
    "PROVIDER": "auto",
    "ORS_API_KEY": "",
    "ORS_BASE_URL": "https://ors.test",
    "ORS_AVOID_BORDERS": True,
    "OSRM_BASE_URL": OSRM_BASE,
    "SNAP_RADIUS_METERS": 10_000,
    "CONNECT_TIMEOUT_SECONDS": 1.0,
    "READ_TIMEOUT_SECONDS": 1.0,
}


@pytest.fixture
def ors():
    client = build_client("test-agent", 1.0, 1.0)
    yield OpenRouteServiceProvider(client, "https://ors.test/", "secret-key", 10_000, True)
    client.close()


@pytest.fixture
def osrm():
    client = build_client("test-agent", 1.0, 1.0)
    yield OsrmProvider(client, OSRM_BASE, 10_000)
    client.close()


@respx.mock
def test_ors_request_shape_and_parsing(ors):
    route = respx.post(ORS_URL).mock(return_value=httpx.Response(200, json=ORS_OK))
    result = ors.route(CHICAGO, DALLAS)
    request = route.calls.last.request
    body = request.read().decode()
    assert request.headers["Authorization"] == "secret-key"
    assert request.headers["User-Agent"] == "test-agent"
    assert '"coordinates":[[-87.63,41.88],[-96.8,32.78]]' in body.replace(" ", "")
    assert '"radiuses":[10000,10000]' in body.replace(" ", "")
    assert "avoid_borders" in body
    assert result.lat.tolist() == [41.88, 38.6, 32.78]
    assert result.distance_miles == pytest.approx(922.7, abs=0.1)
    assert result.duration_hours == pytest.approx(13.61, abs=0.01)


@respx.mock
def test_ors_drops_avoid_borders_when_rejected(ors):
    route = respx.post(ORS_URL).mock(
        side_effect=[
            httpx.Response(400, json={"error": {"code": 2003, "message": "bad option"}}),
            httpx.Response(200, json=ORS_OK),
        ]
    )
    ors.route(CHICAGO, DALLAS)
    assert route.call_count == 2
    assert "avoid_borders" not in route.calls.last.request.read().decode()


@pytest.mark.parametrize(
    ("status", "body", "headers", "error"),
    [
        (401, {}, {}, RoutingMisconfigured),
        (403, {"error": "Daily quota reached"}, {}, RoutingMisconfigured),
        (429, {}, {"Retry-After": "17"}, RoutingUnavailable),
        (404, {"error": {"code": 2010}}, {}, NoRoadNearLocation),
        (404, {"error": {"code": 2009}}, {}, NoRoute),
        (400, {"error": {"code": 2004}}, {}, RouteTooLong),
        (400, {"error": {"code": 2099}}, {}, RoutingBadResponse),
        (502, {}, {}, RoutingUnavailable),
        (200, {"features": []}, {}, RoutingBadResponse),
        (200, {"features": [{"geometry": {"coordinates": [[1, 2]]}}]}, {}, RoutingBadResponse),
    ],
)
@respx.mock
def test_ors_error_mapping(ors, status, body, headers, error):
    respx.post(ORS_URL).mock(return_value=httpx.Response(status, json=body, headers=headers))
    with pytest.raises(error) as excinfo:
        ors.route(CHICAGO, DALLAS)
    if status == 429:
        assert excinfo.value.retry_after_seconds == 17
    assert "secret-key" not in str(excinfo.value)


@respx.mock
def test_ors_timeout_and_connection_failure(ors):
    respx.post(ORS_URL).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(RoutingUnavailable):
        ors.route(CHICAGO, DALLAS)
    respx.post(ORS_URL).mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(RoutingUnavailable):
        ors.route(CHICAGO, DALLAS)


@respx.mock
def test_ors_non_json_body_is_a_bad_response(ors):
    respx.post(ORS_URL).mock(return_value=httpx.Response(200, text="<html>"))
    with pytest.raises(RoutingBadResponse):
        ors.route(CHICAGO, DALLAS)


@pytest.mark.parametrize(
    "coordinates",
    [[[-87.6, 41.8], [float("nan"), 30.0]], [[-87.6, 141.8], [-90, 30]], [["a", "b"], [1, 2]]],
)
@respx.mock
def test_untrusted_geometry_is_validated(ors, coordinates):
    payload = {
        "features": [
            {
                "geometry": {"coordinates": coordinates},
                "properties": {"summary": {"distance": 1.0, "duration": 1.0}},
            }
        ]
    }
    # json.dumps writes NaN as a bare token, as a misbehaving server would.
    respx.post(ORS_URL).mock(return_value=httpx.Response(200, content=json.dumps(payload)))
    with pytest.raises(RoutingBadResponse):
        ors.route(CHICAGO, DALLAS)


@respx.mock
def test_osrm_request_and_errors(osrm):
    route = respx.get(url__startswith=f"{OSRM_BASE}/route/v1/driving/").mock(
        return_value=httpx.Response(200, json=OSRM_OK)
    )
    result = osrm.route(CHICAGO, DALLAS)
    request = route.calls.last.request
    assert "-87.63,41.88;-96.8,32.78" in request.url.path
    assert request.url.params["radiuses"] == "10000;10000"
    assert result.distance_miles == pytest.approx(922.7, abs=0.1)

    for code, error in [
        ("NoSegment", NoRoadNearLocation),
        ("NoRoute", NoRoute),
        ("X", RoutingBadResponse),
    ]:
        route.mock(return_value=httpx.Response(400, json={"code": code}))
        with pytest.raises(error):
            osrm.route(CHICAGO, DALLAS)
    route.mock(return_value=httpx.Response(503))
    with pytest.raises(RoutingUnavailable):
        osrm.route(CHICAGO, DALLAS)
    route.mock(return_value=httpx.Response(429))
    with pytest.raises(RoutingUnavailable):
        osrm.route(CHICAGO, DALLAS)
    route.mock(side_effect=httpx.ConnectTimeout("slow"))
    with pytest.raises(RoutingUnavailable):
        osrm.route(CHICAGO, DALLAS)


def test_no_key_falls_back_to_osrm_with_a_warning():
    choice = choose_provider(CONFIG, "agent")
    assert choice.provider.name == "osrm"
    assert choice.warnings == (FALLBACK_WARNING,)


def test_key_selects_ors_and_explicit_osrm_is_not_flagged():
    assert choose_provider({**CONFIG, "ORS_API_KEY": "k"}, "a").provider.name == "openrouteservice"
    explicit = choose_provider({**CONFIG, "PROVIDER": "osrm"}, "a")
    assert (explicit.provider.name, explicit.warnings) == ("osrm", ())


TULSA = LatLng(36.15, -95.99)


@respx.mock
def test_osrm_routes_through_via_points_in_order(osrm):
    route = respx.get(url__startswith=f"{OSRM_BASE}/route/v1/driving/").mock(
        return_value=httpx.Response(200, json=OSRM_OK)
    )
    osrm.route(CHICAGO, DALLAS, via=(TULSA,))
    request = route.calls.last.request
    assert "-87.63,41.88;-95.99,36.15;-96.8,32.78" in request.url.path
    assert request.url.params["radiuses"] == "10000;10000;10000"


@respx.mock
def test_ors_routes_through_via_points_in_order(ors):
    route = respx.post(ORS_URL).mock(return_value=httpx.Response(200, json=ORS_OK))
    ors.route(CHICAGO, DALLAS, via=(TULSA,))
    body = json.loads(route.calls.last.request.read())
    assert body["coordinates"] == [[-87.63, 41.88], [-95.99, 36.15], [-96.8, 32.78]]
    assert body["radiuses"] == [10_000] * 3
