"""What remains of the revenue after taxes and expenses."""

import datetime
from decimal import Decimal
from typing import List, NamedTuple, Optional

from pandas import DataFrame

from ..currency import default_currency, fx_haircut
from ..model import Invoice, Project, RecurringExpense
from ..tax import TaxUnavailable
from .expenses import charged_expenses, dynamic_expense_lines, fixed_expense_lines, lines_total
from .revenue import compute_planned_revenue, convert_invoice, distinct, invoice_currency
from .tax_reserves import IncomeTaxReserve, compute_income_tax_reserve


class SpendableIncome(NamedTuple):
    """What the freelancer can actually spend."""

    gross_revenue_ytd: Decimal  # total invoiced amount of the year (incl. VAT)
    business_expenses: Decimal  # tax-deductible fixed recurring expenses for the year
    net_revenue_ytd: Decimal  # gross minus VAT
    taxable_profit: Decimal  # net_revenue - business_expenses
    vat_reserve: Decimal  # VAT to set aside
    income_tax_reserve: Optional[Decimal]  # estimated income tax + soli; None without tax rules
    spendable: Optional[Decimal]  # post-tax minus non-deductible expenses and FX fee; None without tax rules
    # breakdown by income source
    received_gross: Decimal  # paid invoices, gross
    received_net: Decimal  # paid invoices, net of VAT
    outstanding_gross: Decimal  # sent but unpaid, gross
    outstanding_net: Decimal  # sent but unpaid, net of VAT
    planned_revenue: Decimal  # calendar work this year not yet invoiced (net)
    contracted_revenue: Decimal = Decimal(0)  # committed contract work not yet in the calendar (net)
    conversion_fee: Decimal = Decimal(0)  # FX spread on foreign-currency revenue
    # income-dependent (dynamic) expenses, split by where they land in the waterfall
    dynamic_expenses_deductible: Decimal = Decimal(0)  # charged on the taxable profit
    dynamic_expenses_post_tax: Optional[Decimal] = Decimal(0)  # charged on post-tax money; None without tax rules
    tax_base: Decimal = Decimal(0)  # taxable_profit - dynamic_expenses_deductible
    dynamic_expenses: list = []  # per-expense DynamicExpenseLine, never mutated
    fixed_expenses_post_tax: Decimal = Decimal(0)  # non-deductible fixed expenses for the year
    fixed_expenses: list = []  # per-expense FixedExpenseLine for the year, never mutated
    tax_unavailable_reason: Optional[str] = None  # why there is no tax estimate, e.g. "No tax model for Norway."
    unconverted: list = []  # amounts left out for lack of an exchange rate, one line each; never mutated
    income_tax_estimate: Optional[IncomeTaxReserve] = None  # the estimate behind income_tax_reserve; None without tax rules


