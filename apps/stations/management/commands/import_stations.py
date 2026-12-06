from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db.models import Count

from apps.stations.importers.load import import_stations
from apps.stations.importers.parse import PriceFileError
from apps.stations.models import Locality, Place, RejectedRow, Station

DEFAULT_FILE = Path("data/raw/fuel-prices-for-be-assessment.csv")


class Command(BaseCommand):
    help = "Import the OPIS fuel price CSV. Re-running with the same file is a no-op."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("path", nargs="?", type=Path, default=DEFAULT_FILE)

    def handle(self, *args: Any, **options: Any) -> None:
        path: Path = options["path"]
        if not path.exists():
            raise CommandError(f"{path} not found. Place the assessment CSV there or pass a path.")
        if not Place.objects.exists():
            raise CommandError("No Gazetteer places loaded. Run `manage.py load_gazetteer` first.")
        try:
            outcome = import_stations(path)
        except PriceFileError as exc:
            raise CommandError(str(exc)) from exc

        batch = outcome.batch
        if outcome.reused:
            self.stdout.write(
                f"{path.name} was already imported as batch {batch.pk}; it is current."
            )
            return
        self.stdout.write(
            self.style.SUCCESS(
                f"Batch {batch.pk}: {batch.rows_total:,} rows = {batch.rows_loaded:,} loaded"
                f" + {batch.rows_merged:,} merged + {batch.rows_rejected:,} rejected."
            )
        )
        rejects = RejectedRow.objects.filter(batch=batch).values("reason").annotate(n=Count("id"))
        for entry in rejects.order_by("reason"):
            self.stdout.write(f"  rejected {entry['reason']}: {entry['n']:,}")
        by_confidence = (
            Station.objects.values("locality__confidence").annotate(n=Count("id")).order_by()
        )
        counts = {e["locality__confidence"]: e["n"] for e in by_confidence}
        self.stdout.write(
            "  station positions: "
            + ", ".join(f"{c} {counts.get(c, 0):,}" for c in Locality.Confidence.values)
        )
