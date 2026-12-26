"""Revenue forecasting based on contracts, time allocation, and invoices."""

import calendar
import datetime
from decimal import Decimal
from typing import List, NamedTuple, Optional

import pandas
from pandas import DataFrame

from .fx import convert, primary_currency, rate
from .model import Contract, Invoice, Project, RecurringExpense, SalaryTarget, TaxPrepayment
from .tax_prepayments import in_currency, prepaid_total, prepayments_for
from .tax_reserves import (
    _dynamic_lines,
    _fixed_lines,
    _lines_total,
    charged_expenses,
    compute_spendable_income,
    convert_invoice,
    distinct,
    planned_work_label,
    salary_in_currency,
)
from .time import TimeUnit
from .timetracking import drop_completed, drop_invoiced, event_hours


def revenue_from_calendar(
    time_data: Optional[DataFrame],
    projects: List[Project],
    start_date: datetime.date,
    end_date: datetime.date,
    invoices: Optional[List[Invoice]] = None,
    freq: str = "M",
    currency: Optional[str] = None,
    left_out: Optional[List[str]] = None,
) -> DataFrame:
    """Derive revenue per time bucket from calendar time-tracking events.

    The calendar DataFrame is the source of truth for hours worked (past)
    and hours planned (future).  Filters *time_data* for events in
    [start_date, end_date], groups by *freq* period and project tag, then
    converts hours to revenue via contract rates.  *freq* is a pandas
    period alias — "W", "M" or "Y".

    If *invoices* is given, hours already captured in a timesheet attached
    to an issued invoice (sent or paid, not cancelled) are excluded, keyed
    by the timesheet's own period rather than the invoice's date —
    otherwise work billed in a later month than it was performed would
    show up twice: once as "planned" for the month it was done, and again
    as "invoiced" for the month the invoice was actually raised. A draft's
    hours stay planned until it is sent. An invoice typed in by hand has no
    timesheet: its billing period counts instead.

    Completed projects are left out: they are invoiced and paid in full.

    If *currency* is given, revenue from a contract in another currency is
    converted at the current month's rate (uninvoiced work has no invoice
    date to pin a rate to), the same as the tax view's planned revenue.
    Work whose rate cannot be resolved is left out rather than mixed in, and
    named in *left_out* if given.

    Returns a DataFrame with columns: period, project, revenue, contract_id, hours.
    """
    empty = DataFrame(columns=["period", "project", "revenue", "contract_id", "hours"])
    if time_data is None or time_data.empty:
        return empty

    tag_to_project = {p.tag: p for p in projects if p.tag and p.contract}

    index_dates = time_data.index.date
    mask = (index_dates >= start_date) & (index_dates <= end_date)
    filtered = drop_completed(time_data[mask], projects)
    if filtered.empty:
        return empty

    if invoices:
        filtered = drop_invoiced(filtered, invoices)
        if filtered.empty:
            return empty

    records = []
    df = filtered.copy()
    df["_period"] = pandas.to_datetime(df.index).to_period(freq).to_timestamp()
    df["_hours"] = df.apply(
        lambda row: event_hours(
            row,
            tag_to_project[row["tag"]].contract.units_per_workday if row["tag"] in tag_to_project else 8,
        ),
        axis=1,
    )

    grouped = df.groupby(["_period", "tag"]).agg(hours=("_hours", "sum")).reset_index()
    for _, row in grouped.iterrows():
        tag = row["tag"]
        project = tag_to_project.get(tag)
        if not project:
            continue
        contract = project.contract
        if not contract.rate:
            continue
        unit_hours = contract.units_per_workday if contract.unit == TimeUnit.day else 1
        billable_units = row["hours"] / unit_hours
        revenue = Decimal(str(billable_units)) * contract.rate
        if currency and contract.currency not in (currency, None):
            revenue = convert(revenue, contract.currency, currency, datetime.date.today())
            if revenue is None:
                if left_out is not None:
                    left_out.append(planned_work_label(project))
                continue
        records.append(
            {
                "period": row["_period"],
                "project": project.title,
                "revenue": float(revenue),
                "contract_id": contract.id,
                "hours": round(row["hours"], 1),
            }
        )

    if not records:
        return empty
    return DataFrame(records)


