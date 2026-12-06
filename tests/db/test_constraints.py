"""Every rule the schema claims to enforce must reject a bad row in the database itself."""

from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.stations.models import (
    ImportBatch,
    Locality,
    Place,
    PriceObservation,
    RejectedRow,
    Station,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def batch():
    return ImportBatch.objects.create(
        source_filename="f.csv", sha256="a" * 64, gazetteer_vintage="2024",
        status="running", started_at=timezone.now(),
    )  # fmt: skip


@pytest.fixture
def locality():
    return Locality.objects.create(
        state_id="OK", name_key="BIG CABIN", display_name="Big Cabin", method="census_place",
        confidence="high", lat=36.5, lng=-95.2, uncertainty_mi=0.6,
    )  # fmt: skip


@pytest.fixture
def station(locality):
    return Station.objects.create(
        opis_id=7, name="WOODSHED", address="I-44", locality=locality, rack_id=307
    )


def rejects(create, *args, **kwargs):
    # Foreign keys are deferred on SQLite, so check them before the savepoint closes.
    with pytest.raises(IntegrityError), transaction.atomic():
        create(*args, **kwargs)
        connection.check_constraints()


def test_states_are_seeded_by_migration():
    from apps.stations.models import State

    assert State.objects.filter(in_scope=True).count() == 49
    assert State.objects.get(code="ON").country == "CA"


@pytest.mark.parametrize("price", [Decimal(0), Decimal(25), Decimal("-1")])
def test_price_must_be_sane(batch, station, price):
    rejects(
        PriceObservation.objects.create, batch=batch, station=station, raw_name="x", price=price
    )


def test_observation_natural_key_is_unique(batch, station):
    PriceObservation.objects.create(
        batch=batch, station=station, raw_name="x", price=Decimal("3.1")
    )
    rejects(
        PriceObservation.objects.create, batch=batch, station=station, raw_name="x",
        price=Decimal("3.1"),
    )  # fmt: skip


def test_occurrences_must_be_positive(batch, station):
    rejects(
        PriceObservation.objects.create, batch=batch, station=station, raw_name="x",
        price=Decimal("3.1"), occurrences=0,
    )  # fmt: skip


def test_latitude_out_of_range_is_rejected():
    rejects(
        Locality.objects.create, state_id="OK", name_key="X", display_name="x",
        method="census_place", confidence="high", lat=95, lng=-95,
    )  # fmt: skip


def test_position_only_null_when_unresolved():
    rejects(
        Locality.objects.create, state_id="OK", name_key="X", display_name="x",
        method="census_place", confidence="high", lat=None, lng=None,
    )  # fmt: skip
    rejects(
        Locality.objects.create, state_id="OK", name_key="Y", display_name="y",
        method="unresolved", confidence="none", lat=36.0, lng=-95.0,
    )  # fmt: skip


def test_unknown_state_is_rejected():
    rejects(
        Locality.objects.create, state_id="ZZ", name_key="X", display_name="x",
        method="unresolved", confidence="none",
    )  # fmt: skip


def test_duplicate_locality_key_is_rejected(locality):
    rejects(
        Locality.objects.create, state_id="OK", name_key="BIG CABIN", display_name="dup",
        method="unresolved", confidence="none",
    )  # fmt: skip


def test_duplicate_opis_id_is_rejected(station, locality):
    rejects(
        Station.objects.create, opis_id=7, name="dup", address="a", locality=locality, rack_id=1
    )


def test_station_needs_a_locality():
    rejects(Station.objects.create, opis_id=8, name="x", address="a", locality_id=None, rack_id=1)


def test_only_one_current_batch(batch):
    batch.mark_succeeded()
    rejects(
        ImportBatch.objects.create, source_filename="g.csv", sha256="b" * 64,
        gazetteer_vintage="2024", status="succeeded", is_current=True,
        started_at=timezone.now(),
    )  # fmt: skip


def test_current_batch_must_have_succeeded():
    rejects(
        ImportBatch.objects.create, source_filename="g.csv", sha256="c" * 64,
        gazetteer_vintage="2024", status="running", is_current=True, started_at=timezone.now(),
    )  # fmt: skip


def test_succeeded_batch_row_counts_must_reconcile(batch):
    with pytest.raises(IntegrityError), transaction.atomic():
        batch.mark_succeeded(rows_total=10, rows_loaded=7, rows_merged=1, rows_rejected=1)


def test_rejected_row_cannot_be_the_header(batch):
    rejects(
        RejectedRow.objects.create, batch=batch, row_number=1, reason="malformed_row", raw_line=""
    )


def test_place_land_area_cannot_be_negative():
    rejects(
        Place.objects.create, geoid="1", kind="place", state_id="OK", name="x", name_key="X",
        full_key="X", incorporated=True, aland_sqmi=-1, lat=36, lng=-95,
    )  # fmt: skip


def test_station_in_use_protects_its_locality(station, locality):
    from django.db.models import ProtectedError

    with pytest.raises(ProtectedError):
        locality.delete()


def test_deleting_a_batch_cascades_to_its_rows(batch, station):
    PriceObservation.objects.create(
        batch=batch, station=station, raw_name="x", price=Decimal("3.1")
    )
    RejectedRow.objects.create(batch=batch, row_number=2, reason="malformed_row", raw_line="x")
    batch.delete()
    assert not PriceObservation.objects.exists()
    assert not RejectedRow.objects.exists()
