"""Small, pure cleaning functions. Each returns None when a value cannot be repaired."""
from __future__ import annotations

import re
from datetime import datetime

from warehouse.config import CITIES, DATE_FORMATS, PAYMENT_ALIASES, SEGMENTS

_CITY_LOOKUP = {c.lower(): c for c in CITIES}
_SEGMENT_LOOKUP = {s.lower(): s for s in SEGMENTS}


def blank_to_none(value: object) -> str | None:
    """Strip a raw text value; empty strings and missing values become None."""
    if value is None:
        return None
    if isinstance(value, float) and value != value:
        return None
    text = str(value).strip()
    return text or None


def parse_date(value: object) -> str | None:
    """Parse the date formats found in the exports and return ISO ``YYYY-MM-DD``."""
    text = blank_to_none(value)
    if text is None:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse_timestamp(value: object) -> str | None:
    """Normalise an ``updated_at`` value to ``YYYY-MM-DD HH:MM:SS``."""
    text = blank_to_none(value)
    if text is None:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return None


def parse_money(value: object) -> float | None:
    """'₹1,299.00', 'Rs. 499', ' 1299 ' -> float. Returns None if not a number."""
    text = blank_to_none(value)
    if text is None:
        return None
    text = re.sub(r"(?i)^(₹|rs\.?|inr)\s*", "", text).replace(",", "").strip()
    try:
        return round(float(text), 2)
    except ValueError:
        return None


def parse_int(value: object) -> int | None:
    """' 3 ' -> 3, '2.0' -> 2, 'abc' -> None."""
    text = blank_to_none(value)
    if text is None:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return int(number) if number.is_integer() else None


def tidy_name(value: object) -> str | None:
    """Collapse whitespace and fix names exported in ALL CAPS or all lower case.

    Mixed-case names are trusted as they are. For all-caps/all-lower names, alphabetic
    words are capitalised and short alphanumeric tokens (USB-C, SPF50, 5L) are upper-cased.
    """
    text = blank_to_none(value)
    if text is None:
        return None
    text = re.sub(r"\s+", " ", text)
    if not (text.isupper() or text.islower()):
        return text
    words = []
    for word in text.split(" "):
        if word.isalpha():
            words.append(word.capitalize())
        elif len(word) <= 5:
            words.append(word.upper())
        else:
            words.append(word)
    return " ".join(words)


def canonical_city(value: object) -> str | None:
    text = blank_to_none(value)
    return None if text is None else _CITY_LOOKUP.get(re.sub(r"\s+", " ", text).lower())


def canonical_segment(value: object) -> str | None:
    text = blank_to_none(value)
    return None if text is None else _SEGMENT_LOOKUP.get(text.lower())


def canonical_payment(value: object) -> str | None:
    """'upi', ' UPI ', 'COD', 'netbanking' -> one of config.PAYMENT_METHODS."""
    text = blank_to_none(value)
    if text is None:
        return None
    return PAYMENT_ALIASES.get(re.sub(r"[^a-z]", "", text.lower()))


def canonical_id(value: object) -> str | None:
    """Business keys are upper-case without spaces: ' c00012 ' -> 'C00012'."""
    text = blank_to_none(value)
    return None if text is None else text.replace(" ", "").upper()
