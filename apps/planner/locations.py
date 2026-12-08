"""Resolve a request's start or finish to a point inside the contiguous USA.

Accepted forms: "City, ST", "City ST", full state names, an optional ZIP and an
optional ", USA" suffix, a bare city name, or {"lat": .., "lng": ..}. Lookups use the
indexed Gazetteer table; the cities the price file names are a fallback, so every
station city works.

A bare name ("Denver") is taken when one state clearly owns it: the only match, or a
city with at least DOMINANT_AREA_RATIO times the land area of the next state's largest
match. The Gazetteer carries no population, so land area is the size measure; the
response then says the state was assumed. Anything closer ("Springfield",
"Kansas City") is ambiguous and the error lists the candidates as "City, ST".
"""

import re
from dataclasses import dataclass
from functools import cache
from itertools import combinations

from django.db.models import Q

from apps.planner import errors
from apps.stations.importers.locate import Candidate, choose, load_aliases
from apps.stations.keys import fold, normalize_key
from apps.stations.models import Locality, Place
from apps.stations.states import STATES
from engine import boundary
from engine.geo import haversine_miles

# Two incorporated places this far apart are different cities, not one city's parts.
AMBIGUITY_SPREAD_MI = 25.0
MAX_AMBIGUOUS_CANDIDATES = 5
# The 1:5M outline is coarse: 24 small coastal towns' points sit up to 1.2 mi outside it.
# Anything further out is a real offshore point and needs a place_points.csv override.
MAX_SHORE_SNAP_MI = 3.0
EXAMPLE = 'use "City, ST" such as "Dallas, TX", or {"lat": 32.78, "lng": -96.8}'
DOMINANT_AREA_RATIO = 3.0

_COUNTRY_SUFFIX = re.compile(r"[\s,]+(USA|U\.S\.A\.|US|U\.S\.|UNITED STATES)$", re.IGNORECASE)
_ZIP_SUFFIX = re.compile(r"[\s,]+\d{5}(-\d{4})?$")
_ZIP_ONLY = re.compile(r"^\d{5}(-\d{4})?$")
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class Location:
    lat: float
    lng: float
    label: str
    # True when the request named a bare city and we chose its state.
    state_assumed: bool = False


@dataclass(frozen=True, slots=True)
class _Named:
    candidate: Candidate
    name: str


@cache
def _state_lookup() -> dict[str, tuple[str, bool]]:
    """Code or upper-case name to (code, in scope). Canadian provinces are out of scope."""
    lookup: dict[str, tuple[str, bool]] = {}
    for state in STATES:
        lookup[state.code] = (state.code, state.in_scope)
        lookup[state.name.upper()] = (state.code, state.in_scope)
    return lookup


@cache
def _aliases() -> dict[tuple[str, str], str]:
    return load_aliases()


def resolve_location(value: str | dict[str, float], field: str) -> Location:
    if isinstance(value, dict):
        return _from_coordinates(value["lat"], value["lng"], field)
    return _from_text(value, field)


def _from_coordinates(lat: float, lng: float, field: str) -> Location:
    if not boundary.contains(lat, lng):
        hint = (
            " The values look swapped: lat is north-south, lng is east-west."
            if boundary.contains(lng, lat)
            else ""
        )
        raise errors.LocationOutsideUsa(
            f"{field} is outside the contiguous USA.{hint}", field=field
        )
    return Location(lat, lng, f"{lat:.4f}, {lng:.4f}")


def split_city_state(text: str) -> tuple[str, str] | None:
    """('Chicago', 'IL') from the accepted spellings, or None if no state is recognisable."""
    cleaned = _SPACES.sub(" ", fold(text)).strip()
    cleaned = _COUNTRY_SUFFIX.sub("", cleaned)
    cleaned = _ZIP_SUFFIX.sub("", cleaned).strip(" ,")
    lookup = _state_lookup()
    if "," in cleaned:
        city, state = (part.strip() for part in cleaned.rsplit(",", 1))
        found = lookup.get(state.upper())
        return (city, state.upper()) if found and city else None
    words = cleaned.split(" ")
    # Longest state name first: "West Virginia" must not be read as "Virginia".
    for size in (3, 2, 1):
        if len(words) > size:
            state = " ".join(words[-size:]).upper()
            if state in lookup:
                return " ".join(words[:-size]), state
    return None


