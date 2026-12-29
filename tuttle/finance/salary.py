"""The salary the revenue supports, compared with the target."""

import datetime
from decimal import Decimal
from typing import List, NamedTuple, Optional

from ..currency import convert, default_currency, fx_haircut
from ..model import Invoice, RecurringExpense, SalaryTarget
from ..tax import TaxUnavailable
from .expenses import ChargedExpense, DynamicExpenseLine, dynamic_expense_lines, fixed_expense_lines, lines_total
from .revenue import convert_invoice, distinct, invoice_currency
from .tax_reserves import compute_income_tax_reserve


class EffectiveSalary(NamedTuple):
    """The freelancer's safe-to-spend monthly salary, expressed as a range.

    conservative_monthly — floor: based only on revenue already received (paid invoices)
    optimistic_monthly   — ceiling: includes outstanding (unpaid, non-cancelled) invoices

    The remaining fields break down the optimistic figure, so that
    gross − VAT − tax − fixed − dynamic − conversion fee = optimistic_monthly:

    gross_monthly        — monthly gross revenue (incl. VAT)
    vat_reserve_monthly        — VAT to remit per month
    income_tax_reserve_monthly — income-tax reserve per month
    monthly_expenses     — normalized total of the fixed recurring expenses charged today
    dynamic_expenses     — income-dependent expenses (health, pension), one line each
    conversion_fee_monthly — bank spread on foreign-currency revenue per month
    currency             — ISO 4217 currency code
    period_start, period_end — the months the averages are taken over
    tax_unavailable_reason — why income tax cannot be estimated; the salaries,
        the income tax and the expenses charged on taxed income are then None
    unconverted          — amounts left out for lack of an exchange rate, one line each
    """

    conservative_monthly: Optional[Decimal]
    optimistic_monthly: Optional[Decimal]
    monthly_expenses: Decimal
    income_tax_reserve_monthly: Optional[Decimal]
    vat_reserve_monthly: Decimal
    currency: str
    dynamic_expenses: list = []  # per-expense DynamicExpenseLine, never mutated
    gross_monthly: Decimal = Decimal(0)
    conversion_fee_monthly: Decimal = Decimal(0)
    period_start: Optional[datetime.date] = None
    period_end: Optional[datetime.date] = None
    tax_unavailable_reason: Optional[str] = None
    unconverted: list = []  # never mutated


class _Revenue(NamedTuple):
    """Year-to-date revenue of one scenario, in the aggregate currency."""

    gross: Decimal = Decimal(0)
    vat: Decimal = Decimal(0)
    foreign_net: Decimal = Decimal(0)  # net revenue that must be exchanged

    def __add__(self, other: "_Revenue") -> "_Revenue":
        return _Revenue(self.gross + other.gross, self.vat + other.vat, self.foreign_net + other.foreign_net)


class _SalaryScenario(NamedTuple):
    salary: Optional[Decimal]
    gross: Decimal
    vat: Decimal
    income_tax: Optional[Decimal]
    conversion_fee: Decimal
    dynamic_lines: List[DynamicExpenseLine]
    no_tax: Optional[str] = None


