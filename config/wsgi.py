"""WSGI entry point used by gunicorn."""

import os
from contextlib import suppress

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.prod")

application = get_wsgi_application()


def _warm_station_index() -> None:
    """Build the station index at import, so gunicorn --preload shares it across workers."""
    from django.db import DatabaseError

    from apps.stations.index import DataNotLoaded, get_index

    # Without data /readyz stays 503 and the index is built on first use after an import.
    with suppress(DataNotLoaded, DatabaseError):
        get_index()


_warm_station_index()
