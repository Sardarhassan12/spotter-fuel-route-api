"""Read the Census Gazetteer files (public domain) straight from their zip archives."""

import csv
import io
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from apps.stations.keys import place_keys
from apps.stations.models import Place

GAZETTEER_VINTAGE = "2024"
REFERENCE_DIR = Path(__file__).resolve().parents[3] / "data" / "reference"
GAZETTEER_FILES = {
    Place.Kind.PLACE: REFERENCE_DIR / f"{GAZETTEER_VINTAGE}_Gaz_place_national.zip",
    Place.Kind.COUSUB: REFERENCE_DIR / f"{GAZETTEER_VINTAGE}_Gaz_cousubs_national.zip",
}
# Corrected points for places whose Census internal point lies far offshore.
POINT_OVERRIDES_FILE = REFERENCE_DIR / "place_points.csv"
# FUNCSTAT S marks statistical areas (CDPs, CCDs); anything else is a legal government.
_STATISTICAL = "S"


@dataclass(frozen=True, slots=True)
class PlaceRecord:
    geoid: str
    kind: str
    state: str
    name: str
    name_key: str
    full_key: str
    incorporated: bool
    aland_sqmi: float
    lat: float
    lng: float


@cache
def point_overrides(path: Path = POINT_OVERRIDES_FILE) -> dict[str, tuple[float, float]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return {
            row["geoid"]: (float(row["lat"]), float(row["lng"])) for row in csv.DictReader(handle)
        }


def read_gazetteer(path: Path, kind: str) -> Iterator[PlaceRecord]:
    overrides = point_overrides()
    with zipfile.ZipFile(path) as archive:
        (member,) = archive.namelist()
        with archive.open(member) as raw:
            reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8"), delimiter="\t")
            for row in reader:
                # The last header cell and its values carry trailing padding.
                cells = {key.strip(): value.strip() for key, value in row.items()}
                lsad = cells.get("LSAD") if kind == Place.Kind.PLACE else None
                name_key, full_key = place_keys(cells["NAME"], lsad)
                lat, lng = overrides.get(
                    cells["GEOID"], (float(cells["INTPTLAT"]), float(cells["INTPTLONG"]))
                )
                yield PlaceRecord(
                    geoid=cells["GEOID"],
                    kind=kind,
                    state=cells["USPS"],
                    name=cells["NAME"],
                    name_key=name_key,
                    full_key=full_key,
                    incorporated=kind == Place.Kind.PLACE and cells["FUNCSTAT"] != _STATISTICAL,
                    aland_sqmi=float(cells["ALAND_SQMI"]),
                    lat=lat,
                    lng=lng,
                )
