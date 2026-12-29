"""Tax reserves: how much of the revenue to set aside for VAT and the estimated income tax."""

import calendar
import datetime
from decimal import Decimal
from typing import List, NamedTuple, Optional

from ..currency import rate as fx_rate
from ..model import Invoice
from ..tax import TaxUnavailable, get_tax_system
from .revenue import convert_invoice


class VATReserve(NamedTuple):
    """VAT collected that must be remitted to the tax authority."""

    vat_collected: Decimal  # total VAT on invoices in the period
    invoice_count: int  # number of invoices considered
    period_start: datetime.date
    period_end: datetime.date


class IncomeTaxReserve(NamedTuple):
    """Estimated income tax reserve based on known income."""

    estimated_annual_tax: Decimal
    solidarity_surcharge: Decimal
    total_annual_reserve: Decimal  # tax + soli
    ytd_reserve: Decimal  # equals total_annual_reserve (no proration)
    effective_rate: Decimal  # total_annual_reserve / income


def compute_vat_reserves(
    invoices: List[Invoice],
    period_start: datetime.date,
    period_end: datetime.date,
    currency: Optional[str] = None,
    left_out: Optional[List[str]] = None,
) -> VATReserve:
    """Sum VAT collected on issued, non-cancelled invoices in the given period.

    Invoices in another currency are converted to *currency* at the ECB monthly
    average. For the supported cases (reverse charge, outside scope) their VAT
    is zero before and after conversion. Reminders collect no VAT of their own,
    and drafts none yet. An invoice without a rate is left out, and named in
    *left_out* if given.
    """
    vat_total = Decimal(0)
    count = 0
    for inv in invoices:
        if not inv.is_counted:
            continue
        if period_start <= inv.revenue_date <= period_end:
            converted = convert_invoice(inv, currency, left_out)
            if converted is None:
                continue
            vat_total += converted[1]
            count += 1
    return VATReserve(
        vat_collected=vat_total,
        invoice_count=count,
        period_start=period_start,
        period_end=period_end,
    )


def compute_income_tax_reserve(
    income: Decimal,
    country: str,
    year: Optional[int] = None,
    currency: Optional[str] = None,
) -> IncomeTaxReserve:
    """Estimate income tax reserve based on total known income.

    *income* is the total expected net income (received + invoiced + planned).
    Tax is computed directly on this amount — no annualization.

    *income* and the returned amounts are in *currency* (default: the tax
    system's). The tariff is written in the tax system's currency, so income
    in another one is converted for it, and the tax back.

    Raises ``NoTaxRules`` when there are no tax rules for *country* in that
    year: a tax of zero would pass for an estimate, so there is none. Raises
    ``TaxUnavailable`` when income in another currency cannot be converted
    for the tariff.
    """
    today = datetime.date.today()
    _zero = IncomeTaxReserve(
        estimated_annual_tax=Decimal(0),
        solidarity_surcharge=Decimal(0),
        total_annual_reserve=Decimal(0),
        ytd_reserve=Decimal(0),
        effective_rate=Decimal(0),
    )

    ref_date = datetime.date(year, 7, 1) if year is not None else today

    tax_system = get_tax_system(country, date=ref_date)

    if income <= 0:
        return _zero

    to_tax_currency = Decimal(1)
    if currency and currency != tax_system.currency:
        to_tax_currency = fx_rate(currency, tax_system.currency, ref_date)
        if to_tax_currency is None:
            raise TaxUnavailable(f"No {currency}/{tax_system.currency} exchange rate for {ref_date:%b %Y}.")

    annual_tax = tax_system.income_tax(income * to_tax_currency) / to_tax_currency
    annual_soli = tax_system.solidarity_surcharge(annual_tax * to_tax_currency) / to_tax_currency
    total_annual = annual_tax + annual_soli
    reserve = total_annual.quantize(Decimal("0.01"))

    effective_rate = total_annual / income

    return IncomeTaxReserve(
        estimated_annual_tax=annual_tax,
        solidarity_surcharge=annual_soli,
        total_annual_reserve=total_annual,
        ytd_reserve=reserve,
        effective_rate=effective_rate.quantize(Decimal("0.0001")),
    )


def monthly_vat_breakdown(
    invoices: List[Invoice],
    year: Optional[int] = None,
    currency: Optional[str] = None,
    left_out: Optional[List[str]] = None,
) -> list:
    """VAT breakdown by month for the given year.

    Returns list of dicts: month, vat_collected, invoice_count, period_start, period_end.
    Invoices without an exchange rate are left out, and named in *left_out* if given.
    """
    if year is None:
        year = datetime.date.today().year

    month_names = [calendar.month_abbr[m] for m in range(1, 13)]
    months = []
    for m in range(1, 13):
        period_start = datetime.date(year, m, 1)
        if m == 12:
            period_end = datetime.date(year, 12, 31)
        else:
            period_end = datetime.date(year, m + 1, 1) - datetime.timedelta(days=1)

        reserve = compute_vat_reserves(invoices, period_start, period_end, currency=currency, left_out=left_out)
        months.append(
            {
                "month": month_names[m - 1],
                "vat_collected": reserve.vat_collected,
                "invoice_count": reserve.invoice_count,
                "period_start": period_start,
                "period_end": period_end,
            }
        )
    return months
