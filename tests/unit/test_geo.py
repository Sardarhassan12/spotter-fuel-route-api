import numpy as np
import pytest

from engine import boundary
from engine.geo import (
    chord_for_miles,
    decode_polyline,
    densify,
    encode_polyline,
    haversine_miles,
    miles_for_chord,
    unit_vectors,
)


def test_haversine_new_york_to_los_angeles():
    assert haversine_miles(40.7128, -74.006, 34.0522, -118.2437) == pytest.approx(2445, abs=3)


def test_chord_round_trip():
    assert float(miles_for_chord(chord_for_miles(12.0))) == pytest.approx(12.0)


def test_chord_on_unit_vectors_equals_great_circle():
    a, b = unit_vectors([41.88, 39.74], [-87.63, -104.99])
    assert float(miles_for_chord(np.linalg.norm(a - b))) == pytest.approx(
        haversine_miles(41.88, -87.63, 39.74, -104.99), rel=1e-9
    )


def test_densify_keeps_endpoints_and_length():
    lat, lng = np.array([40.0, 40.0]), np.array([-100.0, -99.0])
    out_lat, out_lng, miles = densify(lat, lng, 0.5)
    assert (out_lat[0], out_lng[-1]) == (40.0, -99.0)
    assert np.diff(miles).max() <= 0.5
    assert miles[-1] == pytest.approx(haversine_miles(40, -100, 40, -99), rel=1e-4)


def test_polyline_matches_the_google_reference():
    points = np.array([[38.5, -120.2], [40.7, -120.95], [43.252, -126.453]])
    encoded = encode_polyline(points)
    assert encoded == "_p~iF~ps|U_ulLnnqC_mqNvxq`@"
    assert decode_polyline(encoded) == [tuple(p) for p in points.tolist()]


@pytest.mark.parametrize(
    ("name", "lat", "lng", "inside"),
    [
        ("Chicago", 41.88, -87.63, True),
        ("Key West", 24.5551, -81.78, True),
        ("Point Roberts", 48.985, -123.07, True),
        ("Eastport", 44.906, -66.99, True),
        ("Toronto", 43.65, -79.38, False),
        ("Windsor ON", 42.30, -83.03, False),
        ("Tijuana", 32.51, -117.04, False),
        ("Monterrey", 25.67, -100.31, False),
        ("Atlantic", 36.0, -70.0, False),
        ("Lake Michigan", 43.5, -87.0, False),
        ("Anchorage", 61.22, -149.9, False),
        ("Honolulu", 21.31, -157.86, False),
        ("San Juan", 18.47, -66.11, False),
        ("Null island", 0.0, 0.0, False),
    ],
)
def test_contiguous_us_outline(name, lat, lng, inside):
    assert boundary.contains(lat, lng) is inside
    assert bool(boundary.contains_many([lat], [lng])[0]) is inside
