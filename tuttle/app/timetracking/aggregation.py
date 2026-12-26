"""Time-tracking data aggregation and serialization.

Converts pandas DataFrames (the in-memory time-tracking store) into
JSON-safe dicts suitable for the frontend calendar view, event lists,
and summary panels.
"""

import calendar as cal_mod
import datetime
from collections import Counter
from typing import Optional

import pandas
from pandas import DataFrame

from ...timetracking import (
    DEFAULT_WORKDAY_HOURS,
    event_hours,
    sum_hours_by_tag,
    total_event_hours,
)


def df_to_records(df: DataFrame, tag_to_workday: Optional[dict] = None) -> list:
    """Convert a time-tracking DataFrame to a list of JSON-safe dicts.

    Each record includes ``is_future`` indicating whether the event is
    in the future (planned allocation) vs the past (tracked time), and a
    ``key`` that tells it from every other record. Calendar events have no id,
    so theirs is what they are, numbered where two are the same.
    """
    if df is None or df.empty:
        return []
    tag_to_workday = tag_to_workday or {}
    now = datetime.datetime.now(tz=datetime.timezone.utc)
    records = []
    same_events: Counter = Counter()
    for idx, row in df.iterrows():
        begin = idx
        begin_dt = begin if isinstance(begin, datetime.datetime) else None
        if hasattr(begin, "isoformat"):
            begin = begin.isoformat()
        end = row.get("end")
        if hasattr(end, "isoformat"):
            end = end.isoformat()
        tag = str(row.get("tag", ""))
        workday = tag_to_workday.get(tag, DEFAULT_WORKDAY_HOURS)
        dur_hours = event_hours(row, workday)
        entry_id = row.get("entry_id")
        # Calendar rows carry NaN here once frames are merged.
        entry_id = int(entry_id) if entry_id is not None and entry_id == entry_id else None
        if begin_dt is not None:
            cmp_dt = begin_dt if begin_dt.tzinfo else begin_dt.replace(tzinfo=datetime.timezone.utc)
            is_future = cmp_dt >= now
        else:
            is_future = False
        if entry_id is not None:
            key = f"entry:{entry_id}"
        else:
            event = f"{begin}/{end}/{tag}/{row.get('title', '')}"
            same_events[event] += 1
            key = f"event:{same_events[event]}:{event}"
        records.append(
            {
                "key": key,
                "begin": str(begin),
                "end": str(end) if end is not None else None,
                "duration_hours": round(dur_hours, 2),
                "title": str(row.get("title", "")),
                "tag": str(row.get("tag", "")),
                "description": str(row.get("description", "") or ""),
                "all_day": bool(row.get("all_day", False)),
                "date": str(begin)[:10],
                "is_future": is_future,
                "source": str(row.get("source", "calendar")),
                "entry_id": entry_id,
                "duration_only": bool(row.get("duration_only", False)),
            }
        )
    return records


def empty_calendar_data(year: int, month: int) -> dict:
    _, last_day = cal_mod.monthrange(year, month)
    return {
        "year": year,
        "month": month,
        "first_weekday": datetime.date(year, month, 1).weekday(),
        "days_in_month": last_day,
        "events": [],
        "projects": [],
        "days": {},
        "summary": {"total_events": 0, "total_hours": 0, "planned_hours": 0, "planned_events": 0},
    }


