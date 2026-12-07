"""Turn a city name into a position with an honest uncertainty.

Match ladder: alias table, exact key (legal name or full Census name), space-squashed
key, then the committed Nominatim cache. Name plus state is not unique in the
Gazetteer (Springfield, OH has 13 candidates), so the pick is deterministic and the
spread between candidates becomes the uncertainty instead of being ignored.
"""

import csv
import math
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from apps.stations.importers.gazetteer import REFERENCE_DIR
from apps.stations.keys import squash
from apps.stations.models import Locality
from engine.geo import haversine_miles

ALIASES_FILE = REFERENCE_DIR / "place_aliases.csv"
HIGH_CONFIDENCE_SPREAD_MI = 5.0
MEDIUM_CONFIDENCE_SPREAD_MI = 25.0
# A Nominatim answer with a bounding box wider than this is a county or a region, not a town.
NOMINATIM_MAX_RADIUS_MI = 10.0
MIN_UNCERTAINTY_MI = 0.5

Method = Locality.Method
Confidence = Locality.Confidence


@dataclass(frozen=True, slots=True)
class Candidate:
    geoid: str
    kind: str
    incorporated: bool
    aland_sqmi: float
    lat: float
    lng: float

    @property
    def radius_mi(self) -> float:
        return max(MIN_UNCERTAINTY_MI, math.sqrt(self.aland_sqmi / math.pi))


@dataclass(frozen=True, slots=True)
class GeocodeHit:
    """A cached Nominatim answer for one locality."""

    lat: float
    lng: float
    radius_mi: float
    ref: str


@dataclass(frozen=True, slots=True)
class Resolution:
    method: str
    confidence: str
    lat: float | None
    lng: float | None
    uncertainty_mi: float | None
    candidate_count: int
    candidate_spread_mi: float | None
    place_geoid: str | None
    source_ref: str = ""

    @classmethod
    def unresolved(cls, candidate_count: int = 0) -> "Resolution":
        return cls(
            Method.UNRESOLVED, Confidence.NONE, None, None, None, candidate_count, None, None
        )


def load_aliases(path: Path = ALIASES_FILE) -> dict[tuple[str, str], str]:
    with path.open(encoding="utf-8", newline="") as handle:
        return {(row["state"], row["alias"]): row["target"] for row in csv.DictReader(handle)}


def choose(candidates: Iterable[Candidate]) -> tuple[Candidate, float]:
    """Pick incorporated places first, then other places, then larger land area.

    Returns the pick and the spread: how far the farthest other candidate is from it.
    """
    ranked = sorted(
        candidates,
        key=lambda c: (not c.incorporated, c.kind != "place", -c.aland_sqmi, c.geoid),
    )
    pick = ranked[0]
    spread = max((haversine_miles(pick.lat, pick.lng, c.lat, c.lng) for c in ranked), default=0.0)
    return pick, spread


def confidence_for(spread_mi: float) -> str:
    if spread_mi <= HIGH_CONFIDENCE_SPREAD_MI:
        return Confidence.HIGH
    if spread_mi <= MEDIUM_CONFIDENCE_SPREAD_MI:
        return Confidence.MEDIUM
    return Confidence.LOW


def resolve(candidates: list[Candidate], hit: GeocodeHit | None) -> Resolution:
    if not candidates:
        return _from_geocoder(hit) if hit else Resolution.unresolved()

    pick, spread = choose(candidates)
    confidence = confidence_for(spread)
    method = Method.CENSUS_PLACE if pick.kind == "place" else Method.CENSUS_COUSUB
    source_ref = ""
    if confidence == Confidence.LOW and hit is not None:
        # The geocoder breaks the tie when it lands on one of the candidates.
        nearest = min(candidates, key=lambda c: haversine_miles(c.lat, c.lng, hit.lat, hit.lng))
        offset = haversine_miles(nearest.lat, nearest.lng, hit.lat, hit.lng)
        if offset <= max(nearest.radius_mi, HIGH_CONFIDENCE_SPREAD_MI):
            pick, confidence, source_ref = nearest, Confidence.MEDIUM, hit.ref
            method = Method.CENSUS_PLACE if pick.kind == "place" else Method.CENSUS_COUSUB
            spread = max(offset, pick.radius_mi)

    # For an ambiguous name the true station can be at any candidate, so the spread,
    # not the chosen place's own radius, is the honest error bar.
    uncertainty = pick.radius_mi if confidence == Confidence.HIGH else max(pick.radius_mi, spread)
    return Resolution(
        method=method,
        confidence=confidence,
        lat=pick.lat,
        lng=pick.lng,
        uncertainty_mi=round(uncertainty, 2),
        candidate_count=len(candidates),
        candidate_spread_mi=round(spread, 2),
        place_geoid=pick.geoid,
        source_ref=source_ref,
    )


def _from_geocoder(hit: GeocodeHit) -> Resolution:
    confidence = Confidence.MEDIUM if hit.radius_mi <= NOMINATIM_MAX_RADIUS_MI else Confidence.LOW
    return Resolution(
        method=Method.NOMINATIM,
        confidence=confidence,
        lat=hit.lat,
        lng=hit.lng,
        uncertainty_mi=round(max(hit.radius_mi, MIN_UNCERTAINTY_MI), 2),
        candidate_count=0,
        candidate_spread_mi=None,
        place_geoid=None,
        source_ref=hit.ref,
    )


class PlaceDirectory:
    """In-memory Gazetteer index for the import, where thousands of lookups run at once."""

    def __init__(
        self,
        rows: Iterable[tuple[str, str, str, str, str, bool, float, float, float]],
        aliases: dict[tuple[str, str], str],
    ) -> None:
        self._aliases = aliases
        self._by_key: dict[tuple[str, str], dict[str, Candidate]] = defaultdict(dict)
        self._by_squashed: dict[tuple[str, str], dict[str, Candidate]] = defaultdict(dict)
        for geoid, kind, state, name_key, full_key, incorporated, aland, lat, lng in rows:
            candidate = Candidate(geoid, kind, incorporated, aland, lat, lng)
            self._by_key[(state, name_key)][geoid] = candidate
            self._by_key[(state, full_key)][geoid] = candidate
            self._by_squashed[(state, squash(name_key))][geoid] = candidate

    def candidates(self, state: str, key: str) -> list[Candidate]:
        key = self._aliases.get((state, key), key)
        found = self._by_key.get((state, key)) or self._by_squashed.get((state, squash(key)))
        return list(found.values()) if found else []
