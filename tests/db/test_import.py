import io
from decimal import Decimal

import pytest
from django.core.management import CommandError, call_command

from apps.stations.importers.load import import_stations
from apps.stations.importers.nominatim import NominatimCache
from apps.stations.integrity import run_checks
from apps.stations.keys import place_keys
from apps.stations.models import ImportBatch, Locality, Place, PriceObservation, Station
from apps.stations.selectors import current_stations
from tests.conftest import SAMPLE_CSV

pytestmark = pytest.mark.django_db

ROWS = (
    '7,WOODSHED OF BIG CABIN,"I-44, EXIT 283 & US-69",Big Cabin,OK,307,3.00733333',
    '7,WOODSHED BIG CABIN,"I-44, EXIT 283 & US-69",Big Cabin,OK,307,3.10',
    '7,WOODSHED OF BIG CABIN,"I-44, EXIT 283 & US-69",Big Cabin,OK,307,3.00733333',
    "9,KWIK TRIP #796,I-94 EXIT 143,  tomah ,WI,420,3.28733333",
    "10,MESQUITE STOP,I-20,Mesquite,TX,111,2.99",
    "11,NOWHERE STOP,I-1,Nowhereville,TX,111,3.50",
    "12,ONTARIO STOP,HWY 401,London,ON,500,4.199",
)
EMPTY_CACHE = NominatimCache({})


def test_import_reconciles_merges_and_rejects(small_gazetteer, price_file):
    outcome = import_stations(price_file(*ROWS), EMPTY_CACHE)
    batch = outcome.batch
    assert not outcome.reused
    assert (batch.rows_total, batch.rows_loaded, batch.rows_merged, batch.rows_rejected) == (
        7, 5, 1, 1,
    )  # fmt: skip
    assert batch.is_current and batch.status == "succeeded"
    assert Station.objects.count() == 4

    woodshed = Station.objects.get(opis_id=7)
    assert woodshed.name == "WOODSHED OF BIG CABIN"
    assert woodshed.observations.get(raw_name="WOODSHED OF BIG CABIN").occurrences == 2

    tomah = Locality.objects.get(state_id="WI", name_key="TOMAH")
    assert tomah.display_name == "tomah"
    assert (tomah.method, tomah.confidence) == ("census_place", "high")

    mesquite = Locality.objects.get(state_id="TX", name_key="MESQUITE")
    assert mesquite.confidence == "low"
    assert mesquite.candidate_count == 2

    nowhere = Locality.objects.get(name_key="NOWHEREVILLE")
    assert (nowhere.method, nowhere.lat) == ("unresolved", None)
    asserted, _ = run_checks()
    assert set(asserted.values()) == {0}


def test_current_stations_serves_cheapest_price_and_skips_unpositioned(small_gazetteer, price_file):
    import_stations(price_file(*ROWS), EMPTY_CACHE)
    records = {r.opis_id: r for r in current_stations()}
    assert set(records) == {7, 9, 10}
    assert records[7].price == Decimal("3.00733333")
    assert records[7].price_max == Decimal("3.10")
    assert records[10].confidence == "low"


def test_reimporting_the_same_file_is_a_noop(small_gazetteer, price_file):
    path = price_file(*ROWS)
    first = import_stations(path, EMPTY_CACHE)
    second = import_stations(path, EMPTY_CACHE)
    assert second.reused and second.batch.pk == first.batch.pk
    assert ImportBatch.objects.count() == 1
    assert PriceObservation.objects.count() == 5


def test_failed_import_rolls_back_and_is_recorded(small_gazetteer, price_file, monkeypatch):
    from apps.stations.importers import load

    def explode(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(load, "_upsert_stations", explode)
    with pytest.raises(RuntimeError):
        import_stations(price_file(*ROWS), EMPTY_CACHE)
    batch = ImportBatch.objects.get()
    assert batch.status == "failed" and "disk full" in batch.error_message
    assert not batch.is_current
    assert not Locality.objects.exists()

    monkeypatch.undo()
    retry = import_stations(price_file(*ROWS), EMPTY_CACHE)
    assert retry.batch.status == "succeeded"
    assert ImportBatch.objects.count() == 1


def test_stored_name_keys_equal_computed(small_gazetteer):
    for place in Place.objects.all():
        lsad_free = place.kind == "cousub"
        name_key, full_key = place_keys(place.name, None if lsad_free else _lsad(place.name))
        assert place.full_key == full_key
        assert place.name_key == name_key


def _lsad(name: str) -> str:
    return "00" if "(balance)" in name or name == "Carson City" else "25"


def test_sample_file_imports_through_the_command(small_gazetteer):
    out = io.StringIO()
    call_command("import_stations", str(SAMPLE_CSV), stdout=out)
    assert "rejected outside_scope_country: 1" in out.getvalue()
    assert "rejected invalid_price: 1" in out.getvalue()
    call_command("check_data_integrity", stdout=out)
    assert "All integrity checks passed." in out.getvalue()


def test_import_command_needs_the_gazetteer(tmp_path):
    with pytest.raises(CommandError, match="load_gazetteer"):
        call_command("import_stations", str(SAMPLE_CSV))
    with pytest.raises(CommandError, match="not found"):
        call_command("import_stations", str(tmp_path / "missing.csv"))


def test_offline_relocation_reapplies_cached_answers_without_network(small_gazetteer, price_file):
    import_stations(price_file(*ROWS), EMPTY_CACHE)
    out = io.StringIO()
    call_command("resolve_localities", offline=True, stdout=out)
    assert "Localities by confidence:" in out.getvalue()
    assert Locality.objects.get(name_key="BIG CABIN").confidence == "high"
