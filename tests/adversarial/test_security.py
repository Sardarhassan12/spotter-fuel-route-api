"""Security failure modes found by break-testing (SEC-3, SEC-4)."""

import json
import logging

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from common.logging import JsonFormatter

pytestmark = [pytest.mark.adversarial, pytest.mark.django_db]

TRIP = {"start": "Westend, KS", "finish": "Eastend, KS", "options": {"start_fuel_miles": 100}}


def post(client, body):
    return client.post("/api/v1/fuel-plans", json.dumps(body), content_type="application/json")


def test_sec3_hostile_input_never_reaches_the_logs(corridor, provider, caplog):
    forged = 'Westend, KS\n{"level": "ERROR", "message": "forged"}\x1b[2J'
    caplog.set_level(logging.DEBUG)
    response = post(APIClient(), {"start": forged, "finish": "Eastend, KS"})
    assert response.status_code == 422
    lines = [JsonFormatter().format(record) for record in caplog.records]
    assert all("\n" not in line and "\x1b" not in line for line in lines)
    assert not any("forged" in line for line in lines)
    assert "forged" not in response.content.decode()


def test_sec4_map_page_recomputing_a_plan_spends_the_same_upstream_budget(
    corridor, provider, settings
):
    # A map link outlives the cached route, so opening it can cost a routing call.
    client = APIClient()
    map_url = post(client, TRIP).json()["map_url"]
    cache.clear()
    settings.ROUTING = {**settings.ROUTING, "BUDGET_PER_MINUTE": 0}
    response = client.get(map_url)
    assert response.status_code == 503
    assert provider.calls == 1
