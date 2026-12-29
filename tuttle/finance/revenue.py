"""Revenue: what is invoiced, what is planned in the calendar and what the contracts promise."""

import datetime
from decimal import Decimal
from typing import List, NamedTuple, Optional

import pandas
from loguru import logger
from pandas import DataFrame

from ..currency import convert, rate
from ..model import Contract, Invoice, Project, TimeUnit
from ..timetracking import drop_completed, drop_invoiced, event_hours, sum_hours_by_tag


def distinct(items: List[str]) -> List[str]:
    """*items* in their order, each once: a total can meet the same amount twice."""
    return list(dict.fromkeys(items))


def planned_work_label(project: Project) -> str:
    """How a total names a project's planned work it left out for lack of an exchange rate."""
    return f"Planned work on {project.title} ({project.contract.currency})"


def invoice_currency(inv: Invoice) -> Optional[str]:
    """Return the ISO 4217 currency code for an invoice, or None."""
    if inv.contract and inv.contract.currency:
        return inv.contract.currency
    return None


def _revenue_amounts(inv: Invoice) -> tuple[Decimal, Decimal]:
    """The (total, VAT) an invoice adds to revenue, in its own currency.

    A reminder repeats the items of the invoice it chases, so it adds nothing.
    A final invoice states the whole contract price and deducts the deposits,
    which count on their own, so it adds only the remainder.
    """
    if inv.is_reminder:
        return Decimal(0), Decimal(0)
    deducted = inv.deposit_deductions
    total = inv.total - sum((d["gross"] for d in deducted), Decimal(0))
    vat = inv.VAT_total - sum((d["vat"] for d in deducted), Decimal(0))
    return total, vat


def convert_invoice(
    inv: Invoice, currency: Optional[str], left_out: Optional[List[str]] = None
) -> Optional[tuple[Decimal, Decimal]]:
    """The (total, VAT) an invoice adds to revenue, expressed in *currency*.

    Returns ``None`` when the invoice is in another currency and the ECB rate
    for its month cannot be resolved — the caller must leave it out and say so,
    never count it as zero. Then *left_out*, if given, gets a line naming it.
    """
    total, vat = _revenue_amounts(inv)
    inv_currency = invoice_currency(inv)
    if not currency or inv_currency in (currency, None):
        return total, vat

    if vat:
        # The design's third row: place of supply is domestic, so the invoice
        # carries VAT in a foreign currency. Converting it needs rounding rules
        # we deliberately do not have — warn instead of guessing.
        logger.warning(
            "Invoice {} is in {} and carries VAT ({}). VAT on foreign-currency "
            "invoices is not supported; the converted VAT figure is an estimate.",
            inv.number or inv.id,
            inv_currency,
            vat,
        )

    converted_total = convert(total, inv_currency, currency, inv.date)
    converted_vat = convert(vat, inv_currency, currency, inv.date)
    if converted_total is None or converted_vat is None:
        if left_out is not None:
            left_out.append(f"Invoice {inv.number or inv.id} ({inv_currency}, {inv.date:%b %Y})")
        return None
    return converted_total, converted_vat


def compute_planned_revenue(
    projects: List[Project],
    time_data: Optional[DataFrame] = None,
    currency: Optional[str] = None,
    invoices: Optional[List[Invoice]] = None,
    left_out: Optional[List[str]] = None,
    tracked_only: bool = False,
) -> Decimal:
    """Net revenue from this year's calendar work, past and future, not yet invoiced.

    Hours in a timesheet of an issued invoice, or in the billing period of one
    typed in by hand, are left out, and so are completed projects, which are
    invoiced and paid in full. Converts hours to revenue via each project's
    contract rate, and contracts in a foreign currency into *currency* at the
    current month's rate (uninvoiced work has no invoice date to pin a rate
    to). Work without a rate is left out, and named in *left_out* if given.

    With *tracked_only*, only work before today counts: what is ready to invoice.
    """
    by_project = planned_revenue_by_project(projects, time_data, currency, invoices, left_out, tracked_only)
    return sum((amount for _, amount in by_project), Decimal(0)).quantize(Decimal("0.01"))


def planned_revenue_by_project(
    projects: List[Project],
    time_data: Optional[DataFrame] = None,
    currency: Optional[str] = None,
    invoices: Optional[List[Invoice]] = None,
    left_out: Optional[List[str]] = None,
    tracked_only: bool = False,
) -> List[tuple[Project, Decimal]]:
    """:func:`compute_planned_revenue` per project: (project, net revenue) for each project with planned work."""
    if time_data is None or time_data.empty:
        return []

    today = datetime.date.today()
    year_start = datetime.date(today.year, 1, 1)
    year_end = today - datetime.timedelta(days=1) if tracked_only else datetime.date(today.year, 12, 31)

    tag_to_project = {p.tag: p for p in projects if p.tag and p.contract}

    if not tag_to_project:
        return []

    tag_to_workday = {tag: p.contract.units_per_workday for tag, p in tag_to_project.items()}

    idx_dates = time_data.index.date
    mask = (idx_dates >= year_start) & (idx_dates <= year_end)
    planned = drop_invoiced(drop_completed(time_data[mask], projects), invoices or [])
    if planned.empty:
        return []

    planned_by_tag = sum_hours_by_tag(planned, tag_to_workday)

    by_project = []
    for tag, hours in planned_by_tag.items():
        project = tag_to_project.get(tag)
        if not project:
            continue
        contract = project.contract
        if not contract.rate:
            continue
        unit_hours = contract.units_per_workday if contract.unit == TimeUnit.day else 1
        billable_units = Decimal(str(hours)) / Decimal(str(unit_hours))
        revenue = billable_units * contract.rate
        if currency and contract.currency not in (currency, None):
            converted = convert(revenue, contract.currency, currency, today)
            if converted is None:
                if left_out is not None:
                    left_out.append(planned_work_label(project))
                continue
            revenue = converted
        by_project.append((project, revenue))

    return by_project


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


def committed_contracts(projects: List[Project], today: datetime.date) -> list:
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


def term_end(contract: Contract, members: List[Project]) -> Optional[datetime.date]:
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
    committed = committed_contracts(projects, today)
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
        last = term_end(contract, members)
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
