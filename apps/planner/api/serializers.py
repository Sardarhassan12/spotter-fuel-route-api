"""Request validation. Unknown keys are errors, and numbers must be JSON numbers."""

import unicodedata
from typing import Any

from django.conf import settings
from rest_framework import serializers

MAX_LOCATION_LENGTH = 200


class StrictFloatField(serializers.FloatField):
    """DRF's FloatField accepts "41.8" and true; coordinates must be real numbers."""

    def to_internal_value(self, data: Any) -> float:
        if isinstance(data, bool) or not isinstance(data, int | float):
            raise serializers.ValidationError("Must be a JSON number.")
        value: float = super().to_internal_value(data)
        return value


class StrictBooleanField(serializers.BooleanField):
    """DRF's BooleanField accepts "yes", 1 and "false"; options must be JSON booleans."""

    def to_internal_value(self, data: Any) -> bool:
        if not isinstance(data, bool):
            raise serializers.ValidationError("Must be a JSON boolean.")
        return data


class StrictSerializer(serializers.Serializer[dict[str, Any]]):
    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if isinstance(data, dict):
            unknown = sorted(set(data) - set(self.fields))
            if unknown:
                # Field names are ours to echo only when they are short and printable.
                shown = [k for k in unknown if k.isidentifier() and len(k) <= 40][:5]
                raise serializers.ValidationError(
                    {"non_field_errors": [f"Unknown field(s): {', '.join(shown) or 'unnamed'}."]}
                )
        value: dict[str, Any] = super().to_internal_value(data)
        return value


class CoordinatesSerializer(StrictSerializer):
    lat = StrictFloatField(min_value=-90, max_value=90)
    lng = StrictFloatField(min_value=-180, max_value=180)


class LocationField(serializers.Field[Any, Any, Any, Any]):
    """A "City, ST" string or a {"lat", "lng"} object."""

    def to_internal_value(self, data: Any) -> str | dict[str, float]:
        if isinstance(data, dict):
            coordinates = CoordinatesSerializer(data=data)
            if not coordinates.is_valid():
                raise serializers.ValidationError(coordinates.errors)
            value: dict[str, float] = dict(coordinates.validated_data)
            return value
        if not isinstance(data, str):
            raise serializers.ValidationError('Must be "City, ST" or {"lat": .., "lng": ..}.')
        text = unicodedata.normalize("NFKC", data).strip()
        if not text:
            raise serializers.ValidationError("Must not be blank.")
        if len(text) > MAX_LOCATION_LENGTH:
            raise serializers.ValidationError(f"Must be at most {MAX_LOCATION_LENGTH} characters.")
        if any(unicodedata.category(ch) == "Cc" for ch in text):
            raise serializers.ValidationError("Must not contain control characters.")
        return text

    def to_representation(self, value: Any) -> Any:
        return value


class OptionsSerializer(StrictSerializer):
    start_fuel_miles = StrictFloatField(required=False, min_value=0)
    corridor_miles = StrictFloatField(required=False, min_value=1, max_value=10)
    # true: a coverage gap is a 422 no_feasible_plan instead of an estimated stop.
    strict = StrictBooleanField(required=False)

    def validate_start_fuel_miles(self, value: float) -> float:
        tank = settings.FUEL["MAX_RANGE_MILES"]
        if value > tank:
            raise serializers.ValidationError(f"Must be between 0 and {tank}.")
        return value


class FuelPlanRequestSerializer(StrictSerializer):
    start = LocationField()
    finish = LocationField()
    options = OptionsSerializer(required=False)
