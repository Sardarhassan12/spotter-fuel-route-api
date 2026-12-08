import numpy as np
import pytest
from scipy.spatial import cKDTree

from engine.corridor import build_route_line, find_hits
from engine.geo import haversine_miles, unit_vectors

# A straight east-west line across Kansas, inside the US: about 345 miles.
LAT = np.array([38.8, 38.8])
LNG = np.array([-101.5, -95.0])


def stations(points, uncertainty):
    lat, lng = np.array(points).T
    vectors = unit_vectors(lat, lng)
    return cKDTree(vectors), vectors, np.array(uncertainty, dtype=float)


def hits_for(route, points, uncertainty, **overrides):
    tree, vectors, unc = stations(points, uncertainty)
    options = {"base_miles": 2.0, "max_uncertainty_miles": 10.0, "pass_split_miles": 20.0}
    options.update(overrides)
    return find_hits(route, tree, vectors, unc, **options)


def test_markers_are_scaled_to_the_provider_distance():
    route = build_route_line(LAT, LNG, provider_miles=360.0)
    assert route.miles[-1] == pytest.approx(360.0)
    assert route.outside_us_miles == 0


def test_station_acceptance_uses_its_own_uncertainty():
    route = build_route_line(LAT, LNG, provider_miles=350.0)
    north_5mi = 38.8 + 5 / 69.0
    hits = hits_for(route, [(north_5mi, -98.0), (north_5mi, -97.0)], [1.0, 4.0])
    assert [h.station_index for h in hits] == [1]
    assert hits[0].distance_mi == pytest.approx(5.0, abs=0.05)


def test_marker_matches_along_route_distance():
    route = build_route_line(LAT, LNG, provider_miles=haversine_miles(38.8, -101.5, 38.8, -95.0))
    (hit,) = hits_for(route, [(38.8, -98.0)], [0.0])
    assert hit.mile == pytest.approx(haversine_miles(38.8, -101.5, 38.8, -98.0), abs=0.3)


def test_out_and_back_gives_one_candidate_per_pass():
    lat = np.array([38.8, 38.8, 38.8])
    lng = np.array([-101.5, -95.0, -101.0])
    route = build_route_line(lat, lng, provider_miles=650.0)
    hits = hits_for(route, [(38.8, -98.0)], [0.0])
    assert len(hits) == 2
    assert hits[1].mile - hits[0].mile > 300


def test_no_candidates_on_foreign_stretches():
    # Detroit to Buffalo through Ontario: a US station near the Canadian stretch is skipped.
    lat = np.array([42.33, 42.6, 42.89])
    lng = np.array([-83.05, -81.0, -78.88])
    route = build_route_line(lat, lng, provider_miles=256.0)
    assert route.outside_us_miles > 150
    assert hits_for(route, [(42.6, -81.0)], [0.0]) == []


@pytest.mark.parametrize(
    ("name", "lat", "lng"),
    [
        # Water the land outline leaves out; every one once raised route_outside_usa.
        ("Bay Bridge, San Francisco", [37.79, 37.80, 37.815], [-122.39, -122.37, -122.357]),
        ("Seven Mile Bridge, Florida Keys", [24.70, 24.69, 24.675], [-81.10, -81.17, -81.241]),
        ("Verrazzano Bridge, New York", [40.61, 40.604, 40.60], [-74.06, -74.052, -74.04]),
        ("Delaware Memorial Bridge", [39.69, 39.692, 39.695], [-75.54, -75.529, -75.52]),
    ],
)
def test_us_water_is_not_foreign(name, lat, lng):
    route = build_route_line(np.array(lat), np.array(lng), provider_miles=5.0)
    assert route.outside_us_miles == 0, name


def test_mexico_counts_as_foreign():
    # El Paso into Ciudad Juarez and on to Chihuahua.
    route = build_route_line(
        np.array([31.76, 31.0, 28.63]), np.array([-106.45, -106.4, -106.07]), 230.0
    )
    assert route.outside_us_miles > 150
