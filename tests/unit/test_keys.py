import pytest

from apps.stations.keys import fold, normalize_key, place_keys, squash


@pytest.mark.parametrize(
    ("raw", "key"),
    [
        ("  Big   Cabin ", "BIG CABIN"),
        ("St. Louis", "ST LOUIS"),
        ("Saint Louis", "ST LOUIS"),
        ("Ste. Genevieve", "STE GENEVIEVE"),
        ("Fort Worth", "FT WORTH"),
        ("Mount Vernon", "MT VERNON"),
        ("Española", "ESPANOLA"),
        ("Coeur d'Alene", "COEUR DALENE"),
        ("Winston-Salem", "WINSTON SALEM"),
        ("S Coffeyville", "SOUTH COFFEYVILLE"),
        ("Ｃｈｉｃａｇｏ", "CHICAGO"),
    ],
)
def test_normalize_key(raw, key):
    assert normalize_key(raw) == key


@pytest.mark.parametrize(
    ("census_name", "lsad", "name_key"),
    [
        ("Kansas City city", "25", "KANSAS CITY"),
        ("Boise City city", "25", "BOISE CITY"),
        ("Carson City", "00", "CARSON CITY"),
        ("Carson City city", "25", "CARSON CITY"),
        ("Nashville-Davidson metropolitan government (balance)", "00", "NASHVILLE"),
        ("Indianapolis city (balance)", "00", "INDIANAPOLIS"),
        ("Athens-Clarke County unified government (balance)", "00", "ATHENS"),
        ("Louisville/Jefferson County metro government (balance)", "00", "LOUISVILLE"),
        ("Butte-Silver Bow (balance)", "00", "BUTTE"),
        ("Lexington-Fayette urban county", "UC", "LEXINGTON FAYETTE"),
        ("Winston-Salem city", "25", "WINSTON SALEM"),
        ("Abanda CDP", "57", "ABANDA"),
        ("Autaugaville CCD", None, "AUTAUGAVILLE"),
        ("Espanola city", "25", "ESPANOLA"),
    ],
)
def test_place_keys_strip_legal_descriptors(census_name, lsad, name_key):
    assert place_keys(census_name, lsad)[0] == name_key


def test_full_key_keeps_the_descriptor():
    assert place_keys("Kansas City city", "25") == ("KANSAS CITY", "KANSAS CITY CITY")


def test_squash_and_fold():
    assert squash("MC ALLEN") == squash("MCALLEN")
    assert fold("Ａ，Ｂ") == "A,B"
