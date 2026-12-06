import time
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.db import transaction

from apps.stations.importers.gazetteer import GAZETTEER_FILES, read_gazetteer
from apps.stations.models import Place, State

_BATCH_SIZE = 5000


class Command(BaseCommand):
    help = "Load or refresh Census Gazetteer places and county subdivisions (idempotent)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--place-file", type=Path, default=GAZETTEER_FILES[Place.Kind.PLACE])
        parser.add_argument("--cousub-file", type=Path, default=GAZETTEER_FILES[Place.Kind.COUSUB])

    def handle(self, *args: Any, **options: Any) -> None:
        started = time.perf_counter()
        known_states = set(State.objects.values_list("code", flat=True))
        sources = {
            Place.Kind.PLACE: options["place_file"],
            Place.Kind.COUSUB: options["cousub_file"],
        }
        places = [
            Place(
                geoid=record.geoid,
                kind=record.kind,
                state_id=record.state,
                name=record.name,
                name_key=record.name_key,
                full_key=record.full_key,
                incorporated=record.incorporated,
                aland_sqmi=record.aland_sqmi,
                lat=record.lat,
                lng=record.lng,
            )
            for kind, path in sources.items()
            for record in read_gazetteer(path, kind)
            if record.state in known_states
        ]
        # Upsert, never delete: localities point at places and must keep their resolution.
        with transaction.atomic():
            Place.objects.bulk_create(
                places,
                batch_size=_BATCH_SIZE,
                update_conflicts=True,
                unique_fields=["geoid"],
                update_fields=[
                    "kind", "state", "name", "name_key", "full_key",
                    "incorporated", "aland_sqmi", "lat", "lng",
                ],
            )  # fmt: skip
        elapsed = time.perf_counter() - started
        self.stdout.write(self.style.SUCCESS(f"Loaded {len(places):,} places in {elapsed:.1f} s."))
