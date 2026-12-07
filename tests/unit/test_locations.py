import pytest

from apps.planner.locations import split_city_state


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Chicago, IL", ("Chicago", "IL")),
        ("Chicago IL", ("Chicago", "IL")),
        ("Chicago, Illinois", ("Chicago", "ILLINOIS")),
        ("Chicago, IL 60601", ("Chicago", "IL")),
        ("Chicago, IL, USA", ("Chicago", "IL")),
        ("Chicago\uff0c IL", ("Chicago", "IL")),  # full-width comma, folded by NFKC
        ("Charleston West Virginia", ("Charleston", "WEST VIRGINIA")),
        ("Salt Lake City UT", ("Salt Lake City", "UT")),
        ("Toronto, ON", ("Toronto", "ON")),
        ("Chicago", None),
        (", IL", None),
        ("Chicago, Narnia", None),
    ],
)
def test_split_city_state(text, expected):
    assert split_city_state(text) == expected
