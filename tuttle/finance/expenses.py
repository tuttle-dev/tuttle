"""Recurring expenses, resolved to amounts for a period."""

import datetime
from decimal import Decimal
from typing import List, NamedTuple, Optional

from ..currency import convert
from ..model import Cycle, RecurringExpense


class DynamicExpenseLine(NamedTuple):
    """One income-dependent expense, resolved to an amount for the period."""

    title: str
    rate: Decimal  # percentage of the income it is charged on
    amount: Optional[Decimal]  # None when charged on taxed income and the tax is unknown
    tax_deductible: bool


class FixedExpenseLine(NamedTuple):
    """One fixed recurring expense, resolved to an amount for the period."""

    title: str
    amount: Decimal
    tax_deductible: bool


# How many months one period spans.
PERIOD_TO_MONTHS = {
    Cycle.monthly: Decimal(1),
    Cycle.quarterly: Decimal(3),
    Cycle.yearly: Decimal(12),
    Cycle.weekly: Decimal(12) / 52,
    Cycle.daily: Decimal(12) / 365,
    Cycle.hourly: Decimal(1) / 160,  # rough ~160 work-hours/month
}


def dynamic_monthly(expense: RecurringExpense, monthly_income: Decimal) -> Decimal:
    """Monthly amount of a dynamic expense, charged on a bounded income base.

    The bounds work like a Beitragsbemessungsgrundlage: they clamp the *income*
    the rate is charged on, not the resulting contribution. A ceiling of 70,000
    a year means income above that is free of the contribution, so the expense
    tops out at 70,000 × rate — and a floor is a minimum assumed income, which
    is what keeps a contribution owed in a loss-making year.

    The bounds are entered on the basis the expense's ``period`` names, so they
    are divided down to a monthly figure first. Clamping monthly is the same as
    clamping the year and dividing, and it keeps a part-year view pro-rata.
    """
    divisor = PERIOD_TO_MONTHS.get(expense.period, Decimal(1))
    base = monthly_income
    if expense.min_base is not None:
        base = max(base, expense.min_base / divisor)
    if expense.max_base is not None:
        base = min(base, expense.max_base / divisor)
    return max(base * expense.rate / 100, Decimal(0)).quantize(Decimal("0.01"))


class ChargedExpense(NamedTuple):
    """A recurring expense and how many months of it to count."""

    expense: RecurringExpense
    months: Decimal


def charged_expenses(expenses: List[RecurringExpense], start: datetime.date, end: datetime.date) -> List[ChargedExpense]:
    """The expenses charged between *start* and *end*, each for the months of that time it runs."""
    charged = (ChargedExpense(e, e.months_active(start, end)) for e in expenses)
    return [c for c in charged if c.months > 0]


def dynamic_expense_lines(
    charged: List[ChargedExpense],
    monthly_income: Optional[Decimal],
    deductible: bool,
) -> List[DynamicExpenseLine]:
    """Amount of each dynamic expense matching *deductible*, over its months.

    An unknown *monthly_income* (taxed income without tax rules) leaves the
    amounts unknown too.
    """
    return [
        DynamicExpenseLine(
            title=e.title,
            rate=e.rate,
            amount=None if monthly_income is None else _over(dynamic_monthly(e, monthly_income), months),
            tax_deductible=bool(e.tax_deductible),
        )
        for e, months in charged
        if e.rate is not None and bool(e.tax_deductible) is deductible
    ]


def fixed_expense_lines(
    charged: List[ChargedExpense], currency: Optional[str] = None, left_out: Optional[List[str]] = None
) -> List[FixedExpenseLine]:
    """Amount of each fixed expense in *currency*, over its months.

    An expense whose exchange rate cannot be resolved is left out, as an
    invoice is, and named in *left_out* if given.
    """
    fixed = ((e, _normalize_to_monthly(e, currency, left_out), months) for e, months in charged if e.rate is None)
    return [
        FixedExpenseLine(e.title, _over(monthly, months), bool(e.tax_deductible))
        for e, monthly, months in fixed
        if monthly is not None
    ]


def _over(monthly: Decimal, months: Decimal) -> Decimal:
    """*months* times a *monthly* amount, to the cent."""
    return (monthly * months).quantize(Decimal("0.01"))


def lines_total(lines: List[DynamicExpenseLine] | List[FixedExpenseLine]) -> Decimal:
    return sum((line.amount for line in lines), Decimal(0))


def _normalize_to_monthly(
    expense: RecurringExpense, currency: Optional[str] = None, left_out: Optional[List[str]] = None
) -> Optional[Decimal]:
    """A recurring expense's monthly equivalent, in *currency* at this month's rate.

    Returns ``None`` when the expense is in another currency and the rate
    cannot be resolved; *left_out*, if given, then gets a line naming it.
    """
    monthly = expense.amount / PERIOD_TO_MONTHS.get(expense.period, Decimal(1))
    if currency and expense.currency not in (currency, None):
        monthly = convert(monthly, expense.currency, currency, datetime.date.today())
        if monthly is None:
            if left_out is not None:
                left_out.append(f"Expense {expense.title} ({expense.currency})")
            return None
    return monthly.quantize(Decimal("0.01"))
