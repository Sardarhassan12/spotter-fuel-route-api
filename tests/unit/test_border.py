import numpy as np

from engine import boundary
from engine.border import bypass_waypoint, foreign_span
from engine.corridor import build_route_line

# Detroit to Buffalo the way OSRM drives it: across the river into Ontario and back.
ONTARIO = build_route_line(
    np.array([42.33, 42.30, 42.6, 42.9, 42.89]),
    np.array([-83.05, -82.9, -81.0, -79.1, -78.88]),
    256.0,
)
# Westbound Seattle to Bangor clips Quebec as well; one waypoint must cover both.
ONTARIO_AND_QUEBEC = build_route_line(
    np.array([42.33, 42.6, 42.9, 43.2, 44.0, 45.2, 45.4, 44.8]),
    np.array([-83.05, -81.0, -79.1, -76.0, -73.0, -71.5, -70.8, -68.8]),
    900.0,
)


def test_us_only_route_has_no_foreign_span_or_waypoint():
    line = build_route_line(np.array([38.8, 38.8]), np.array([-101.5, -95.0]), 350.0)
    assert foreign_span(line) is None
    assert bypass_waypoint(line) is None


def test_ontario_detour_point_is_south_of_lake_erie_and_inland():
    lat, lng = bypass_waypoint(ONTARIO)
    assert 40.5 < lat < 42.0 and -82.0 < lng < -79.5
    assert boundary.contains(lat, lng)
    assert not boundary.foreign_many([lat], [lng])[0]
    assert boundary.distance_to_edge_miles(lat, lng) >= 10


def test_span_runs_from_the_first_to_the_last_foreign_point():
    start, end = foreign_span(ONTARIO_AND_QUEBEC)
    assert ONTARIO_AND_QUEBEC.lng[start] < -82.5
    assert ONTARIO_AND_QUEBEC.lng[end] > -71.5
    lat, lng = bypass_waypoint(ONTARIO_AND_QUEBEC)
    assert boundary.contains(lat, lng)
    assert not boundary.foreign_many([lat], [lng])[0]
