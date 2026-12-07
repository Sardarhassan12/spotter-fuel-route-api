import io
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
from django.core.management import call_command

pytest_plugins = ["tests.support.planner"]

FIXTURES = Path(__file__).parent / "fixtures"
SAMPLE_CSV = Path(__file__).resolve().parents[1] / "data" / "sample" / "stations_sample.csv"
PRICE_HEADER = "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"

PLACE_HEADER = (
    "USPS\tGEOID\tANSICODE\tNAME\tLSAD\tFUNCSTAT\tALAND\tAWATER\tALAND_SQMI\tAWATER_SQMI"
    "\tINTPTLAT\tINTPTLONG                     "
)
COUSUB_HEADER = (
    "USPS\tGEOID\tANSICODE\tNAME\tFUNCSTAT\tALAND\tAWATER\tALAND_SQMI\tAWATER_SQMI"
    "\tINTPTLAT\tINTPTLONG                     "
)
# (state, geoid, name, lsad, funcstat, aland_sqmi, lat, lng): a handful of real places.
SMALL_PLACES = [
    ("OK", "4007300", "Big Cabin town", "43", "A", 1.0, 36.536, -95.2213),
    ("WI", "5580075", "Tomah city", "25", "A", 8.2, 43.9858, -90.5056),
    ("TN", "4752006", "Nashville-Davidson metropolitan government (balance)", "00", "F",
     475.0, 36.1716, -86.785),
    ("ID", "1608830", "Boise City city", "25", "A", 84.0, 43.6007, -116.2312),
    ("TX", "4848072", "Mesquite city", "25", "A", 47.0, 32.7629, -96.5888),
    ("TX", "4848084", "Mesquite CDP", "57", "S", 0.6, 26.3626, -98.0126),
    ("IL", "1714000", "Chicago city", "25", "A", 227.7, 41.8373, -87.6862),
]  # fmt: skip
SMALL_COUSUBS = [
    ("OK", "4003790100", "Big Cabin CCD", "S", 50.0, 36.55, -95.25),
]


def write_gazetteer(directory: Path) -> tuple[Path, Path]:
    """Write tiny Gazetteer zips in the Census layout, padding and all."""
    place_lines = [PLACE_HEADER] + [
        f"{st}\t{geoid}\t0\t{name}\t{lsad}\t{fs}\t0\t0\t{aland}\t0\t{lat}\t{lng}   "
        for st, geoid, name, lsad, fs, aland, lat, lng in SMALL_PLACES
    ]
    cousub_lines = [COUSUB_HEADER] + [
        f"{st}\t{geoid}\t0\t{name}\t{fs}\t0\t0\t{aland}\t0\t{lat}\t{lng}   "
        for st, geoid, name, fs, aland, lat, lng in SMALL_COUSUBS
    ]
    paths = []
    for stem, lines in (("place", place_lines), ("cousub", cousub_lines)):
        path = directory / f"{stem}.zip"
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(f"{stem}.txt", "\n".join(lines) + "\n")
        path.write_bytes(buffer.getvalue())
        paths.append(path)
    return paths[0], paths[1]


@pytest.fixture
def small_gazetteer(db, tmp_path):
    place_file, cousub_file = write_gazetteer(tmp_path)
    call_command(
        "load_gazetteer", place_file=place_file, cousub_file=cousub_file, stdout=io.StringIO()
    )


@pytest.fixture
def price_file(tmp_path: Path) -> Callable[..., Path]:
    """Factory: write a price CSV from data lines and return its path."""

    def make(*lines: str, name: str = "prices.csv") -> Path:
        path = tmp_path / name
        path.write_text(PRICE_HEADER + "".join(f"{line}\n" for line in lines), encoding="utf-8")
        return path

    return make