def monthly_revenue_from_calendar(
    time_data: Optional[DataFrame],
    projects: List[Project],
    start_date: datetime.date,
    end_date: datetime.date,
    invoices: Optional[List[Invoice]] = None,
    currency: Optional[str] = None,
    left_out: Optional[List[str]] = None,
) -> DataFrame:
    """Monthly view of :func:`revenue_from_calendar`, keyed by ``month``.

    Returns a DataFrame with columns: month, project, revenue, contract_id, hours.
    """
    df = revenue_from_calendar(
        time_data, projects, start_date, end_date, invoices=invoices, freq="M", currency=currency, left_out=left_out
    )
    return df.rename(columns={"period": "month"})


class ContractedSlice(NamedTuple):
    """Contracted revenue of one contract, spread evenly over the days from *start* to *end*."""

    contract: Contract
    start: datetime.date
    end: datetime.date
    amount: float  # net, in the primary currency


def _committed_contracts(projects: List[Project], today: datetime.date) -> list:
    """(contract, its projects) for each open contract with a project past Lead and Offer."""
    groups: dict = {}
    for project in projects:
        contract = project.contract
        if contract is None:
            continue
        key = contract.id if contract.id is not None else id(contract)
        groups.setdefault(key, (contract, []))[1].append(project)
    return [
        (contract, members)
        for contract, members in groups.values()
        if not contract.is_completed and any(p.is_committed(today) for p in members)
    ]


def _term_end(contract: Contract, members: List[Project]) -> Optional[datetime.date]:
    """Last day of the contract's term: its end date, else the latest end date of its projects."""
    if contract.end_date:
        return contract.end_date
    ends = [p.end_date for p in members if p.end_date]
    return max(ends) if ends else None


def _invoiced_net(contract: Contract, invoices: List[Invoice]) -> Decimal:
    """Net amount invoiced on *contract*."""
    total = Decimal(0)
    for inv in invoices:
        if not inv.is_counted:
            continue
        if inv.contract is contract or (contract.id is not None and inv.contract_id == contract.id):
            total += inv.sum
    return total


def _hours_by_day(time_data: Optional[DataFrame], tags: set, units_per_workday: int) -> dict:
    """Calendar hours per date for events tagged with one of *tags*."""
    if time_data is None or time_data.empty:
        return {}
    rows = time_data[time_data["tag"].isin(tags)]
    if rows.empty:
        return {}
    hours = rows.apply(lambda row: event_hours(row, units_per_workday), axis=1)
    return hours.groupby(rows.index.date).sum().to_dict()


def _paced(
    contract: Contract,
    hours_by_day: dict,
    first: datetime.date,
    last: datetime.date,
    budget: Optional[float],
) -> list:
    """(start, end, amount) per week: the expected work the calendar does not already hold.

    Stops once *budget*, the agreed value not yet invoiced or planned, is used up.
    """
    unit_hours = contract.units_per_workday if contract.unit == TimeUnit.day else 1
    pace = contract.expected_units_per_week
    slices = []
    for week in pandas.period_range(first, last, freq="W"):
        start = max(first, week.start_time.date())
        end = min(last, week.end_time.date())
        days = (end - start).days + 1
        scheduled = sum(hours_by_day.get(start + datetime.timedelta(days=d), 0.0) for d in range(days)) / unit_hours
        amount = max(0.0, pace * days / 7 - scheduled) * float(contract.rate)
        if budget is not None:
            amount = min(amount, budget)
            budget -= amount
        if amount > 0:
            slices.append((start, end, amount))
        if budget is not None and budget <= 0:
            break
    return slices


