import httpx
import respx

from apps.stations.importers.nominatim import (
    SEARCH_URL,
    LookupTarget,
    NominatimCache,
    fetch_missing,
    parse_answer,
)

HAMLET = {
    "osm_type": "node",
    "osm_id": 151370749,
    "lat": "39.7646887",
    "lon": "-105.6003370",
    "category": "place",
    "type": "hamlet",
    "address": {"state": "Colorado", "ISO3166-2-lvl4": "US-CO", "country_code": "us"},
    "boundingbox": ["39.7446887", "39.7846887", "-105.6203370", "-105.5803370"],
}


def test_parse_answer_keeps_settlements_in_the_right_state():
    shop = {**HAMLET, "category": "shop"}
    other_state = {**HAMLET, "address": {"ISO3166-2-lvl4": "US-UT"}}
    assert parse_answer([shop, other_state], "CO") is None
    answer = parse_answer([shop, HAMLET], "CO")
    assert answer == {
        "lat": 39.76469,
        "lng": -105.60034,
        "radius_mi": answer["radius_mi"],
        "ref": "nominatim:node/151370749",
        "type": "hamlet",
    }
    assert 1.0 < answer["radius_mi"] < 2.5


@respx.mock
def test_fetch_missing_skips_cached_targets_and_paces_requests():
    route = respx.get(SEARCH_URL).mock(return_value=httpx.Response(200, json=[HAMLET]))
    cache = NominatimCache({"CO|CACHED": None})
    pauses: list[float] = []
    targets = [
        LookupTarget("CO", "Colorado", "CACHED", "Cached"),
        LookupTarget("CO", "Colorado", "DUMONT", "Dumont"),
        LookupTarget("CO", "Colorado", "EMPIRE", "Empire"),
    ]
    with httpx.Client() as client:
        fetched = fetch_missing(targets, cache, "test-agent", client=client, sleep=pauses.append)
    assert fetched == 2
    assert route.call_count == 2
    assert pauses == [1.1]
    assert route.calls[0].request.url.params["city"] == "Dumont"
    assert cache.hit("CO", "DUMONT").ref == "nominatim:node/151370749"
    assert cache.hit("CO", "CACHED") is None


def test_cache_round_trips_through_json(tmp_path):
    path = tmp_path / "cache.json"
    NominatimCache({"CO|DUMONT": parse_answer([HAMLET], "CO"), "CO|NOWHERE": None}).save(
        path, "agent"
    )
    loaded = NominatimCache.load(path)
    assert "CO|NOWHERE" in loaded
    assert loaded.hit("CO", "DUMONT").lat == 39.76469
    assert NominatimCache.load(tmp_path / "missing.json").entries == {}
