"""In-memory spatial index over the current batch's positioned stations.

Built once per process (before fork under gunicorn --preload) and rebuilt when the
current batch changes, which costs one indexed query per request to detect.
"""

import logging
import threading
from dataclasses import dataclass
from decimal import Decimal
from statistics import median

import numpy as np
from numpy.typing import NDArray
from scipy.spatial import cKDTree

from apps.stations.models import Locality
from apps.stations.selectors import StationRecord, current_batch, current_stations
from engine.geo import unit_vectors

logger = logging.getLogger(__name__)

_CONFIDENCE_RANK: dict[str, int] = {
    Locality.Confidence.HIGH: 3,
    Locality.Confidence.MEDIUM: 2,
    Locality.Confidence.LOW: 1,
    Locality.Confidence.NONE: 0,
}


class DataNotLoaded(Exception):
    """No succeeded import batch is current, so there is nothing to price a plan with."""


@dataclass(frozen=True, slots=True, eq=False)
class StationIndex:
    batch_id: int
    batch_sha256: str
    records: tuple[StationRecord, ...]
    vectors: NDArray[np.float64]
    uncertainty_mi: NDArray[np.float64]
    confidence_rank: NDArray[np.int64]
    tree: cKDTree
    median_price: Decimal

    def eligible(self, minimum_confidence: str) -> NDArray[np.bool_]:
        """Stations positioned well enough to be offered as a stop."""
        return np.asarray(self.confidence_rank >= _CONFIDENCE_RANK[minimum_confidence])


def build_index(batch_id: int, batch_sha256: str, records: list[StationRecord]) -> StationIndex:
    if not records:
        raise DataNotLoaded("the current batch has no positioned stations")
    lat = np.array([r.lat for r in records])
    lng = np.array([r.lng for r in records])
    vectors = unit_vectors(lat, lng)
    return StationIndex(
        batch_id=batch_id,
        batch_sha256=batch_sha256,
        records=tuple(records),
        vectors=vectors,
        uncertainty_mi=np.array([r.uncertainty_mi for r in records]),
        confidence_rank=np.array([_CONFIDENCE_RANK[r.confidence] for r in records]),
        tree=cKDTree(vectors),
        median_price=median(r.price for r in records),
    )


_lock = threading.Lock()
_current: StationIndex | None = None


def get_index() -> StationIndex:
    """The index for the current batch, rebuilt if an import switched batches."""
    global _current
    batch = current_batch()
    if batch is None:
        raise DataNotLoaded("no current import batch")
    index = _current
    if index is not None and index.batch_id == batch.pk:
        return index
    with _lock:
        if _current is None or _current.batch_id != batch.pk:
            _current = build_index(batch.pk, batch.sha256, current_stations())
            logger.info(
                "station index built",
                extra={"batch_id": batch.pk, "stations": len(_current.records)},
            )
        return _current


def reset_index() -> None:
    """Forget the cached index; tests call this between databases."""
    global _current
    with _lock:
        _current = None
