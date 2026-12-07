"""Normalised name keys shared by the importer and request-time location lookup.

The same functions run on both sides of every match, so a key mismatch can only come
from the data, never from two slightly different normalisation routines.
"""

import re
import unicodedata

_ABBREVIATIONS = (
    (re.compile(r"\bSAINTE\b"), "STE"),
    (re.compile(r"\bSAINT\b"), "ST"),
    (re.compile(r"\bFORT\b"), "FT"),
    (re.compile(r"\bMOUNT\b"), "MT"),
    # Compass prefixes, as in "S Coffeyville" or "N Little Rock".
    (re.compile(r"^N "), "NORTH "),
    (re.compile(r"^S "), "SOUTH "),
    (re.compile(r"^E "), "EAST "),
    (re.compile(r"^W "), "WEST "),
)
_PUNCTUATION = re.compile(r"[.'’`]")  # noqa: RUF001 - the typographic apostrophe is the point
_SEPARATORS = re.compile(r"[-/,]")
_SPACES = re.compile(r"\s+")

# Legal descriptors the Census appends to place and county subdivision names.
_LEGAL_SUFFIX = re.compile(
    r"\s+(CITY AND BOROUGH|CHARTER TOWNSHIP|URBAN COUNTY|CITY|TOWN|VILLAGE|CDP|BOROUGH|"
    r"TOWNSHIP|MUNICIPALITY|PLANTATION|CCD|UT|GORE|GRANT|LOCATION|PURCHASE|COMUNIDAD|"
    r"ZONA URBANA)$"
)
_BALANCE = re.compile(r"\s*\(BALANCE\)$")
# "Nashville-Davidson metropolitan government", "Louisville/Jefferson County metro ...":
# the city people type is the part before the separator.
_CONSOLIDATED = re.compile(r"^(.+?)\s*[-/]\s*.*\b(COUNTY|GOVERNMENT|METRO|SILVER BOW)\b.*$")


def fold(text: str) -> str:
    """NFKC (full-width commas, ligatures), then strip accents: Española becomes Espanola."""
    decomposed = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_key(name: str) -> str:
    """Comparison key for a city name as a person or the price file spells it."""
    key = fold(name).upper()
    key = _PUNCTUATION.sub("", key)
    key = _SEPARATORS.sub(" ", key)
    for pattern, replacement in _ABBREVIATIONS:
        key = pattern.sub(replacement, key)
    return _SPACES.sub(" ", key).strip()


def squash(key: str) -> str:
    """Second-chance key: 'MC ALLEN' and 'MCALLEN' meet here."""
    return key.replace(" ", "")


def place_keys(census_name: str, lsad: str | None) -> tuple[str, str]:
    """Return (name_key, full_key) for a Census Gazetteer name.

    name_key drops the legal descriptor ("Kansas City city" -> KANSAS CITY), the
    "(balance)" marker and the county half of consolidated governments. LSAD 00 means
    the name carries no descriptor ("Carson City"), so nothing is stripped there.
    County subdivisions have no LSAD column and always end in a descriptor.
    full_key keeps the whole name, for inputs that spell the descriptor out.
    """
    upper = _SPACES.sub(" ", fold(census_name).upper()).strip()
    core = _BALANCE.sub("", upper)
    if lsad != "00" or core != upper:
        core = _LEGAL_SUFFIX.sub("", core)
    consolidated = _CONSOLIDATED.match(core)
    if consolidated:
        core = _LEGAL_SUFFIX.sub("", consolidated.group(1))
    return normalize_key(core), normalize_key(upper)
