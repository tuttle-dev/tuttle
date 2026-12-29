"""Income tax prepayments: what is paid towards a year's income tax before it is assessed.

The user enters the payments, in Germany from the tax office's notice. When
they are due comes from the tax data (``tax.prepayment_schedules``). They are
payments of the income tax Tuttle already estimates, not a further cost:
they move money in the cash flow, and change neither the estimate nor what is
safe to spend.
"""

import datetime
from decimal import Decimal
from typing import List, NamedTuple, Optional

from ..currency import convert, default_currency
from ..model import TaxPrepayment
from ..tax import PrepaymentInstalment, prepayment_schedules


class Prepayment(NamedTuple):
    """A prepayment the user entered, or one assumed from an earlier year."""

    tax_year: int
    due_date: datetime.date
    amount: Decimal
    currency: str
    assumed: bool = False


def prepayments_for(tax_year: int, entered: List[TaxPrepayment], country: str) -> List[Prepayment]:
    """The prepayments of *tax_year*'s income tax, by due date.

    A year the user entered none for repeats the latest earlier one, since a
    notice applies until the next: its last amount, on the due dates of
    *tax_year*. Those are marked as assumed. Payments in a currency other than
    *country*'s are from before a move, and are not carried on.
    """
    own = [p for p in entered if p.tax_year == tax_year]
    if own:
        payments = [Prepayment(p.tax_year, p.due_date, p.amount, p.currency) for p in own]
        return sorted(payments, key=lambda p: p.due_date)

    earlier = [p for p in entered if p.tax_year < tax_year]
    if not earlier:
        return []
    latest = max(p.tax_year for p in earlier)
    payments = [p for p in earlier if p.tax_year == latest]
    if any(p.currency != default_currency(country) for p in payments):
        return []
    return _repeated(payments, tax_year, country)


def _repeated(payments: List[TaxPrepayment], tax_year: int, country: str) -> List[Prepayment]:
    """The last regular one of *payments* carried on over the due dates of *tax_year*.

    Regular are those in a month the schedule has a due date in, so a one-off
    in between is not repeated. Where the tax can be prepaid in several
    rhythms, the schedule with most of them applies, the shorter one if equal.
    When none is regular, their total is spread over the schedule.
    """
    schedules = prepayment_schedules(country, tax_year)
    if not schedules:
        return []
    matches = [(s.instalments, _regular(payments, s.instalments, tax_year)) for s in schedules]
    instalments, regular = max(matches, key=lambda match: (len(match[1]), -len(match[0])))
    if regular:
        instalment, payment = regular[-1]
        whole = payment.amount / instalment.share
    else:
        whole = sum(p.amount for p in payments) / sum(i.share for i in instalments)
    return [
        Prepayment(
            tax_year,
            i.due_date,
            (whole * i.share).quantize(Decimal("0.01")),
            payments[0].currency,
            assumed=True,
        )
        for i in instalments
    ]


def _regular(
    payments: List[TaxPrepayment], instalments: List[PrepaymentInstalment], tax_year: int
) -> List[tuple[PrepaymentInstalment, TaxPrepayment]]:
    """Each of *instalments*, due for *tax_year*, that was paid in its month, with the payment nearest its day."""
    paid = []
    for instalment in instalments:
        due = instalment.due_date
        in_month = [
            p for p in payments if (p.due_date.year - p.tax_year, p.due_date.month) == (due.year - tax_year, due.month)
        ]
        if in_month:
            paid.append((instalment, min(in_month, key=lambda p: abs(p.due_date.day - due.day))))
    return paid


def in_currency(payment: Prepayment, currency: str, left_out: Optional[List[str]] = None) -> Optional[Decimal]:
    """The amount of *payment* in *currency*, at the rate of its month or, if that is ahead, this month's.

    ``None`` when the rate cannot be resolved; *left_out*, if given, then gets
    a line naming the payment.
    """
    amount = convert(payment.amount, payment.currency, currency, min(payment.due_date, datetime.date.today()))
    if amount is None and left_out is not None:
        left_out.append(f"Tax prepayment {payment.due_date:%b %Y} ({payment.currency})")
    return amount


def prepaid_total(payments: List[Prepayment], currency: str, left_out: Optional[List[str]] = None) -> Decimal:
    """What *payments* add up to in *currency*. Those without an exchange rate are left out, and named in *left_out*."""
    amounts = (in_currency(p, currency, left_out) for p in payments)
    return sum((a for a in amounts if a is not None), Decimal(0))
