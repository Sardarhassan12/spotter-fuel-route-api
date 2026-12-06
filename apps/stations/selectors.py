"""Read side of the stations schema.

The current price per station is a query in code rather than a database view: on
SQLite every AlterField rebuilds the table, and the rebuild fails while a view reads it
("error in view ...: no such table"). A query cannot go stale or break a migration.
"""

from dataclasses import dataclass
from decimal import Decimal

from django.db import connection

from apps.stations.models import ImportBatch

CURRENT_STATIONS_SQL = """
SELECT s.id, s.opis_id, s.name, s.address, l.display_name, l.state_id,
       l.lat, l.lng, COALESCE(l.uncertainty_mi, 0), l.confidence,
       MIN(o.price), MAX(o.price)
FROM stations_station s
JOIN stations_locality l ON l.id = s.locality_id
JOIN stations_priceobservation o ON o.station_id = s.id
JOIN stations_importbatch b ON b.id = o.batch_id AND b.is_current
WHERE l.lat IS NOT NULL
GROUP BY s.id, s.opis_id, s.name, s.address, l.display_name, l.state_id,
         l.lat, l.lng, l.uncertainty_mi, l.confidence
ORDER BY s.opis_id
"""


@dataclass(frozen=True, slots=True)
class StationRecord:
    """A positioned station with the cheapest and dearest price in the current batch."""

    station_id: int
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    lat: float
    lng: float
    uncertainty_mi: float
    confidence: str
    price: Decimal
    price_max: Decimal


def current_batch() -> ImportBatch | None:
    return ImportBatch.objects.filter(is_current=True).first()


def current_stations() -> list[StationRecord]:
    with connection.cursor() as cursor:
        cursor.execute(CURRENT_STATIONS_SQL)
        rows = cursor.fetchall()
    return [
        StationRecord(
            station_id=row[0],
            opis_id=row[1],
            name=row[2],
            address=row[3],
            city=row[4],
            state=row[5],
            lat=row[6],
            lng=row[7],
            uncertainty_mi=row[8],
            confidence=row[9],
            # SQLite hands numeric values back as float or str; normalise once here.
            price=Decimal(str(row[10])),
            price_max=Decimal(str(row[11])),
        )
        for row in rows
    ]
