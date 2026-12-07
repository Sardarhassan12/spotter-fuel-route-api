import pytest

from apps.stations.importers.locate import (
    Candidate,
    GeocodeHit,
    PlaceDirectory,
    choose,
    confidence_for,
    load_aliases,
    resolve,
)

DALLAS_MESQUITE = Candidate("4848072", "place", True, 47.0, 32.7629, -96.5888)
VALLEY_MESQUITE = Candidate("4848084", "place", False, 0.6, 26.3626, -98.0126)
TOWNSHIP = Candidate("0000000001", "cousub", False, 90.0, 32.80, -96.60)


def test_incorporated_place_beats_bigger_statistical_areas():
    pick, spread = choose([TOWNSHIP, VALLEY_MESQUITE, DALLAS_MESQUITE])
    assert pick is DALLAS_MESQUITE
    assert spread == pytest.approx(449, abs=5)


@pytest.mark.parametrize(
    ("spread", "confidence"),
    [(0, "high"), (5, "high"), (5.1, "medium"), (25, "medium"), (26, "low")],
)
def test_confidence_bands(spread, confidence):
    assert confidence_for(spread) == confidence


def test_single_candidate_is_high_confidence_with_place_radius():
    resolution = resolve([DALLAS_MESQUITE], None)
    assert resolution.confidence == "high"
    assert resolution.method == "census_place"
    assert resolution.uncertainty_mi == pytest.approx((47.0 / 3.14159) ** 0.5, abs=0.01)


def test_ambiguous_name_reports_the_spread_as_uncertainty():
    resolution = resolve([DALLAS_MESQUITE, VALLEY_MESQUITE], None)
    assert resolution.confidence == "low"
    assert resolution.uncertainty_mi == resolution.candidate_spread_mi
    assert resolution.uncertainty_mi > 400


def test_geocoder_breaks_a_tie_when_it_lands_on_a_candidate():
    hit = GeocodeHit(26.36, -98.01, 1.0, "nominatim:node/1")
    resolution = resolve([DALLAS_MESQUITE, VALLEY_MESQUITE], hit)
    assert resolution.confidence == "medium"
    assert resolution.place_geoid == VALLEY_MESQUITE.geoid
    assert resolution.source_ref == "nominatim:node/1"


def test_geocoder_far_from_every_candidate_leaves_it_low():
    hit = GeocodeHit(30.0, -100.0, 1.0, "nominatim:node/1")
    assert resolve([DALLAS_MESQUITE, VALLEY_MESQUITE], hit).confidence == "low"


def test_geocoder_alone_resolves_with_its_box_radius():
    resolution = resolve([], GeocodeHit(39.76, -105.6, 1.7, "nominatim:node/151370749"))
    assert (resolution.method, resolution.confidence) == ("nominatim", "medium")
    assert resolution.uncertainty_mi == 1.7
    wide = resolve([], GeocodeHit(39.76, -105.6, 40.0, "nominatim:relation/1"))
    assert wide.confidence == "low"


def test_nothing_found_is_unresolved():
    resolution = resolve([], None)
    assert (resolution.method, resolution.confidence, resolution.lat) == (
        "unresolved",
        "none",
        None,
    )


def test_directory_applies_aliases_and_squashed_keys():
    rows = [
        ("1608830", "place", "ID", "BOISE CITY", "BOISE CITY CITY", True, 84.0, 43.6, -116.2),
        ("4845384", "place", "TX", "MCALLEN", "MCALLEN CITY", True, 48.0, 26.2, -98.2),
    ]
    directory = PlaceDirectory(rows, load_aliases())
    assert [c.geoid for c in directory.candidates("ID", "BOISE")] == ["1608830"]
    assert [c.geoid for c in directory.candidates("TX", "MC ALLEN")] == ["4845384"]
    assert directory.candidates("TX", "BOISE") == []
