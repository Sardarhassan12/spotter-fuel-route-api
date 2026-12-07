"""Load a price file into the database: idempotent, atomic and self-checking."""

import hashlib
import logging
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from django.db import transaction
from django.utils import timezone

from apps.stations.importers.gazetteer import GAZETTEER_VINTAGE
from apps.stations.importers.locate import PlaceDirectory, Resolution, load_aliases, resolve
from apps.stations.importers.nominatim import NominatimCache
from apps.stations.importers.parse import ParseResult, PriceRow, parse_price_file
from apps.stations.keys import normalize_key
from apps.stations.models import (
    ImportBatch,
    Locality,
    Place,
    PriceObservation,
    RejectedRow,
    State,
    Station,
)

logger = logging.getLogger(__name__)
_BATCH_SIZE = 2000


class ImportIntegrityError(RuntimeError):
    """The loaded data broke a rule SQL cannot express."""


@dataclass(frozen=True, slots=True)
class ImportOutcome:
    batch: ImportBatch
    reused: bool


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def import_stations(path: Path, cache: NominatimCache | None = None) -> ImportOutcome:
    """Load one price file. The same file (by SHA-256) is never loaded twice.

    Loading A, then B, then A again makes A current again instead of silently
    leaving B in place.
    """
    digest = sha256_file(path)
    done = ImportBatch.objects.filter(sha256=digest, status=ImportBatch.Status.SUCCEEDED).first()
    if done:
        _activate(done)
        return ImportOutcome(done, reused=True)

    # A crashed earlier attempt of the same file: CASCADE removes its partial rows.
    ImportBatch.objects.filter(sha256=digest).delete()
    batch = ImportBatch.objects.create(
        source_filename=path.name,
        sha256=digest,
        gazetteer_vintage=GAZETTEER_VINTAGE,
        status=ImportBatch.Status.RUNNING,
        started_at=timezone.now(),
    )
    try:
        scope = dict(State.objects.values_list("code", "in_scope"))
        parsed = parse_price_file(path, scope)
        with transaction.atomic():
            _load(batch, parsed, cache or NominatimCache.load())
    except Exception as exc:
        ImportBatch.objects.filter(pk=batch.pk).update(
            status=ImportBatch.Status.FAILED,
            error_message=f"{type(exc).__name__}: {exc}"[:2000],
            finished_at=timezone.now(),
        )
        raise
    return ImportOutcome(batch, reused=False)


def relocate(cache: NominatimCache) -> Counter[str]:
    """Re-run the match ladder on every locality, e.g. after new Nominatim answers."""
    directory = _place_directory()
    localities = list(Locality.objects.all())
    for locality in localities:
        candidates = directory.candidates(locality.state_id, locality.name_key)
        _apply(locality, resolve(candidates, cache.hit(locality.state_id, locality.name_key)))
    Locality.objects.bulk_update(localities, _LOCALITY_FIELDS, batch_size=_BATCH_SIZE)
    return Counter(locality.confidence for locality in localities)


_LOCALITY_FIELDS = [
    "display_name", "place", "method", "confidence", "lat", "lng",
    "uncertainty_mi", "candidate_count", "candidate_spread_mi", "source_ref",
]  # fmt: skip


def _activate(batch: ImportBatch) -> None:
    with transaction.atomic():
        ImportBatch.objects.filter(is_current=True).exclude(pk=batch.pk).update(is_current=False)
        ImportBatch.objects.filter(pk=batch.pk).update(is_current=True)
    batch.refresh_from_db()


def _place_directory() -> PlaceDirectory:
    rows = Place.objects.values_list(
        "geoid", "kind", "state_id", "name_key", "full_key", "incorporated",
        "aland_sqmi", "lat", "lng",
    )  # fmt: skip
    return PlaceDirectory(rows.iterator(chunk_size=10_000), load_aliases())


def _apply(locality: Locality, resolution: Resolution) -> None:
    locality.place_id = resolution.place_geoid
    locality.method = resolution.method
    locality.confidence = resolution.confidence
    locality.lat = resolution.lat
    locality.lng = resolution.lng
    locality.uncertainty_mi = resolution.uncertainty_mi
    locality.candidate_count = resolution.candidate_count
    locality.candidate_spread_mi = resolution.candidate_spread_mi
    locality.source_ref = resolution.source_ref