def contracted_revenue(
    projects: List[Project],
    invoices: List[Invoice],
    time_data: Optional[DataFrame],
    until: datetime.date,
    currency: Optional[str] = None,
    today: Optional[datetime.date] = None,
    left_out: Optional[List[str]] = None,
) -> List[ContractedSlice]:
    """Revenue that committed contracts will still bring in beyond what is invoiced or planned.

    A contract counts once one of its projects is Upcoming or Active on the
    project board. What is left of its agreed value — the fixed price, or
    volume × rate — after invoices and after the tracked or scheduled work that
    shows as planned revenue is spread evenly over the rest of its term: until
    the contract's end date, else its projects'. Without an end date it falls
    on today. Once the term has ended, the contract adds nothing: whatever was
    not worked by then will not be.

    A contract with an expected workload follows that pace instead: each week,
    the expected hours the calendar does not already hold, until the end date,
    until the agreed volume runs out, or until *until*. Open-ended contracts
    without a pace have nothing to add to the calendar.

    Amounts are net and converted into *currency* at the current month's rate.
    A contract without a rate is left out, and named in *left_out* if given.
    """
    today = today or datetime.date.today()
    committed = _committed_contracts(projects, today)
    if not committed:
        return []

    # Planned revenue per project, so a contract's planned work is not counted twice.
    planned_by_project: dict = {}
    if time_data is not None and not time_data.empty:
        cal = revenue_from_calendar(
            time_data,
            projects,
            time_data.index.min().date(),
            time_data.index.max().date(),
            invoices=invoices,
            freq="Y",
        )
        if not cal.empty:
            planned_by_project = cal.groupby("project")["revenue"].sum().to_dict()

    slices = []
    for contract, members in committed:
        last = _term_end(contract, members)
        if last and last < today:
            continue
        agreed = contract.agreed_value
        paced = not contract.is_fixed_price and bool(contract.rate) and bool(contract.expected_units_per_week)
        if agreed is None and not paced:
            continue

        budget = None
        if agreed is not None:
            planned = sum(planned_by_project.get(p.title, 0.0) for p in members)
            budget = float(agreed - _invoiced_net(contract, invoices)) - planned
            if budget <= 0:
                continue

        fx = rate(contract.currency, currency, today) if currency and contract.currency else Decimal(1)
        if fx is None:
            if left_out is not None:
                left_out.append(f"Contracted work on {contract.title} ({contract.currency})")
            continue

        first = max(today, contract.start_date)
        if paced:
            hours = _hours_by_day(time_data, {p.tag for p in members}, contract.units_per_workday)
            parts = _paced(contract, hours, first, min(last, until) if last else until, budget)
        else:
            parts = [(first, last if last and last >= first else first, budget)]

        slices.extend(ContractedSlice(contract, start, end, amount * float(fx)) for start, end, amount in parts)
    return slices


def spread(slices: List[ContractedSlice], freq: str, start: datetime.date, end: datetime.date) -> dict:
    """Total of *slices* per *freq* period between *start* and *end*, pro rata by day."""
    totals: dict = {}
    for s in slices:
        lo, hi = max(s.start, start), min(s.end, end)
        if lo > hi:
            continue
        days = (s.end - s.start).days + 1
        for period in pandas.period_range(lo, hi, freq=freq):
            a = max(lo, period.start_time.date())
            b = min(hi, period.end_time.date())
            totals[period] = totals.get(period, 0.0) + s.amount * ((b - a).days + 1) / days
    return totals


def contracted_this_year(
    projects: List[Project],
    invoices: List[Invoice],
    time_data: Optional[DataFrame],
    currency: Optional[str] = None,
    today: Optional[datetime.date] = None,
    left_out: Optional[List[str]] = None,
) -> Decimal:
    """Net revenue committed contracts will still bring in from today to the end of the year.

    The Contracted part of the income every spendable-income figure is estimated on.
    A contract without an exchange rate is left out, and named in *left_out* if given.
    """
    return contracted_total(
        contracted_this_year_by_contract(projects, invoices, time_data, currency=currency, today=today, left_out=left_out)
    )


def contracted_this_year_by_contract(
    projects: List[Project],
    invoices: List[Invoice],
    time_data: Optional[DataFrame],
    currency: Optional[str] = None,
    today: Optional[datetime.date] = None,
    left_out: Optional[List[str]] = None,
) -> List[tuple[Contract, float]]:
    """:func:`contracted_this_year` per contract: (contract, net amount) for each contract that adds to it."""
    today = today or datetime.date.today()
    year_end = datetime.date(today.year, 12, 31)
    slices = contracted_revenue(projects, invoices, time_data, year_end, currency=currency, today=today, left_out=left_out)
    by_contract: dict = {}
    for s in slices:
        contract, amount = by_contract.get(id(s.contract), (s.contract, 0.0))
        by_contract[id(s.contract)] = (contract, amount + sum(spread([s], "Y", today, year_end).values()))
    return list(by_contract.values())


