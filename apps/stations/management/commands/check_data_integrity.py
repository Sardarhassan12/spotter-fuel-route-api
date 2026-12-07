from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count

from apps.stations.integrity import run_checks
from apps.stations.models import Station


class Command(BaseCommand):
    help = "Verify the rules SQL constraints cannot express. Exits non-zero on a violation."

    def handle(self, *args: Any, **options: Any) -> None:
        asserted, reported = run_checks()
        for name, count in {**asserted, **reported}.items():
            self.stdout.write(f"{name}: {count}")
        positions = Station.objects.values("locality__confidence").annotate(n=Count("id"))
        for entry in positions.order_by("locality__confidence"):
            self.stdout.write(
                f"stations with {entry['locality__confidence']} position: {entry['n']}"
            )
        failed = [name for name, count in asserted.items() if count]
        if failed:
            raise CommandError("integrity violations: " + ", ".join(failed))
        self.stdout.write(self.style.SUCCESS("All integrity checks passed."))
