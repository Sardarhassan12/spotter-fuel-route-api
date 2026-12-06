"""Normalised schema for the fuel price file (BCNF; see docs/db/erd.md).

Rules that can live in the database do: keys, foreign keys, value ranges, "one current
batch" and the batch row arithmetic. The only rule SQL cannot express here ("every
station has at least one observation") is asserted by the importer.
"""

from typing import Any

from django.db import models
from django.db.models import F, Q
from django.utils import timezone

# Contiguous-US bounding box. A coarse sanity bound for stored positions; the precise
# outline check happens on request input.
CONUS_LAT = (24.0, 50.0)
CONUS_LNG = (-125.0, -66.0)


class State(models.Model):
    class Country(models.TextChoices):
        US = "US"
        CA = "CA"

    code = models.CharField(max_length=2, primary_key=True)
    name = models.CharField(max_length=40, unique=True)
    country = models.CharField(max_length=2, choices=Country.choices)
    # Census FIPS code: joins the Gazetteer GEOID prefix. NULL rather than "" for Canadian
    # provinces, because the column is unique and NULLs do not collide.
    fips = models.CharField(max_length=2, null=True, unique=True)  # noqa: DJ001
    # The 48 contiguous states plus DC: where routes and stations are allowed.
    in_scope = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(country__in=["US", "CA"]), name="state_country"),
            models.CheckConstraint(
                condition=Q(in_scope=False) | Q(country="US"), name="state_in_scope_is_us"
            ),
        ]

    def __str__(self) -> str:
        return self.code


class Place(models.Model):
    """A Census Gazetteer place or county subdivision (public reference data)."""

    class Kind(models.TextChoices):
        PLACE = "place"
        COUSUB = "cousub"

    geoid = models.CharField(max_length=10, primary_key=True)
    kind = models.CharField(max_length=6, choices=Kind.choices)
    state = models.ForeignKey(State, on_delete=models.PROTECT, related_name="places")
    name = models.CharField(max_length=120)
    # Both keys are derived by apps.stations.keys.place_keys(); stored so they can be indexed.
    name_key = models.CharField(max_length=120)
    full_key = models.CharField(max_length=120)
    # Incorporated places (cities, towns, villages) beat CDPs and county subdivisions
    # when a name is ambiguous.
    incorporated = models.BooleanField()
    aland_sqmi = models.FloatField()
    lat = models.FloatField()
    lng = models.FloatField()

    class Meta:
        indexes = [
            models.Index(fields=["state", "name_key"], name="place_state_namekey"),
            models.Index(fields=["state", "full_key"], name="place_state_fullkey"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(kind__in=["place", "cousub"]), name="place_kind"),
            models.CheckConstraint(condition=Q(aland_sqmi__gte=0), name="place_aland_nonneg"),
            models.CheckConstraint(
                condition=Q(lat__range=(-90, 90)) & Q(lng__range=(-180, 180)),
                name="place_latlng_range",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name}, {self.state_id}"


class Locality(models.Model):
    """A city as the price file spells it, resolved once to a position with provenance."""

    class Method(models.TextChoices):
        CENSUS_PLACE = "census_place"
        CENSUS_COUSUB = "census_cousub"
        NOMINATIM = "nominatim"
        MANUAL = "manual"
        UNRESOLVED = "unresolved"

    class Confidence(models.TextChoices):
        HIGH = "high"
        MEDIUM = "medium"
        LOW = "low"
        NONE = "none"

    state = models.ForeignKey(State, on_delete=models.PROTECT, related_name="localities")
    name_key = models.CharField(max_length=120)
    display_name = models.CharField(max_length=120)
    # SET NULL: reloading Census reference data must never delete our resolutions.
    place = models.ForeignKey(
        Place, null=True, blank=True, on_delete=models.SET_NULL, related_name="localities"
    )
    method = models.CharField(max_length=13, choices=Method.choices)
    confidence = models.CharField(max_length=6, choices=Confidence.choices)
    lat = models.FloatField(null=True)
    lng = models.FloatField(null=True)
    # How far the real station may be from (lat, lng): the place radius, or the spread
    # between candidate places when the name is ambiguous.
    uncertainty_mi = models.FloatField(null=True)
    candidate_count = models.PositiveSmallIntegerField(default=0)
    candidate_spread_mi = models.FloatField(null=True)
    source_ref = models.CharField(max_length=120, blank=True)

    class Meta:
        verbose_name_plural = "localities"
        constraints = [
            models.UniqueConstraint(fields=["state", "name_key"], name="locality_state_namekey"),
            models.CheckConstraint(
                name="locality_position_consistent",
                condition=(
                    Q(lat__isnull=True, lng__isnull=True, method="unresolved", confidence="none")
                    | (
                        # Explicit NOT NULL: a CHECK that evaluates to NULL passes in SQL.
                        Q(lat__isnull=False, lng__isnull=False)
                        & Q(lat__range=CONUS_LAT, lng__range=CONUS_LNG)
                        & ~Q(method="unresolved")
                        & ~Q(confidence="none")
                    )
                ),
            ),
            models.CheckConstraint(
                name="locality_uncertainty_nonneg",
                condition=Q(uncertainty_mi__isnull=True) | Q(uncertainty_mi__gte=0),
            ),
            models.CheckConstraint(
                name="locality_spread_nonneg",
                condition=Q(candidate_spread_mi__isnull=True) | Q(candidate_spread_mi__gte=0),
            ),
            models.CheckConstraint(
                name="locality_method",
                condition=Q(
                    method__in=[
                        "census_place",
                        "census_cousub",
                        "nominatim",
                        "manual",
                        "unresolved",
                    ]
                ),
            ),
            models.CheckConstraint(
                name="locality_confidence",
                condition=Q(confidence__in=["high", "medium", "low", "none"]),
            ),
        ]

    def __str__(self) -> str:
        return f"{self.display_name}, {self.state_id}"


class ImportBatch(models.Model):
    """One load of one price file. Observations belong to a batch, so a reload never
    overwrites history, and the file hash makes re-running an import a no-op."""

    class Status(models.TextChoices):
        RUNNING = "running"
        SUCCEEDED = "succeeded"
        FAILED = "failed"

    source_filename = models.CharField(max_length=255)
    sha256 = models.CharField(max_length=64, unique=True)
    gazetteer_vintage = models.CharField(max_length=4)
    rows_total = models.PositiveIntegerField(default=0)
    rows_loaded = models.PositiveIntegerField(default=0)
    rows_merged = models.PositiveIntegerField(default=0)
    rows_rejected = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=9, choices=Status.choices)
    is_current = models.BooleanField(default=False)
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["is_current"], condition=Q(is_current=True), name="one_current_batch"
            ),
            models.CheckConstraint(
                name="batch_status",
                condition=Q(status__in=["running", "succeeded", "failed"]),
            ),
            models.CheckConstraint(
                name="batch_current_is_succeeded",
                condition=Q(is_current=False) | Q(status="succeeded"),
            ),
            models.CheckConstraint(
                name="batch_rows_reconcile",
                condition=~Q(status="succeeded")
                | Q(rows_total=F("rows_loaded") + F("rows_merged") + F("rows_rejected")),
            ),
        ]

    def __str__(self) -> str:
        return f"{self.source_filename} ({self.status})"

    def mark_succeeded(self, **counts: Any) -> None:
        for field, value in counts.items():
            setattr(self, field, value)
        self.status = self.Status.SUCCEEDED
        self.is_current = True
        self.finished_at = timezone.now()
        self.save()