def contracted_total(by_contract: List[tuple[Contract, float]]) -> Decimal:
    """The total of :func:`contracted_this_year_by_contract`, to the cent."""
    return Decimal(str(round(sum(amount for _, amount in by_contract), 2)))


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
        for contract, members in _committed_contracts(projects, today):
            end = _term_end(contract, members)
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


def cash_flow_series(
    invoices: List[Invoice],
    contracts: List[Contract],
    projects: List[Project],
    expenses: List[RecurringExpense],
    time_data: Optional[DataFrame],
    forecast_months: int = 6,
    country: str = "",
    today: Optional[datetime.date] = None,
    prepayments: Optional[List[TaxPrepayment]] = None,
    salary: Optional[SalaryTarget] = None,
) -> dict:
    """Project monthly cash inflows, expense outflows, and cumulative balance.

    Reconciles upcoming cash movements for a forward-looking forecast window:
    - Inflows from sent, unpaid invoices placed in their effective due date bucket
      (overdue invoices map to the current month). A draft is not invoiced yet:
      its tracked time arrives with the planned work.
    - Inflows from planned calendar work shifted forward by contract payment terms
      (past un-invoiced work maps to the current month).
    - Inflows from contracted work (:func:`contracted_revenue`), shifted the same way.
    - Outflows from normalized fixed recurring expenses and rate-based contributions,
      each in the months between its start and end, and from income tax reserves
      at the tax view's effective rate for the year.
      Without tax rules there is no rate: ``tax_included`` is False, and the
      income tax and the contributions charged on taxed income (named in
      ``left_out_with_tax``) are left out, never reserved at zero.
    - Outflows from *prepayments* of income tax still to come, each in full in the
      month it is due. The reserves then only cover the part of the tax year's
      income tax that its prepayments leave open, so no tax is counted twice.
      For a coming year, that is the tax on the income forecast for all of it.
    - Outflows from the *salary* the user set, from next month on: the current
      month leaves out the invoices already paid, which this month's salary is
      paid from. It is paid out of taxed income, so it lowers no tax or contribution.
    - Net flow and running cumulative balance across the forecast window.

    Empty buckets are included so the time axis stays continuous. Amounts
    without an exchange rate are left out, and ``unconverted`` names them.
    """
    if forecast_months <= 0:
        forecast_months = 6

    today = today or datetime.date.today()
    forecast_start = today.replace(day=1)
    currency = primary_currency(country)

    periods = pandas.period_range(start=forecast_start, periods=forecast_months, freq="M")
    current_period = pandas.Period(today, freq="M")
    window_end = periods[-1].end_time.date()
    # What prepayments cover of a year's tax depends on the whole year, however short the window.
    horizon = pandas.period_range(periods[0], f"{window_end.year}-12", freq="M") if prepayments else periods
    horizon_end = horizon[-1].end_time.date()
    left_out: List[str] = []

    buckets = {
        p: {
            "month": p.start_time.date().isoformat(),
            "label": calendar.month_abbr[p.start_time.month],
            "year": p.start_time.year,
            "inflow_invoiced": 0.0,
            "inflow_planned": 0.0,
            "inflow_contracted": 0.0,
            "inflow_total": 0.0,
            "outflow": 0.0,
            "outflow_prepayments": 0.0,  # the part of outflow that is income tax prepayments
            "prepayments_assumed": False,  # whether that part repeats an earlier year's amounts
            "outflow_salary": 0.0,  # the part of outflow that is the user's salary
            "net": 0.0,
            "balance": 0.0,
            "is_current": p == current_period,
        }
        for p in horizon
    }

    # 1. Inflows from sent, unpaid invoices
    for inv in invoices:
        if inv.paid or not inv.is_counted:
            continue
        converted = convert_invoice(inv, currency, left_out)
        if converted is None:
            continue
        # Use net basis: total minus VAT to align with net planned revenue
        net_amount = converted[0] - (converted[1] or Decimal(0))
        amount = float(net_amount)

        due_date = inv.effective_due_date
        if due_date is None:
            delay = inv.contract.term_of_payment if (inv.contract and inv.contract.term_of_payment is not None) else 31
            due_date = (inv.date + datetime.timedelta(days=delay)) if inv.date else today

        if isinstance(due_date, datetime.datetime):
            due_date = due_date.date()

        if due_date < today:
            target_bucket = buckets.get(current_period)
        else:
            inv_period = pandas.Period(due_date, freq="M")
            target_bucket = buckets.get(inv_period)

        if target_bucket is not None:
            target_bucket["inflow_invoiced"] += amount

    # 2. Inflows from planned calendar work shifted by contract payment terms
    if time_data is not None and not time_data.empty:
        contract_map = {c.id: c for c in contracts if c.id is not None}
        min_date = time_data.index.date.min()
        cal_start = min(forecast_start, min_date.replace(day=1))
        cal = monthly_revenue_from_calendar(
            time_data, projects, cal_start, horizon_end, invoices=invoices, currency=currency, left_out=left_out
        )
        if not cal.empty:
            for _, row in cal.iterrows():
                cid = row.get("contract_id")
                contract = contract_map.get(cid)
                payment_delay = contract.term_of_payment if (contract and contract.term_of_payment is not None) else 30
                work_month = row["month"]
                if isinstance(work_month, pandas.Timestamp):
                    work_month_date = work_month.date()
                elif isinstance(work_month, datetime.datetime):
                    work_month_date = work_month.date()
                else:
                    work_month_date = work_month
                work_month_start = work_month_date.replace(day=1)
                work_month_end = (work_month_start + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
                inflow_date = work_month_end + datetime.timedelta(days=payment_delay)
                inflow_period = pandas.Period(inflow_date, freq="M")
                if inflow_date < today or inflow_period < current_period:
                    target_bucket = buckets.get(current_period)
                else:
                    target_bucket = buckets.get(inflow_period)
                if target_bucket is not None:
                    target_bucket["inflow_planned"] += max(0.0, float(row["revenue"]))

    # 3. Inflows from contracted work, paid like planned work: payment terms after its month ends
    for s in contracted_revenue(projects, invoices, time_data, horizon_end, currency=currency, today=today, left_out=left_out):
        payment_delay = s.contract.term_of_payment if s.contract.term_of_payment is not None else 30
        for work_period, amount in spread([s], "M", forecast_start, horizon_end).items():
            inflow_date = work_period.end_time.date() + datetime.timedelta(days=payment_delay)
            target_bucket = buckets.get(max(pandas.Period(inflow_date, freq="M"), current_period))
            if target_bucket is not None:
                target_bucket["inflow_contracted"] += amount

    # 4. Outflows from normalized fixed recurring expenses, dynamic expenses, and tax reserves
    # Precompute inflows, the expenses charged and the taxable profit base per bucket.
    month_data = {}
    for period in horizon:
        row = buckets[period]
        row["inflow_invoiced"] = round(row["inflow_invoiced"], 2)
        row["inflow_planned"] = round(row["inflow_planned"], 2)
        row["inflow_contracted"] = round(row["inflow_contracted"], 2)
        row["inflow_total"] = round(row["inflow_invoiced"] + row["inflow_planned"] + row["inflow_contracted"], 2)

        charged = charged_expenses(expenses, period.start_time.date(), period.end_time.date())
        fixed_lines = _fixed_lines(charged, currency, left_out)
        fixed = _lines_total(fixed_lines)
        fixed_deductible = _lines_total([line for line in fixed_lines if line.tax_deductible])

        month_inflow = Decimal(str(row["inflow_total"]))
        base_profit = max(Decimal(0), month_inflow - fixed_deductible)
        dyn_deductible = _lines_total(_dynamic_lines(charged, base_profit, deductible=True))

        month_tax_base = max(Decimal(0), base_profit - dyn_deductible)
        month_data[period] = (charged, fixed, fixed_deductible, dyn_deductible, month_tax_base)

    # Tax is reserved at the rate the tax view estimates for this year's income.
    # Annualising the window instead would tax a month that collects a backlog
    # of earlier work as if every month brought in as much.
    spending = compute_spendable_income(
        invoices,
        country,
        expenses=expenses,
        currency=currency,
        year=today.year,
        projects=projects,
        time_data=time_data,
        contracted=contracted_this_year(projects, invoices, time_data, currency=currency, today=today),
    )
    no_tax = spending.tax_unavailable_reason
    if no_tax is None:
        effective_tax_rate = spending.income_tax_reserve / spending.tax_base if spending.tax_base > 0 else Decimal(0)
    else:
        # Without tax rules neither the tax nor what is charged on taxed
        # income is known: both are left out, and the result says so.
        effective_tax_rate = Decimal(0)
    month_tax = {p: (data[-1] * effective_tax_rate).quantize(Decimal("0.01")) for p, data in month_data.items()}

    # 5. Outflows from income tax prepayments, in the month each is due. One due before today is paid.
    entered = prepayments or []
    for tax_year in {p.tax_year for p in entered} | set(range(forecast_start.year - 1, window_end.year + 1)):
        for payment in prepayments_for(tax_year, entered, country):
            if not today <= payment.due_date <= window_end:
                continue
            amount = in_currency(payment, currency, left_out)
            if amount:
                row = buckets[pandas.Period(payment.due_date, freq="M")]
                row["outflow_prepayments"] = round(row["outflow_prepayments"] + float(amount), 2)
                row["prepayments_assumed"] = row["prepayments_assumed"] or payment.assumed

    # The part of each year's tax that its prepayments leave open, still to be reserved.
    open_part = {}
    for year in {p.year for p in periods}:
        if year == today.year:
            year_tax = spending.income_tax_reserve or Decimal(0)
        else:
            year_tax = sum((tax for p, tax in month_tax.items() if p.year == year), Decimal(0))
        prepaid = prepaid_total(prepayments_for(year, entered, country), currency, left_out)
        open_part[year] = max(Decimal(0), 1 - prepaid / year_tax) if year_tax else Decimal(1)

    # 6. Net flow with the salary paid, cumulative balance, and summary totals
    monthly_salary = salary_in_currency(salary, currency, today, left_out) or Decimal(0)
    running_balance = 0.0
    rows = []
    previous_year = None

    for period in periods:
        row = buckets[period]
        charged, fixed, fixed_deductible, dyn_deductible, month_tax_base = month_data[period]

        dyn_nondeductible = Decimal(0)
        if no_tax is None:
            post_tax = max(Decimal(0), month_tax_base - month_tax[period] - (fixed - fixed_deductible))
            dyn_nondeductible = _lines_total(_dynamic_lines(charged, post_tax, deductible=False))

        # What the prepayments cover leaves the account on their due dates instead.
        tax_reserve = (month_tax[period] * open_part[period.year]).quantize(Decimal("0.01"))
        total_outflow = fixed + dyn_deductible + tax_reserve + dyn_nondeductible
        if period > current_period:
            row["outflow_salary"] = round(float(monthly_salary), 2)
        row["outflow"] = round(float(total_outflow) + row["outflow_prepayments"] + row["outflow_salary"], 2)

        net = round(row["inflow_total"] - row["outflow"], 2)
        row["net"] = net
        running_balance = round(running_balance + net, 2)
        row["balance"] = running_balance
        row["is_year_start"] = previous_year is not None and row["year"] != previous_year
        previous_year = row["year"]
        rows.append(row)

    charged_on_taxed_income = _dynamic_lines(charged_expenses(expenses, forecast_start, window_end), None, deductible=False)

    total_inflow = round(sum(r["inflow_total"] for r in rows), 2)
    total_outflow = round(sum(r["outflow"] for r in rows), 2)
    net_cash_flow = round(total_inflow - total_outflow, 2)

    return {
        "currency": currency,
        "window_start": forecast_start.isoformat(),
        "window_end": window_end.isoformat(),
        "buckets": rows,
        "total_inflow": total_inflow,
        "total_outflow": total_outflow,
        "net_cash_flow": net_cash_flow,
        "tax_included": no_tax is None,
        "tax_unavailable_reason": no_tax,
        # Charged on taxed income, so left out with the tax.
        "left_out_with_tax": [] if no_tax is None else [line.title for line in charged_on_taxed_income],
        "unconverted": distinct(left_out),
    }
