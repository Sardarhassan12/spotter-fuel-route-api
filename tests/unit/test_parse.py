from decimal import Decimal

import pytest

from apps.stations.importers.parse import (
    PriceFileError,
    clean_text,
    parse_price,
    parse_price_file,
    repair_mojibake,
)

SCOPE = {"OK": True, "WI": True, "ON": False, "AK": False}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("3.00733333", Decimal("3.00733333")),
        ("2.687333", Decimal("2.687333")),
        ("19.99", Decimal("19.99")),
        ("1e1", None),
        ("-0", None),
        ("-3.10", None),
        ("NaN", None),
        ("Infinity", None),
        ("3.1234567890123", None),
        ("0.0", None),
        ("25.00", None),
        ("3", None),
        (" 3.10", None),
    ],
)
def test_parse_price_is_strict(text, expected):
    assert parse_price(text) == expected


def test_repair_mojibake_round_trip():
    assert repair_mojibake("STUCKEYâ€™S #1") == "STUCKEY’S #1"
    assert repair_mojibake("PLAIN NAME") == "PLAIN NAME"
    assert repair_mojibake("Ã not really mojibake ✓") == "Ã not really mojibake ✓"


def test_clean_text_collapses_whitespace():
    assert clean_text("  I-44,  EXIT 283  ") == "I-44, EXIT 283"


def test_rows_are_typed_and_rejects_carry_reasons(price_file):
    path = price_file(
        '7,WOODSHED OF BIG CABIN,"I-44, EXIT 283 & US-69",Big Cabin,OK,307,3.00733333',
        "8,ONTARIO STOP,HWY 401,London,ON,500,4.199",
        "9,BAD PRICE,I-90,Tomah,WI,420,1e1",
        "10,UNKNOWN STATE,I-90,Somewhere,ZZ,420,3.10",
        "11,,I-90,Tomah,WI,420,3.10",
        "12,TOO FEW,I-90",
        "x13,BAD ID,I-90,Tomah,WI,420,3.10",
        "14,ALASKA STOP,AK-1,Anchorage,AK,420,3.10",
    )
    result = parse_price_file(path, SCOPE)
    assert [row.opis_id for row in result.rows] == [7]
    row = result.rows[0]
    assert (row.city, row.state, row.rack_id, row.price) == (
        "Big Cabin",
        "OK",
        307,
        Decimal("3.00733333"),
    )
    assert [(r.row_number, r.reason) for r in result.rejects] == [
        (3, "outside_scope_country"),
        (4, "invalid_price"),
        (5, "unknown_state"),
        (6, "missing_field"),
        (7, "malformed_row"),
        (8, "malformed_row"),
        (9, "outside_scope_country"),
    ]
    assert result.rejects[0].raw_line == "8,ONTARIO STOP,HWY 401,London,ON,500,4.199"
    assert result.total == 8


def test_wrong_header_is_refused(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("id,name\n1,x\n", encoding="utf-8")
    with pytest.raises(PriceFileError, match="unexpected header"):
        parse_price_file(path, SCOPE)


def test_non_utf8_file_is_refused(tmp_path):
    path = tmp_path / "latin1.csv"
    path.write_bytes("OPIS Truckstop ID,Truckstop Name\n1,Caf\xe9\n".encode("latin-1"))
    with pytest.raises(PriceFileError, match="not UTF-8"):
        parse_price_file(path, SCOPE)


def test_byte_order_mark_and_crlf_are_accepted(tmp_path):
    path = tmp_path / "bom.csv"
    header = "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price"
    path.write_bytes(f"\ufeff{header}\r\n7,A,B,Big Cabin,OK,1,3.10\r\n".encode())
    assert len(parse_price_file(path, SCOPE).rows) == 1
