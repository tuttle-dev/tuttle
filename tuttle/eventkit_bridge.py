"""Reading the calendars of a Mac, through the helper app in ``macos_helper``.

On non-macOS platforms every public function degrades gracefully:
``is_available()`` returns False, listing/fetching return empty results.
On macOS, listing and fetching raise a ``HelperError`` when the helper
fails or has no access, so a failure never looks like an empty calendar.
"""

from __future__ import annotations

import datetime
import platform
import subprocess
from typing import Any, Dict

import pandas
from loguru import logger

from .calendar import extract_hashtag
from .macos_helper import NO_ACCESS, HelperError, query_helper

_IS_DARWIN = platform.system() == "Darwin"


class CalendarAccessError(HelperError):
    """Tuttle has no permission to read the user's calendars."""


class CalendarNotFoundError(HelperError):
    """The calendar is no longer on this Mac."""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def is_available() -> bool:
    return _IS_DARWIN


def open_calendar_privacy_settings():
    """Open macOS System Settings → Privacy & Security → Calendars."""
    subprocess.Popen(
        [
            "open",
            "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Privacy_Calendars",
        ]
    )


def list_calendars_with_status() -> Dict[str, Any]:
    """Return calendars and auth_status together."""
    if not _IS_DARWIN:
        return {"calendars": [], "auth_status": "not_available"}
    data = query_helper("list-calendars")
    return {"calendars": data.get("calendars", []), "auth_status": data.get("auth_status", "unknown")}


def fetch_events(
    calendar_id: str,
    from_date: datetime.date,
    to_date: datetime.date,
) -> pandas.DataFrame:
    """Fetch events from a macOS system calendar and return a time-tracking DataFrame.

    An empty frame means the calendar has no events in the range; anything
    that keeps Tuttle from reading them raises a ``HelperError``.
    """
    if not _IS_DARWIN:
        return _empty_df()

    data = query_helper("fetch-events", calendar_id, from_date.isoformat(), to_date.isoformat())
    raw_events = data.get("events")
    if not isinstance(raw_events, list):
        logger.error(f"Calendar helper sent no event list: {data}")
        raise HelperError("no event list in the helper output")
    if not raw_events:
        status = data.get("auth_status")
        if status in NO_ACCESS:
            logger.warning(f"No access to calendars: {status}")
            raise CalendarAccessError(status)
        # The helper also answers an unknown calendar id with no events.
        calendars = query_helper("list-calendars").get("calendars", [])
        if not any(cal.get("id") == calendar_id for cal in calendars):
            logger.warning(f"Calendar {calendar_id} is no longer on this Mac")
            raise CalendarNotFoundError(calendar_id)
        return _empty_df()

    rows = []
    for ev in raw_events:
        try:
            begin_dt = datetime.datetime.fromisoformat(ev["begin"])
            end_dt = datetime.datetime.fromisoformat(ev["end"])
        except KeyError, ValueError:
            continue

        title = ev.get("title", "")
        is_all_day = ev.get("all_day", False)
        tag = extract_hashtag(title)
        description = ev.get("description", "")

        def _ts(dt):
            return (
                pandas.Timestamp(dt).tz_convert("CET")
                if dt.tzinfo
                else pandas.Timestamp(dt).tz_localize("UTC").tz_convert("CET")
            )

        if is_all_day and (end_dt - begin_dt).days > 1:
            # Expand multi-day all-day events into one row per day
            day = begin_dt.date()
            end_date = end_dt.date()
            while day < end_date:
                day_start = datetime.datetime.combine(day, datetime.time.min, tzinfo=begin_dt.tzinfo)
                day_end = day_start + datetime.timedelta(days=1)
                rows.append(
                    {
                        "begin": _ts(day_start),
                        "title": title,
                        "description": description,
                        "end": _ts(day_end),
                        "all_day": True,
                        "duration": datetime.timedelta(days=1),
                        "tag": tag,
                    }
                )
                day += datetime.timedelta(days=1)
        else:
            rows.append(
                {
                    "begin": _ts(begin_dt),
                    "title": title,
                    "description": description,
                    "end": _ts(end_dt),
                    "all_day": is_all_day,
                    "duration": end_dt - begin_dt,
                    "tag": tag,
                }
            )

    if not rows:
        return _empty_df()

    df = pandas.DataFrame(rows)
    df = df.set_index("begin")
    return df


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _empty_df() -> pandas.DataFrame:
    df = pandas.DataFrame(columns=["title", "description", "end", "all_day", "duration", "tag"])
    df.index.name = "begin"
    return df
