"""The cash flow of the coming months: revenue, expenses, taxes and salary."""

import calendar
import datetime
from decimal import Decimal
from typing import List, Optional

import pandas
from pandas import DataFrame

from ..currency import primary_currency
from ..model import Contract, Invoice, Project, RecurringExpense, SalaryTarget, TaxPrepayment
from .expenses import charged_expenses, dynamic_expense_lines, fixed_expense_lines, lines_total
from .revenue import contracted_revenue, contracted_this_year, convert_invoice, distinct, monthly_revenue_from_calendar, spread
from .salary import salary_in_currency
from .spendable_income import compute_spendable_income
from .tax_prepayments import in_currency, prepaid_total, prepayments_for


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
        fixed_lines = fixed_expense_lines(charged, currency, left_out)
        fixed = lines_total(fixed_lines)
        fixed_deductible = lines_total([line for line in fixed_lines if line.tax_deductible])

        month_inflow = Decimal(str(row["inflow_total"]))
        base_profit = max(Decimal(0), month_inflow - fixed_deductible)
        dyn_deductible = lines_total(dynamic_expense_lines(charged, base_profit, deductible=True))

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
            dyn_nondeductible = lines_total(dynamic_expense_lines(charged, post_tax, deductible=False))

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

    charged_on_taxed_income = dynamic_expense_lines(
        charged_expenses(expenses, forecast_start, window_end), None, deductible=False
    )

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
