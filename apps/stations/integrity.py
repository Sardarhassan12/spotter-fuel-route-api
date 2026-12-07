"""Rules SQL constraints cannot express, checked after every import and in CI."""

from django.db import connection
from django.db.backends.utils import CursorWrapper

# Each query must return 0.
ASSERTED = {
    "stations without a price observation": """
        SELECT count(*) FROM stations_station s
        WHERE NOT EXISTS (SELECT 1 FROM stations_priceobservation o WHERE o.station_id = s.id)
    """,
    "current batches that did not succeed": """
        SELECT count(*) FROM stations_importbatch WHERE is_current AND status <> 'succeeded'
    """,
    "observations in failed batches": """
        SELECT count(*) FROM stations_priceobservation o
        JOIN stations_importbatch b ON b.id = o.batch_id WHERE b.status = 'failed'
    """,
}
# Reported only: a valid re-import can move a city's last station elsewhere.
REPORTED = {
    "localities without a station": """
        SELECT count(*) FROM stations_locality l
        WHERE NOT EXISTS (SELECT 1 FROM stations_station s WHERE s.locality_id = l.id)
    """,
}


def run_checks() -> tuple[dict[str, int], dict[str, int]]:
    with connection.cursor() as cursor:
        asserted = {name: _scalar(cursor, sql) for name, sql in ASSERTED.items()}
        reported = {name: _scalar(cursor, sql) for name, sql in REPORTED.items()}
    return asserted, reported


def _scalar(cursor: CursorWrapper, sql: str) -> int:
    cursor.execute(sql)
    row = cursor.fetchone()
    return int(row[0]) if row else 0
