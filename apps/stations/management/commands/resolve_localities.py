from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandParser
from django.db import transaction

from apps.stations.importers.load import relocate
from apps.stations.importers.nominatim import (
    CACHE_FILE,
    LookupTarget,
    NominatimCache,
    fetch_missing,
)
from apps.stations.models import Locality


class Command(BaseCommand):
    help = (
        "Geocode unresolved and ambiguous localities once with Nominatim (1 request a second),"
        " save the answers to data/reference/nominatim_cache.json and re-apply them."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--offline",
            action="store_true",
            help="Only re-apply answers already in the cache file; make no network calls.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        cache = NominatimCache.load()
        user_agent = settings.HTTP_USER_AGENT
        if not options["offline"]:
            pending = Locality.objects.filter(
                confidence__in=[Locality.Confidence.NONE, Locality.Confidence.LOW]
            ).select_related("state")
            targets = [
                LookupTarget(loc.state_id, loc.state.name, loc.name_key, loc.display_name)
                for loc in pending.order_by("state_id", "name_key")
            ]
            self.stdout.write(f"{len(targets)} localities need a lookup; cached ones are skipped.")

            def progress(target: LookupTarget, found: bool) -> None:
                outcome = "found" if found else "not found"
                self.stdout.write(f"  {target.display_name}, {target.state}: {outcome}")

            try:
                fetched = fetch_missing(targets, cache, user_agent, on_progress=progress)
            finally:
                # Save what we have even if the run is interrupted halfway.
                cache.save(CACHE_FILE, user_agent)
            self.stdout.write(f"Fetched {fetched} new answers.")

        with transaction.atomic():
            counts = relocate(cache)
        self.stdout.write(
            self.style.SUCCESS(
                "Localities by confidence: "
                + ", ".join(f"{c} {counts.get(c, 0):,}" for c in Locality.Confidence.values)
            )
        )
