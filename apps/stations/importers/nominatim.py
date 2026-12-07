"""One-time Nominatim lookups for cities the Gazetteer cannot place, cached in git.

Nominatim's usage policy allows small one-off jobs at no more than one request a
second with an identifying User-Agent, and asks for results to be cached. The cache
file is committed, so imports on a reviewer's machine never touch the network.
"""

import json
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from apps.stations.importers.gazetteer import REFERENCE_DIR
from apps.stations.importers.locate import GeocodeHit
from engine.geo import haversine_miles

CACHE_FILE = REFERENCE_DIR / "nominatim_cache.json"
SEARCH_URL = "https://nominatim.openstreetmap.org/search"
MIN_INTERVAL_SECONDS = 1.1
_PLACE_CLASSES = {"place", "boundary"}


def cache_key(state: str, name_key: str) -> str:
    return f"{state}|{name_key}"


@dataclass(frozen=True, slots=True)
class LookupTarget:
    state: str
    state_name: str
    name_key: str
    display_name: str


class NominatimCache:
    """JSON file of answers keyed by "ST|NAME KEY". A null answer means "asked, not found"."""

    def __init__(self, entries: dict[str, dict[str, Any] | None]) -> None:
        self.entries = entries

    @classmethod
    def load(cls, path: Path = CACHE_FILE) -> "NominatimCache":
        if not path.exists():
            return cls({})
        return cls(json.loads(path.read_text(encoding="utf-8"))["results"])

    def save(self, path: Path = CACHE_FILE, user_agent: str = "") -> None:
        document = {
            "source": "Nominatim (OpenStreetMap), data (c) OpenStreetMap contributors, ODbL",
            "user_agent": user_agent,
            "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "results": dict(sorted(self.entries.items())),
        }
        path.write_text(json.dumps(document, indent=1, ensure_ascii=False) + "\n", "utf-8")

    def __contains__(self, key: str) -> bool:
        return key in self.entries

    def hit(self, state: str, name_key: str) -> GeocodeHit | None:
        entry = self.entries.get(cache_key(state, name_key))
        if not entry:
            return None
        return GeocodeHit(
            lat=entry["lat"], lng=entry["lng"], radius_mi=entry["radius_mi"], ref=entry["ref"]
        )


def parse_answer(answers: list[dict[str, Any]], state: str) -> dict[str, Any] | None:
    """Keep the first settlement-like answer inside the requested state."""
    for answer in answers:
        address = answer.get("address", {})
        if answer.get("category", answer.get("class")) not in _PLACE_CLASSES:
            continue
        if address.get("ISO3166-2-lvl4") != f"US-{state}":
            continue
        south, north, west, east = (float(v) for v in answer["boundingbox"])
        lat, lng = float(answer["lat"]), float(answer["lon"])
        radius = max(haversine_miles(lat, lng, south, west), haversine_miles(lat, lng, north, east))
        return {
            "lat": round(lat, 5),
            "lng": round(lng, 5),
            "radius_mi": round(radius, 2),
            "ref": f"nominatim:{answer['osm_type']}/{answer['osm_id']}",
            "type": answer.get("type", ""),
        }
    return None


def fetch_missing(
    targets: Iterable[LookupTarget],
    cache: NominatimCache,
    user_agent: str,
    *,
    client: httpx.Client | None = None,
    sleep: Callable[[float], None] = time.sleep,
    on_progress: Callable[[LookupTarget, bool], None] | None = None,
) -> int:
    """Ask Nominatim for every target not yet in the cache, one request at a time."""
    own_client = client is None
    http = client or httpx.Client(headers={"User-Agent": user_agent}, timeout=15.0)
    fetched = 0
    try:
        for target in targets:
            key = cache_key(target.state, target.name_key)
            if key in cache:
                continue
            if fetched:
                sleep(MIN_INTERVAL_SECONDS)
            response = http.get(
                SEARCH_URL,
                params={
                    "city": target.display_name,
                    "state": target.state_name,
                    "countrycodes": "us",
                    "format": "jsonv2",
                    "addressdetails": 1,
                    "limit": 5,
                },
            )
            response.raise_for_status()
            cache.entries[key] = parse_answer(response.json(), target.state)
            fetched += 1
            if on_progress:
                on_progress(target, cache.entries[key] is not None)
    finally:
        if own_client:
            http.close()
    return fetched