def build_calendar_data(
    df: DataFrame,
    year: int,
    month: int,
    project_tag: Optional[str] = None,
    tag_to_title: Optional[dict] = None,
    tag_to_workday: Optional[dict] = None,
) -> dict:
    """Build a month-view calendar payload from a time-tracking DataFrame.

    Returns a dict with ``events``, ``projects`` (unique tags with hours),
    ``days`` (per-day aggregation, with one marker per project and source),
    and ``summary`` (totals).
    """
    tag_to_title = tag_to_title or {}
    tag_to_workday = tag_to_workday or {}
    start = datetime.date(year, month, 1)
    _, last_day = cal_mod.monthrange(year, month)
    end = datetime.date(year, month, last_day)

    mask = (df.index.date >= start) & (df.index.date <= end)
    month_df = df[mask]
    if project_tag:
        month_df = month_df[month_df["tag"] == project_tag]

    events = df_to_records(month_df, tag_to_workday)

    by_tag = {t: round(h, 2) for t, h in sum_hours_by_tag(month_df, tag_to_workday).items()}
    count_by_tag = month_df.groupby("tag").size().to_dict()
    projects = [
        {
            "tag": t,
            "title": tag_to_title.get(t, t),
            "hours": h,
            "event_count": int(count_by_tag.get(t, 0)),
        }
        for t, h in sorted(by_tag.items(), key=lambda x: -x[1])
    ]

    days: dict = {}
    for idx, row in month_df.iterrows():
        d = str(idx.date()) if hasattr(idx, "date") else str(idx)[:10]
        if d not in days:
            days[d] = {
                "date": d,
                "hours": 0.0,
                "all_day_count": 0,
                "markers": [],
                "count": 0,
            }
        is_all_day = bool(row.get("all_day", False))
        if is_all_day:
            days[d]["all_day_count"] += 1
        else:
            dur = row.get("duration")
            h = dur.total_seconds() / 3600 if hasattr(dur, "total_seconds") else 0
            days[d]["hours"] = round(days[d]["hours"] + h, 2)
        days[d]["count"] += 1
        marker = {"tag": str(row.get("tag", "")), "source": str(row.get("source", "calendar"))}
        if marker["tag"] and marker not in days[d]["markers"]:
            days[d]["markers"].append(marker)

    total_hours = total_event_hours(month_df, tag_to_workday) if len(month_df) else 0

    now = datetime.datetime.now(tz=datetime.timezone.utc)
    if hasattr(month_df.index, "tz") and month_df.index.tz is not None:
        future_mask = month_df.index >= now
    else:
        future_mask = month_df.index >= now.replace(tzinfo=None)
    future_df = month_df[future_mask]
    planned_hours = total_event_hours(future_df, tag_to_workday) if len(future_df) else 0

    return {
        "year": year,
        "month": month,
        "first_weekday": start.weekday(),
        "days_in_month": last_day,
        "events": events,
        "projects": projects,
        "days": days,
        "summary": {
            "total_events": len(month_df),
            "total_hours": total_hours,
            "planned_hours": planned_hours,
            "planned_events": int(future_mask.sum()),
        },
    }


def build_summary(
    df: DataFrame,
    tag_to_title: dict,
    project_tag: Optional[str] = None,
    tag_to_workday: Optional[dict] = None,
) -> dict:
    """Build a time-tracking summary: totals and per-project breakdown.

    *tag_to_title* maps project tags to human-readable titles.
    When *project_tag* is provided, totals and project list are filtered to
    that tag only.
    """
    if df is None or df.empty:
        return {"total_events": 0, "total_hours": 0, "projects": []}

    if project_tag:
        df = df[df["tag"] == project_tag]
        if df.empty:
            return {"total_events": 0, "total_hours": 0, "projects": []}

    tag_to_workday = tag_to_workday or {}
    total_hours = total_event_hours(df, tag_to_workday)
    by_tag = {t: round(h, 1) for t, h in sum_hours_by_tag(df, tag_to_workday).items()}
    project_summaries = []
    for tag, hours in sorted(by_tag.items(), key=lambda x: -x[1]):
        project_summaries.append(
            {
                "tag": tag,
                "title": tag_to_title.get(tag, tag),
                "hours": hours,
                "event_count": int((df["tag"] == tag).sum()),
            }
        )
    return {
        "total_events": len(df),
        "total_hours": round(total_hours, 1),
        "projects": project_summaries,
    }


# Neither source hands Tuttle an event id (the ICS parser makes up a random UID
# when a file has none, and the EventKit helper sends none), so an event is
# known by what it is. The description is left out: it credits no hours.
_IDENTITY_COLUMNS = ["end", "duration", "all_day", "title", "tag", "source"]


def _event_keys(df: DataFrame) -> list[tuple]:
    keys = df.reindex(columns=_IDENTITY_COLUMNS).reset_index(names="begin")
    for col in ("begin", "end"):
        keys[col] = pandas.to_datetime(keys[col], utc=True)
    keys["all_day"] = keys["all_day"].eq(True)
    return list(keys.astype(str).fillna("").itertuples(index=False, name=None))


def merge_dataframes(existing: Optional[DataFrame], new_df: DataFrame) -> DataFrame:
    """Merge *new_df* into *existing*.

    Every row of *new_df* is kept. A re-imported calendar event replaces its
    earlier copy, matched on start, end, duration, all-day, title, tag and
    source, so different events that start at the same time all stay. An
    event whose title or times changed is a different event. Manual entries
    are database rows with their own ids and are never dropped.
    """
    if existing is None or existing.empty:
        return new_df
    combined = pandas.concat([existing, new_df])
    if "source" not in combined.columns:
        combined["source"] = "calendar"
    combined["source"] = combined["source"].fillna("calendar")
    keys = _event_keys(combined)
    old = len(existing)
    reimported = set(keys[old:])
    keep = [
        i >= old or source == "manual" or key not in reimported
        for i, (key, source) in enumerate(zip(keys, combined["source"]))
    ]
    return combined[keep]
