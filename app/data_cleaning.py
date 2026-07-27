"""
The source sheets have the usual mess you get from a sales/ops team
maintaining a spreadsheet by hand: blank cells that mean "0" in some
columns and "unknown" in others, "NONE" typed as literal text instead of
an empty cell, dates in at least two formats, and status labels that
differ only in casing or trailing whitespace.

Nothing here tries to be clever about *fixing* the data - it just makes
sure the agent doesn't crash on it and can flag when something looks off
rather than silently treating a missing value as zero.
"""

import re
from datetime import datetime

NULL_TOKENS = {"", "none", "n/a", "na", "null", "-", "--", "tbd"}

DATE_FORMATS = [
    "%Y-%m-%d",
    "%d-%m-%Y",
    "%m/%d/%Y",
    "%d/%m/%Y",
    "%b %d, %Y",
    "%d %b %Y",
]


def is_null(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and value.strip().lower() in NULL_TOKENS:
        return True
    return False


def clean_text(value) -> str | None:
    if is_null(value):
        return None
    return re.sub(r"\s+", " ", str(value)).strip()


def parse_number(value):
    """Handles values like '1,433,885.902', '  0 ', '(82907.29)' for
    negatives written accountant-style, and blank cells."""
    if is_null(value):
        return None
    s = str(value).strip().replace(",", "")
    negative = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        n = float(s)
        return -n if negative else n
    except ValueError:
        return None


def parse_date(value):
    if is_null(value):
        return None
    s = str(value).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    # monday.com date columns often come through as JSON like {"date": "2025-01-14"}
    m = re.search(r"\d{4}-\d{2}-\d{2}", s)
    if m:
        return m.group(0)
    return None


def normalize_status(value) -> str | None:
    """Collapses casing/whitespace variants of the same status label so
    'fully billed', 'Fully Billed ', 'FULLY BILLED' all group together."""
    text = clean_text(value)
    if text is None:
        return None
    return " ".join(w.capitalize() for w in text.split())


def clean_item(column_values: dict, numeric_fields: set = None, date_fields: set = None) -> dict:
    """column_values: {column_title: raw_text_or_value}
    Returns a cleaned dict plus a _quality flags list noting anything
    that couldn't be parsed, so the agent can mention it instead of
    quietly making something up.
    """
    numeric_fields = numeric_fields or set()
    date_fields = date_fields or set()
    cleaned = {}
    flags = []

    for key, raw in column_values.items():
        if key in numeric_fields:
            parsed = parse_number(raw)
            if parsed is None and not is_null(raw):
                flags.append(f"couldn't parse '{key}' value: {raw!r}")
            cleaned[key] = parsed
        elif key in date_fields:
            parsed = parse_date(raw)
            if parsed is None and not is_null(raw):
                flags.append(f"couldn't parse '{key}' date: {raw!r}")
            cleaned[key] = parsed
        else:
            cleaned[key] = clean_text(raw)

    if flags:
        cleaned["_quality_flags"] = flags
    return cleaned
