"""Read the Census Gazetteer files (public domain) straight from their zip archives."""

import csv
import io
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from apps.stations.keys import place_keys
from apps.stations.models import Place

GAZETTEER_VINTAGE = "2024"
REFERENCE_DIR = Path(__file__).resolve().parents[3] / "data" / "reference"
GAZETTEER_FILES = {
    Place.Kind.PLACE: REFERENCE_DIR / f"{GAZETTEER_VINTAGE}_Gaz_place_national.zip",
    Place.Kind.COUSUB: REFERENCE_DIR / f"{GAZETTEER_VINTAGE}_Gaz_cousubs_national.zip",
}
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


def read_gazetteer(path: Path, kind: str) -> Iterator[PlaceRecord]:
    with zipfile.ZipFile(path) as archive:
        (member,) = archive.namelist()
        with archive.open(member) as raw:
            reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8"), delimiter="\t")
            for row in reader:
                # The last header cell and its values carry trailing padding.
                cells = {key.strip(): value.strip() for key, value in row.items()}
                lsad = cells.get("LSAD") if kind == Place.Kind.PLACE else None
                name_key, full_key = place_keys(cells["NAME"], lsad)
                yield PlaceRecord(
                    geoid=cells["GEOID"],
                    kind=kind,
                    state=cells["USPS"],
                    name=cells["NAME"],
                    name_key=name_key,
                    full_key=full_key,
                    incorporated=kind == Place.Kind.PLACE and cells["FUNCSTAT"] != _STATISTICAL,
                    aland_sqmi=float(cells["ALAND_SQMI"]),
                    lat=float(cells["INTPTLAT"]),
                    lng=float(cells["INTPTLONG"]),
                )