def _from_text(text: str, field: str) -> Location:
    parts = split_city_state(text)
    if parts is None:
        return _from_bare_name(text, field)
    city, state_text = parts
    code, in_scope = _state_lookup()[state_text]
    if not in_scope:
        raise errors.LocationOutsideUsa(
            f"{field} is outside the contiguous USA; Alaska, Hawaii, Puerto Rico and Canada "
            "are not served.",
            field=field,
        )
    key = normalize_key(city)
    key = _aliases().get((code, key), key)
    candidates = _gazetteer_candidates(code, key)
    if candidates:
        return _pick(candidates, f"{city}, {code}", field)
    locality = (
        Locality.objects.filter(state_id=code, name_key=key, lat__isnull=False)
        .only("lat", "lng")
        .first()
    )
    if locality is None or locality.lat is None or locality.lng is None:
        raise errors.LocationNotFound(f"{field} was not found; {EXAMPLE}.", field=field)
    return _inside(Location(locality.lat, locality.lng, f"{city}, {code}"), field)


def _from_bare_name(text: str, field: str) -> Location:
    cleaned = _COUNTRY_SUFFIX.sub("", _SPACES.sub(" ", fold(text)).strip()).strip(" ,")
    if _ZIP_ONLY.match(cleaned):
        raise errors.LocationNotFound(
            f"{field} is a ZIP code, which is not supported on its own; {EXAMPLE}.",
            field=field,
        )
    key = normalize_key(cleaned)
    in_scope = [code for code, (_, ok) in _state_lookup().items() if ok and len(code) == 2]
    rows = list(
        Place.objects.filter(Q(name_key=key) | Q(full_key=key), state_id__in=in_scope).values_list(
            "geoid", "kind", "incorporated", "aland_sqmi", "lat", "lng", "name", "state"
        )
    )
    if not rows:
        raise errors.LocationNotFound(
            f"{field} was not found as a US city; {EXAMPLE}.", field=field
        )
    by_state: dict[str, list[_Named]] = {}
    for row in rows:
        by_state.setdefault(row[7], []).append(_Named(Candidate(*row[:6]), row[6]))
    # Each state's best match, largest first: incorporated beats CDP, then land area.
    ranked = sorted(
        ((code, choose(c.candidate for c in named)[0]) for code, named in by_state.items()),
        key=lambda item: (not item[1].incorporated, -item[1].aland_sqmi, item[0]),
    )
    city = cleaned.title() if cleaned.islower() or cleaned.isupper() else cleaned
    top_code, top = ranked[0]
    # A town or CDP elsewhere does not compete with an incorporated city of that name.
    rivals = [pick for _, pick in ranked[1:] if pick.incorporated or not top.incorporated]
    dominant = not rivals or top.aland_sqmi >= DOMINANT_AREA_RATIO * max(rivals[0].aland_sqmi, 1e-9)
    if not dominant:
        raise errors.AmbiguousLocation(
            f'{field} names a city in several states; add the state, e.g. "{city}, {top_code}".',
            field=field,
            candidates=[
                {"name": f"{city}, {code}", "lat": round(pick.lat, 4), "lng": round(pick.lng, 4)}
                for code, pick in ranked[:MAX_AMBIGUOUS_CANDIDATES]
            ],
        )
    location = _pick(by_state[top_code], f"{city}, {top_code}", field)
    return Location(location.lat, location.lng, location.label, state_assumed=len(ranked) > 1)


def _gazetteer_candidates(state: str, key: str) -> list[_Named]:
    rows = Place.objects.filter(Q(name_key=key) | Q(full_key=key), state_id=state).values_list(
        "geoid", "kind", "incorporated", "aland_sqmi", "lat", "lng", "name"
    )
    return [_Named(Candidate(*row[:6]), row[6]) for row in rows]


def _pick(candidates: list[_Named], label: str, field: str) -> Location:
    incorporated = [c for c in candidates if c.candidate.incorporated]
    far_apart = any(
        haversine_miles(a.candidate.lat, a.candidate.lng, b.candidate.lat, b.candidate.lng)
        > AMBIGUITY_SPREAD_MI
        for a, b in combinations(incorporated, 2)
    )
    if far_apart:
        largest = sorted(incorporated, key=lambda c: -c.candidate.aland_sqmi)
        raise errors.AmbiguousLocation(
            f"{field} matches several cities; send coordinates to pick one.",
            field=field,
            candidates=[
                {"name": c.name, "lat": round(c.candidate.lat, 4), "lng": round(c.candidate.lng, 4)}
                for c in largest[:MAX_AMBIGUOUS_CANDIDATES]
            ],
        )
    pick, _ = choose(c.candidate for c in candidates)
    return _inside(Location(pick.lat, pick.lng, label), field)


def _inside(location: Location, field: str) -> Location:
    """Move a named place onto land when its recorded point is just offshore."""
    if boundary.contains(location.lat, location.lng):
        return location
    lat, lng, miles = boundary.nearest_inside(location.lat, location.lng)
    if miles > MAX_SHORE_SNAP_MI:
        raise errors.LocationOutsideUsa(f"{field} is outside the contiguous USA.", field=field)
    return Location(lat, lng, location.label)