def compute_effective_salary(
    invoices: List[Invoice],
    expenses: List[RecurringExpense],
    country: str,
    currency: Optional[str] = None,
) -> EffectiveSalary:
    """Compute the freelancer's effective monthly salary range.

    The *conservative* figure uses only paid invoices (certain, received revenue).
    The *optimistic* figure adds outstanding (sent but unpaid) invoices.
    Both average the invoices of the last 12 complete months, or of the months
    since the first invoice, and reduce that by VAT, the income-tax reserve,
    the fixed and dynamic recurring expenses, and the bank spread on
    foreign-currency revenue. The expenses are those charged today: what has
    ended, or starts later, does not lower what can be paid out now.

    The month in progress is left out: most of its invoices are not written
    yet, so counting it would lower the average every time a month begins.

    Without tax rules for *country* there is no salary figure: see
    ``EffectiveSalary.tax_unavailable_reason``.
    """
    today = datetime.date.today()
    this_month = today.replace(day=1)
    cent = Decimal("0.01")

    currency = currency or default_currency(country)

    # An invoice that does not count is neither revenue nor where the history starts.
    invoices = [inv for inv in invoices if inv.is_counted]
    first = min((inv.revenue_date for inv in invoices if inv.revenue_date <= today), default=None)
    if first is None or first >= this_month:
        # Nothing invoiced before this month: the month so far is all there is.
        period_start, period_end, months = this_month, today, 1
    else:
        period_start = max(this_month.replace(year=this_month.year - 1), first.replace(day=1))
        period_end = this_month - datetime.timedelta(days=1)
        months = (period_end.year - period_start.year) * 12 + period_end.month - period_start.month + 1

    left_out: List[str] = []
    paid = _Revenue()
    outstanding = _Revenue()
    for inv in invoices:
        if not period_start <= inv.revenue_date <= period_end:
            continue
        converted = convert_invoice(inv, currency, left_out)
        if converted is None:
            continue
        gross, vat = converted
        foreign = gross - vat if invoice_currency(inv) not in (currency, None) else Decimal(0)
        revenue = _Revenue(gross, vat, foreign)
        if inv.paid:
            paid += revenue
        else:
            outstanding += revenue

    charged = [ChargedExpense(e, Decimal(1)) for e in expenses if e.status_on(today) == "Active"]
    fixed_lines = fixed_expense_lines(charged, currency, left_out)
    monthly_exp = lines_total(fixed_lines)
    monthly_exp_deductible = lines_total([line for line in fixed_lines if line.tax_deductible])
    fx_spread = fx_haircut()

    def scenario(revenue: _Revenue) -> _SalaryScenario:
        """The monthly salary waterfall for a year-to-date revenue basis."""
        gross = (revenue.gross / months).quantize(cent)
        vat = (revenue.vat / months).quantize(cent)
        profit = gross - vat - monthly_exp_deductible
        deductible_lines = dynamic_expense_lines(charged, profit, deductible=True)
        tax_base = profit - lines_total(deductible_lines)
        # The bank spread never reduces taxable revenue, only what lands in the account.
        conversion_fee = (revenue.foreign_net / months * fx_spread / 100).quantize(cent)
        try:
            # Tax a year of this monthly profit: progressive tax on the year-to-date
            # sum would treat a few months of income as a whole year's.
            yearly_tax = compute_income_tax_reserve(tax_base * 12, country, currency=currency).ytd_reserve
        except TaxUnavailable as e:
            # Without a tax estimate there is no salary, and nothing charged on taxed income.
            unknown_lines = dynamic_expense_lines(charged, None, deductible=False)
            return _SalaryScenario(None, gross, vat, None, conversion_fee, deductible_lines + unknown_lines, str(e))
        income_tax = (yearly_tax / 12).quantize(cent)
        post_tax = tax_base - income_tax - (monthly_exp - monthly_exp_deductible)
        post_tax_lines = dynamic_expense_lines(charged, post_tax, deductible=False)
        salary = post_tax - lines_total(post_tax_lines) - conversion_fee
        return _SalaryScenario(salary, gross, vat, income_tax, conversion_fee, deductible_lines + post_tax_lines)

    conservative = scenario(paid)
    optimistic = scenario(paid + outstanding)

    return EffectiveSalary(
        conservative_monthly=conservative.salary,
        optimistic_monthly=optimistic.salary,
        monthly_expenses=monthly_exp,
        income_tax_reserve_monthly=optimistic.income_tax,
        vat_reserve_monthly=optimistic.vat,
        currency=currency,
        dynamic_expenses=optimistic.dynamic_lines,
        gross_monthly=optimistic.gross,
        conversion_fee_monthly=optimistic.conversion_fee,
        period_start=period_start,
        period_end=period_end,
        tax_unavailable_reason=optimistic.no_tax,
        unconverted=distinct(left_out),
    )


def salary_in_currency(
    target: Optional[SalaryTarget], currency: str, on: datetime.date, left_out: Optional[List[str]] = None
) -> Optional[Decimal]:
    """The monthly salary the user set, in *currency* at the rate for the month of *on*.

    ``None`` when none is set, or when the rate cannot be resolved; *left_out*,
    if given, then gets a line naming it.
    """
    if target is None:
        return None
    amount = convert(target.amount, target.currency, currency, on)
    if amount is None and left_out is not None:
        left_out.append(f"Salary ({target.currency})")
    return amount