class Station(models.Model):
    # The OPIS ID stays a unique natural key rather than the primary key: vendors merge
    # and reissue identifiers, and our foreign keys should survive that.
    opis_id = models.PositiveIntegerField(unique=True)
    name = models.CharField(max_length=120)
    address = models.CharField(max_length=120)
    locality = models.ForeignKey(Locality, on_delete=models.PROTECT, related_name="stations")
    # OPIS rack (supply terminal). It determines nothing else, so it is not a table.
    rack_id = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(opis_id__gt=0), name="station_opis_positive"),
            models.CheckConstraint(condition=Q(rack_id__gt=0), name="station_rack_positive"),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.opis_id})"


class PriceObservation(models.Model):
    """A price seen for a station in one batch. The file lists several prices for some
    stations with no date or fuel type to tell them apart, so every one is kept."""

    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="observations")
    station = models.ForeignKey(Station, on_delete=models.PROTECT, related_name="observations")
    raw_name = models.CharField(max_length=120)
    price = models.DecimalField(max_digits=10, decimal_places=8)
    occurrences = models.PositiveIntegerField(default=1)

    class Meta:
        indexes = [models.Index(fields=["station", "batch"], name="obs_station_batch")]
        constraints = [
            models.UniqueConstraint(
                fields=["batch", "station", "raw_name", "price"], name="obs_natural_key"
            ),
            models.CheckConstraint(condition=Q(price__gt=0, price__lt=20), name="obs_price_sane"),
            models.CheckConstraint(condition=Q(occurrences__gte=1), name="obs_occurrences_pos"),
        ]

    def __str__(self) -> str:
        return f"{self.station_id} @ {self.price}"


class RejectedRow(models.Model):
    """A file row that was not loaded, kept with its reason so nothing is dropped silently."""

    class Reason(models.TextChoices):
        OUTSIDE_SCOPE_COUNTRY = "outside_scope_country"
        INVALID_PRICE = "invalid_price"
        UNKNOWN_STATE = "unknown_state"
        MISSING_FIELD = "missing_field"
        MALFORMED_ROW = "malformed_row"

    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="rejects")
    row_number = models.PositiveIntegerField()
    reason = models.CharField(max_length=32, choices=Reason.choices)
    raw_line = models.TextField()

    class Meta:
        indexes = [models.Index(fields=["batch", "reason"], name="rej_batch_reason")]
        constraints = [
            # Line 1 is the header.
            models.CheckConstraint(condition=Q(row_number__gte=2), name="rej_row_after_header"),
        ]

    def __str__(self) -> str:
        return f"row {self.row_number}: {self.reason}"