def compute_spendable_income(
    invoices: List[Invoice],
    country: str,
    expenses: Optional[List[RecurringExpense]] = None,
    currency: Optional[str] = None,
    year: Optional[int] = None,
    projects: Optional[List[Project]] = None,
    time_data: Optional[DataFrame] = None,
    contracted: Decimal = Decimal(0),
    left_out: Optional[List[str]] = None,
) -> SpendableIncome:
    """Compute spendable income: what's left after VAT, expenses, and income tax.

    This answers the freelancer's core question: "How much of this money is mine?"

    Income basis = the year's received (paid) + outstanding (sent, unpaid)
    invoices + planned (calendar) + contracted (committed contract work until
    December). Drafts are not invoiced yet: their tracked time counts as
    planned. The income spans the whole year, so the recurring expenses do
    too: each counts for every month of the year between its start and end.
    Fixed expenses marked tax deductible (operating costs, insurance, etc.) are
    deducted before estimating income tax, yielding the taxable profit; the
    others are paid out of taxed income.
    Tax is computed on the taxable profit — no annualization.

        Gross Revenue
        − VAT
        = Net Revenue (received + outstanding) + Planned + Contracted
        − Deductible Fixed Expenses
        = Taxable Profit
        − Est. Income Tax
        − Other Fixed Expenses
        = Safe to Spend

    If *projects* and *time_data* are given, planned revenue from this year's
    calendar work that no invoice covers yet is included in the income basis.
    *contracted* is net revenue still expected from committed contracts this
    year, as computed by ``revenue.contracted_revenue``; other years
    ignore it.

    Without tax rules for *country* in the year, the figures up to the tax
    base stay, and the income tax, the expenses charged on taxed income and
    Safe to Spend are None, with ``tax_unavailable_reason`` saying why.

    Amounts without an exchange rate are left out, and ``unconverted`` names
    them. *left_out* lists those the caller already left out, such as in
    *contracted*; it is extended with this function's own.
    """
    today = datetime.date.today()
    # Any year but the current one is over: it has no planned or contracted work.
    other_year = year is not None and year != today.year
    year_start = datetime.date(year or today.year, 1, 1)
    year_end = datetime.date(year or today.year, 12, 31)
    cent = Decimal("0.01")

    currency = currency or default_currency(country)
    left_out = [] if left_out is None else left_out

    received_gross = Decimal(0)
    received_vat = Decimal(0)
    outstanding_gross = Decimal(0)
    outstanding_vat = Decimal(0)
    foreign_net = Decimal(0)  # converted net revenue that must be exchanged

    for inv in invoices:
        if not inv.is_counted:
            continue
        if year_start <= inv.revenue_date <= year_end:
            converted = convert_invoice(inv, currency, left_out)
            if converted is None:
                continue
            gross, vat = converted
            if invoice_currency(inv) not in (currency, None):
                foreign_net += gross - vat
            if inv.paid:
                received_gross += gross
                received_vat += vat
            else:
                outstanding_gross += gross
                outstanding_vat += vat

    received_net = received_gross - received_vat
    outstanding_net = outstanding_gross - outstanding_vat

    planned = Decimal(0)
    if not other_year and projects and time_data is not None:
        planned = compute_planned_revenue(projects, time_data, currency=currency, invoices=invoices, left_out=left_out)
    if other_year:
        contracted = Decimal(0)

    gross_invoiced = received_gross + outstanding_gross
    vat_invoiced = received_vat + outstanding_vat
    net_invoiced = received_net + outstanding_net

    # The income spans the whole year, so do the expenses: each for the months
    # of the year it is charged in, whichever month this is.
    charged = charged_expenses(expenses or [], year_start, year_end)
    fixed_lines = fixed_expense_lines(charged, currency, left_out)
    biz_expenses = lines_total([line for line in fixed_lines if line.tax_deductible])
    fixed_post_tax = lines_total([line for line in fixed_lines if not line.tax_deductible])

    taxable_profit = net_invoiced + planned + contracted - biz_expenses

    # Dynamic expenses are charged on income actually earned, so planned and
    # contracted revenue stay out of their base even though they are taxed:
    # every month is charged on the average month invoiced so far.
    months_invoiced = 12 if other_year else today.month
    earned_monthly = net_invoiced / months_invoiced - biz_expenses / 12

    deductible_lines = dynamic_expense_lines(charged, earned_monthly, deductible=True)
    dyn_deductible = lines_total(deductible_lines)

    # Deductible provisions (health insurance, Rürup) shrink the income the tax
    # is assessed on; the rest is paid out of money that was already taxed.
    tax_base = taxable_profit - dyn_deductible

    # The bank/Wise spread never reduces taxable revenue — only what lands in
    # the account, so it is subtracted after the tax reserve, not before.
    conversion_fee = (foreign_net * fx_haircut() / 100).quantize(cent)

    try:
        tax_reserve = compute_income_tax_reserve(tax_base, country, year=year, currency=currency)
    except TaxUnavailable as e:
        # Without tax rules nothing after the tax is known: no tax, no Safe to
        # Spend, and no expense charged on taxed income.
        no_tax = str(e)
        tax_reserve = income_tax = dyn_post_tax = spendable = None
        post_tax_lines = dynamic_expense_lines(charged, None, deductible=False)
    else:
        no_tax = None
        income_tax = tax_reserve.ytd_reserve
        post_tax = tax_base - income_tax - fixed_post_tax

        # Post-tax dynamic expenses are charged on earned income too: planned
        # revenue, and its share of the tax, stay out of their base. The earned
        # month bears its part of the year's tax.
        earned_base = earned_monthly - dyn_deductible / 12
        earned_tax = income_tax * max(earned_base, Decimal(0)) / tax_base if tax_base > 0 else Decimal(0)
        post_tax_lines = dynamic_expense_lines(charged, earned_base - earned_tax - fixed_post_tax / 12, deductible=False)
        dyn_post_tax = lines_total(post_tax_lines)
        spendable = post_tax - dyn_post_tax - conversion_fee

    return SpendableIncome(
        gross_revenue_ytd=gross_invoiced,
        business_expenses=biz_expenses,
        net_revenue_ytd=net_invoiced,
        taxable_profit=taxable_profit,
        vat_reserve=vat_invoiced,
        income_tax_reserve=income_tax,
        spendable=spendable,
        received_gross=received_gross,
        received_net=received_net,
        outstanding_gross=outstanding_gross,
        outstanding_net=outstanding_net,
        planned_revenue=planned,
        contracted_revenue=contracted,
        conversion_fee=conversion_fee,
        dynamic_expenses_deductible=dyn_deductible,
        dynamic_expenses_post_tax=dyn_post_tax,
        tax_base=tax_base,
        dynamic_expenses=deductible_lines + post_tax_lines,
        fixed_expenses_post_tax=fixed_post_tax,
        fixed_expenses=fixed_lines,
        tax_unavailable_reason=no_tax,
        unconverted=distinct(left_out),
        income_tax_estimate=tax_reserve,
    )