def _load(batch: ImportBatch, parsed: ParseResult, cache: NominatimCache) -> None:
    by_station: dict[int, list[PriceRow]] = defaultdict(list)
    for row in parsed.rows:
        by_station[row.opis_id].append(row)

    localities = _upsert_localities(parsed.rows, cache)
    station_ids = _upsert_stations(by_station, localities)

    occurrences: Counter[tuple[int, str, Decimal]] = Counter(
        (row.opis_id, row.name, row.price) for row in parsed.rows
    )
    PriceObservation.objects.bulk_create(
        (
            PriceObservation(
                batch=batch,
                station_id=station_ids[opis_id],
                raw_name=name,
                price=price,
                occurrences=count,
            )
            for (opis_id, name, price), count in occurrences.items()
        ),
        batch_size=_BATCH_SIZE,
    )
    RejectedRow.objects.bulk_create(
        (
            RejectedRow(batch=batch, row_number=r.row_number, reason=r.reason, raw_line=r.raw_line)
            for r in parsed.rejects
        ),
        batch_size=_BATCH_SIZE,
    )

    orphans = Station.objects.filter(pk__in=station_ids.values(), observations__isnull=True)
    if orphans.exists():
        raise ImportIntegrityError("a station was created without a price observation")

    ImportBatch.objects.filter(is_current=True).update(is_current=False)
    # The batch_rows_reconcile CHECK constraint verifies this arithmetic on save.
    batch.mark_succeeded(
        rows_total=parsed.total,
        rows_loaded=len(occurrences),
        rows_merged=len(parsed.rows) - len(occurrences),
        rows_rejected=len(parsed.rejects),
    )
    logger.info(
        "price file imported",
        extra={
            "batch_id": batch.pk,
            "rows_total": batch.rows_total,
            "rows_loaded": batch.rows_loaded,
            "rows_merged": batch.rows_merged,
            "rows_rejected": batch.rows_rejected,
            "stations": len(station_ids),
        },
    )


def _upsert_localities(rows: list[PriceRow], cache: NominatimCache) -> dict[tuple[str, str], int]:
    spellings: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    for row in rows:
        spellings[(row.state, normalize_key(row.city))][row.city] += 1

    directory = _place_directory()
    records = []
    for (state, key), names in spellings.items():
        locality = Locality(state_id=state, name_key=key, display_name=_most_common(names))
        _apply(locality, resolve(directory.candidates(state, key), cache.hit(state, key)))
        records.append(locality)
    Locality.objects.bulk_create(
        records,
        batch_size=_BATCH_SIZE,
        update_conflicts=True,
        unique_fields=["state", "name_key"],
        update_fields=_LOCALITY_FIELDS,
    )
    return {
        (state, key): pk
        for pk, state, key in Locality.objects.values_list("pk", "state_id", "name_key")
    }


def _upsert_stations(
    by_station: dict[int, list[PriceRow]], localities: dict[tuple[str, str], int]
) -> dict[int, int]:
    now = timezone.now()
    stations = []
    for opis_id, rows in by_station.items():
        first = rows[0]
        stations.append(
            Station(
                opis_id=opis_id,
                name=_most_common(Counter(row.name for row in rows)),
                address=first.address,
                locality_id=localities[(first.state, normalize_key(first.city))],
                rack_id=first.rack_id,
                created_at=now,
                updated_at=now,
            )
        )
    Station.objects.bulk_create(
        stations,
        batch_size=_BATCH_SIZE,
        update_conflicts=True,
        unique_fields=["opis_id"],
        update_fields=["name", "address", "locality", "rack_id", "updated_at"],
    )
    return dict(
        Station.objects.filter(opis_id__in=by_station).values_list("opis_id", "pk").iterator()
    )


def _most_common(counts: Counter[str]) -> str:
    """Most frequent spelling; ties go to the longest, then alphabetical, so it is stable."""
    return min(counts, key=lambda value: (-counts[value], -len(value), value))
