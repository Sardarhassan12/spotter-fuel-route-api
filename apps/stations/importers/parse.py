"""Parse and validate the OPIS price file. Pure: no database access.

The file is not a clean relation (no key, exact duplicate rows, one double-encoded
name), so every row is either turned into a typed PriceRow or rejected with a reason.
"""

import csv
import io
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from apps.stations.models import RejectedRow

EXPECTED_HEADER = (
    "OPIS Truckstop ID",
    "Truckstop Name",
    "Address",
    "City",
    "State",
    "Rack ID",
    "Retail Price",
)
# Strict on purpose: Decimal() alone accepts "1e1", "-0" and "NaN", and more than eight
# decimals would not fit numeric(10, 8).
_PRICE = re.compile(r"^[0-9]{1,2}\.[0-9]{1,8}$")
_POSITIVE_INT = re.compile(r"^[1-9][0-9]{0,9}$")
_SPACES = re.compile(r"\s+")
_MOJIBAKE_MARKERS = ("â€", "Ã", "Â")
MAX_PRICE = Decimal(20)

Reason = RejectedRow.Reason


@dataclass(frozen=True, slots=True)
class PriceRow:
    row_number: int
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    rack_id: int
    price: Decimal


@dataclass(frozen=True, slots=True)
class Rejection:
    row_number: int
    reason: str
    raw_line: str


@dataclass(slots=True)
class ParseResult:
    rows: list[PriceRow] = field(default_factory=list)
    rejects: list[Rejection] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.rows) + len(self.rejects)


class PriceFileError(ValueError):
    """The file as a whole is unusable (wrong header, not UTF-8)."""


def repair_mojibake(text: str) -> str:
    """Undo UTF-8 that was decoded as cp1252 once ("Stuckeyâ€™s" -> "Stuckey's")."""
    if not any(marker in text for marker in _MOJIBAKE_MARKERS):
        return text
    try:
        return text.encode("cp1252").decode("utf-8")
    except UnicodeError:
        return text


def clean_text(text: str) -> str:
    return _SPACES.sub(" ", repair_mojibake(text)).strip()


def parse_price(text: str) -> Decimal | None:
    if not _PRICE.match(text):
        return None
    price = Decimal(text)
    return price if Decimal(0) < price < MAX_PRICE else None


def parse_price_file(path: Path, state_scope: Mapping[str, bool]) -> ParseResult:
    """Read the file and split it into valid US rows and rejects.

    state_scope maps every known state or province code to whether it is in scope
    (contiguous US plus DC); codes missing from it are unknown.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise PriceFileError(f"{path.name} is not UTF-8") from exc

    reader = csv.reader(io.StringIO(text, newline=""))
    header = tuple(cell.strip() for cell in next(reader, ()))
    if header != EXPECTED_HEADER:
        raise PriceFileError(f"unexpected header {header!r}")

    result = ParseResult()
    for row_number, cells in enumerate(reader, start=2):
        if not cells:
            continue
        outcome = _parse_row(row_number, cells, state_scope)
        if isinstance(outcome, PriceRow):
            result.rows.append(outcome)
        else:
            result.rejects.append(outcome)
    return result


def _parse_row(
    row_number: int, cells: list[str], state_scope: Mapping[str, bool]
) -> PriceRow | Rejection:
    def reject(reason: str) -> Rejection:
        buffer = io.StringIO()
        csv.writer(buffer, lineterminator="").writerow(cells)
        return Rejection(row_number, reason, buffer.getvalue())

    if len(cells) != len(EXPECTED_HEADER):
        return reject(Reason.MALFORMED_ROW)
    opis_id, name, address, city, state, rack_id, price_text = (clean_text(c) for c in cells)
    if not all((opis_id, name, address, city, state, rack_id, price_text)):
        return reject(Reason.MISSING_FIELD)
    if not (_POSITIVE_INT.match(opis_id) and _POSITIVE_INT.match(rack_id)):
        return reject(Reason.MALFORMED_ROW)
    state = state.upper()
    if state not in state_scope:
        return reject(Reason.UNKNOWN_STATE)
    if not state_scope[state]:
        return reject(Reason.OUTSIDE_SCOPE_COUNTRY)
    price = parse_price(price_text)
    if price is None:
        return reject(Reason.INVALID_PRICE)
    return PriceRow(
        row_number=row_number,
        opis_id=int(opis_id),
        name=name,
        address=address,
        city=city,
        state=state,
        rack_id=int(rack_id),
        price=price,
    )
