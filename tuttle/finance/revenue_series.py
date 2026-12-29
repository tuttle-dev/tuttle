"""Revenue over time, in the periods the dashboard shows."""

import calendar
import datetime
from typing import List, Optional

import pandas
from pandas import DataFrame

from ..currency import primary_currency
from ..model import Invoice, Project
from .revenue import (
    committed_contracts,
    contracted_revenue,
    convert_invoice,
    distinct,
    revenue_from_calendar,
    spread,
    term_end,
)

# Bucket sizes per granularity: pandas period alias, buckets per window, and
# how many of those buckets sit in the future when viewing the present.
_GRANULARITY = {
    "week": ("W", 13, 3),
    "month": ("M", 16, 3),
    "year": ("Y", 0, 0),
}


def revenue_window(
    granularity: str,
    offset: int = 0,
    today: Optional[datetime.date] = None,
) -> tuple:
    """Start and end date of the visible window for a paged revenue chart.

    *offset* pages the window: 0 is the window containing today, -1 the one
    before it, and so on.  A month window spans 16 buckets and a week window
    13, both reaching three buckets into the future at offset 0 so planned
    work is visible.  Any 16 consecutive months contain a January, so the
    month view always has a year boundary on screen.
    """
    today = today or datetime.date.today()
    freq, size, ahead = _GRANULARITY[granularity]
    if size == 0:
        raise ValueError(f"{granularity} is not a paged granularity")

    current = pandas.Period(today, freq=freq)
    last = current + ahead + offset * size
    first = last - (size - 1)
    return first.start_time.date(), last.end_time.date()


def _data_extent(
    invoices: List[Invoice],
    time_data: Optional[DataFrame],
) -> tuple:
    """Earliest and latest date covered by invoices or calendar events."""
    dates = [inv.revenue_date for inv in invoices if inv.is_counted and inv.revenue_date]
    if time_data is not None and not time_data.empty:
        dates.append(time_data.index.min().date())
        dates.append(time_data.index.max().date())
    if not dates:
        return None, None
    return min(dates), max(dates)


def _bucket_label(start: datetime.date, granularity: str) -> str:
    if granularity == "week":
        return f"W{start.isocalendar()[1]:02d}"
    if granularity == "year":
        return str(start.year)
    return calendar.month_abbr[start.month]


def _bucket_year(start: datetime.date, granularity: str) -> int:
    """The year a bucket belongs to: for a week, the ISO year its number counts in.

    The week of 29 December 2025 is W01 of 2026, not of 2025.
    """
    if granularity == "week":
        return start.isocalendar()[0]
    return start.year


def revenue_series(
    invoices: List[Invoice],
    projects: List[Project],
    time_data: Optional[DataFrame],
    granularity: str = "month",
    offset: int = 0,
    country: str = "",
    today: Optional[datetime.date] = None,
) -> dict:
    """Received, invoiced, planned and contracted revenue per bucket for one chart window.

    Reconciles the revenue sources the dashboard chart needs into a single
    series so the frontend does not have to join them: invoices give
    ``received`` (paid, keyed by payment date) and ``invoiced`` (sent but
    unpaid, keyed by invoice date), the calendar gives ``planned`` — tracked or scheduled work that no
    timesheet has billed yet, in the past as well as the future — and
    committed contracts give ``contracted``, the agreed work not yet in the
    calendar (see :func:`contracted_revenue`). All four are net of VAT, so
    invoicing planned work moves it between layers without changing the total.

    *granularity* is "week", "month" or "year".  Week and month windows are
    paged with *offset*; the year window always spans the full data extent.
    Empty buckets are included so the time axis stays continuous. Amounts
    without an exchange rate are left out, and ``unconverted`` names them.
    """
    if granularity not in _GRANULARITY:
        raise ValueError(f"unknown granularity: {granularity}")

    today = today or datetime.date.today()
    freq = _GRANULARITY[granularity][0]
    currency = primary_currency(country)
    extent_start, extent_end = _data_extent(invoices, time_data)

    if granularity == "year":
        first_year = min(extent_start.year if extent_start else today.year, today.year)
        last_year = max(extent_end.year if extent_end else today.year, today.year)
        for contract, members in committed_contracts(projects, today):
            end = term_end(contract, members)
            if end:
                last_year = max(last_year, end.year)
        window_start = datetime.date(first_year, 1, 1)
        window_end = datetime.date(last_year, 12, 31)
    else:
        window_start, window_end = revenue_window(granularity, offset, today=today)

    periods = pandas.period_range(start=window_start, end=window_end, freq=freq)
    left_out: List[str] = []
    buckets = {
        p: {
            "bucket": p.start_time.date().isoformat(),
            "bucket_end": p.end_time.date().isoformat(),
            "label": _bucket_label(p.start_time.date(), granularity),
            "year": _bucket_year(p.start_time.date(), granularity),
            "received": 0.0,
            "invoiced": 0.0,
            "planned": 0.0,
            "contracted": 0.0,
            "invoice_count": 0,
            "hours": 0.0,
        }
        for p in periods
    }

    for inv in invoices:
        if not inv.is_counted or not inv.date:
            continue
        period = pandas.Period(inv.revenue_date, freq=freq)
        bucket = buckets.get(period)
        if bucket is None:
            continue
        converted = convert_invoice(inv, currency, left_out)
        if converted is None:
            continue
        net = float(converted[0] - converted[1])
        if inv.paid:
            bucket["received"] += net
            bucket["invoice_count"] += 1
        elif inv.sent:
            bucket["invoiced"] += net
            bucket["invoice_count"] += 1

    cal = revenue_from_calendar(
        time_data, projects, window_start, window_end, invoices=invoices, freq=freq, currency=currency, left_out=left_out
    )
    if not cal.empty:
        grouped = cal.groupby("period").agg(revenue=("revenue", "sum"), hours=("hours", "sum")).reset_index()
        for _, row in grouped.iterrows():
            bucket = buckets.get(pandas.Period(row["period"], freq=freq))
            if bucket is None:
                continue
            bucket["planned"] += max(0.0, float(row["revenue"]))
            bucket["hours"] += float(row["hours"])

    contracted = contracted_revenue(
        projects, invoices, time_data, window_end, currency=currency, today=today, left_out=left_out
    )
    for period, amount in spread(contracted, freq, window_start, window_end).items():
        buckets[period]["contracted"] += amount

    current_period = pandas.Period(today, freq=freq)
    rows = []
    previous_year = None
    for period in periods:
        row = buckets[period]
        row["is_current"] = period == current_period
        row["is_future"] = period > current_period
        row["is_year_start"] = previous_year is not None and row["year"] != previous_year
        row["total"] = round(row["received"] + row["invoiced"] + row["planned"] + row["contracted"], 2)
        for key in ("received", "invoiced", "planned", "contracted", "hours"):
            row[key] = round(row[key], 2)
        previous_year = row["year"]
        rows.append(row)

    paged = granularity != "year"
    return {
        "granularity": granularity,
        "offset": offset,
        "currency": currency,
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "buckets": rows,
        "total": round(sum(r["total"] for r in rows), 2),
        "has_earlier": bool(paged and extent_start and extent_start < window_start),
        "has_later": bool(paged and offset < 0),
        "unconverted": distinct(left_out),
    }
