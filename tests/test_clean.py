import pytest

from warehouse.clean import (canonical_city, canonical_id, canonical_payment, parse_date, parse_int, parse_money,
                             tidy_name)


@pytest.mark.parametrize("raw, expected", [
    ("2026-03-05", "2026-03-05"),
    ("05/03/2026", "2026-03-05"),       # day first, as in Indian exports
    ("05-Mar-2026", "2026-03-05"),
    ("2026/03/05", "2026-03-05"),
    ("  2026-03-05 ", "2026-03-05"),
    ("31/02/2026", None),               # impossible date
    ("", None),
    ("yesterday", None),
])
def test_parse_date_handles_mixed_formats(raw, expected):
    assert parse_date(raw) == expected


def test_parse_money_and_quantities():
    assert parse_money("₹1,299.00") == 1299.0
    assert parse_money("Rs. 499") == 499.0
    assert parse_money(" 89.50 ") == 89.5
    assert parse_money("n/a") is None
    assert parse_int(" 3 ") == 3
    assert parse_int("-2") == -2
    assert parse_int("2.5") is None
    assert parse_int("") is None


def test_canonical_values():
    assert canonical_payment(" UPI ") == "UPI"
    assert canonical_payment("cod") == "Cash on Delivery"
    assert canonical_payment("NET BANKING") == "Net Banking"
    assert canonical_payment("cheque") is None
    assert canonical_city("  delhi ") == "Delhi"
    assert canonical_city("Atlantis") is None
    assert canonical_id(" c00012 ") == "C00012"


def test_tidy_name_fixes_case_and_whitespace_only_when_needed():
    assert tidy_name("  Connaught   Place ") == "Connaught Place"
    assert tidy_name("NEXA USB-C CHARGER") == "Nexa USB-C Charger"
    assert tidy_name("kriti sunscreen spf50 ") == "Kriti Sunscreen SPF50"
    assert tidy_name("BlueOak iPhone Case") == "BlueOak iPhone Case"   # mixed case is trusted
