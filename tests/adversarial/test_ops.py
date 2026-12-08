"""Deployment and concurrency failure modes found by break-testing (OPS-1, OPS-2)."""

import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection

from apps.planner.route_cache import FetchedRoute, cached_route, route_key
from providers.ports import LatLng, Route

pytestmark = pytest.mark.adversarial

APP_ROOT = Path(__file__).resolve().parents[2]
A, B = LatLng(38.5, -100.0), LatLng(38.5, -94.7)
CONFIG = {
    "BUDGET_PER_MINUTE": 10,
    "BUDGET_PER_DAY": 100,
    "ROUTE_CACHE_TTL": 60,
    "READ_TIMEOUT_SECONDS": 0,
    "CONNECT_TIMEOUT_SECONDS": 0,
}


def _route() -> FetchedRoute:
    return FetchedRoute(Route(np.array([38.5, 38.5]), np.array([-100.0, -94.7]), 287.0, 4.5))


def test_ops1_prod_refuses_a_per_process_cache_with_several_workers():
    # With LocMem, two workers doubled the upstream budget and both took the same lock.
    env = {
        **os.environ,
        "DJANGO_SECRET_KEY": "x" * 50,
        "CACHE_URL": "locmemcache://",
        "WEB_CONCURRENCY": "2",
    }
    result = subprocess.run(
        [sys.executable, "-c", "import config.settings.prod"],
        cwd=APP_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "WEB_CONCURRENCY > 1 requires a shared cache" in result.stderr


def test_ops1_a_waiter_that_gives_up_never_releases_someone_elses_lock():
    cache.clear()
    lock_key = f"{route_key('fake', A, B)}:lock"
    cache.set(lock_key, "other-owner", timeout=20)
    lookup = cached_route("fake", A, B, _route, CONFIG)
    assert lookup.upstream_calls == 1
    assert cache.get(lock_key) == "other-owner"


@pytest.mark.django_db(transaction=True)
def test_ops2_migrations_run_backwards_and_forwards():
    # A database view made every SQLite table rebuild fail; the read model is a query now.
    call_command("migrate", "stations", "zero", verbosity=0)
    assert "stations_station" not in connection.introspection.table_names()
    call_command("migrate", "stations", verbosity=0)
    assert "stations_station" in connection.introspection.table_names()
