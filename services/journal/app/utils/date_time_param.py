# Copyright 2026 masa@kugel
"""Parsing of date and time query parameters (issue #382)."""

from datetime import datetime

import pytz

from app.config.settings import settings


def parse_date_time_param(value: str) -> datetime:
    """
    Parse a date and time given in a query into a point in time.

    Accepts the basic form YYYYMMDDTHHMMSS and ISO 8601 (for example
    2026-12-25T10:15:30, 2026-12-25T10:15:30.123+09:00 or 2026-12-25T01:15:30Z).
    A value without an offset is a time in the application's time zone
    (settings.TIMEZONE), the zone in which the services write their times.

    Args:
        value: The value from the query

    Returns:
        A time zone aware datetime

    Raises:
        ValueError: If the value is not a date with a time
    """
    # A date alone would be read as midnight, which is wrong as the end of a range
    if "T" not in value:
        raise ValueError(f"{value!r} is not a date and time: the date and the time are separated by 'T'")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = pytz.timezone(settings.TIMEZONE).localize(parsed)
    return parsed
