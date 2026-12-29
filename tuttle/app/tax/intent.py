"""Business logic for the Tax view."""

import datetime
from decimal import Decimal

import sqlmodel
from pydantic import ValidationError

from ...currency import convert, default_currency, primary_currency, validate_currency_code
from ...finance.revenue import contracted_this_year, distinct
from ...finance.spendable_income import compute_spendable_income
from ...finance.tax_prepayments import prepaid_total, prepayments_for
from ...finance.tax_reserves import monthly_vat_breakdown
from ...model import Invoice, Project, RecurringExpense, TaxPrepayment
from ...storage.data_source import SQLModelDataSourceMixin
from ...tax import (
    all_operating_countries,
    get_tax_system,
    has_tax_model,
    prepayment_schedules,
    supported_countries,
)
from ..core.intent_result import IntentResult, fails_with
from ..core.intents import Intent, coerce_dates, validation_error_message
from ..core.operating_country import OperatingCountryMixin
from ..timetracking.data_source import TimeTrackingDataFrameSource


class TaxIntent(OperatingCountryMixin, SQLModelDataSourceMixin, Intent):
    """Gathers tax-related data for the freelance tax planning view."""

    def __init__(self):
        SQLModelDataSourceMixin.__init__(self)
        self._time_data_source = TimeTrackingDataFrameSource()

    def _get_tax_currency(self, country: str) -> str:
        """The currency aggregates are shown in (settings, default: tax system)."""
        return primary_currency(country)

    def _contracted_this_year(self, year, invoices, projects, time_data, currency: str, left_out=None) -> Decimal:
        """Revenue committed contracts will still bring in from today to the end of the year."""
        if year is not None and year != datetime.date.today().year:
            return Decimal(0)
        return contracted_this_year(projects, invoices, time_data, currency=currency, left_out=left_out)

    def _spending(self, year, include_planned: bool, include_contracted: bool, left_out=None):
        """The year's spendable income breakdown, with its country and currency.

        Planned and contracted revenue are forecasts: without *include_planned*
        or *include_contracted* the breakdown leaves them out, and the tax is
        estimated on the rest.
        """
        invoices = self.query(Invoice)
        expenses = self.query(RecurringExpense)
        projects = self.query(Project)
        country = self._get_country()
        currency = self._get_tax_currency(country)
        time_data = self._time_data_source.get_data_frame()
        contracted = (
            self._contracted_this_year(year, invoices, projects, time_data, currency, left_out)
            if include_contracted
            else Decimal(0)
        )
        spending = compute_spendable_income(
            invoices,
            country,
            expenses=expenses,
            currency=currency,
            year=year,
            # Planned revenue comes from the projects' tracked and scheduled time.
            projects=projects if include_planned else None,
            time_data=time_data if include_planned else None,
            contracted=contracted,
            left_out=left_out,
        )
        return spending, country, currency

    @fails_with("Failed to compute spendable income", append_exception=True)
    def get_spendable_income(
        self, year: int | None = None, include_planned: bool = True, include_contracted: bool = True
    ) -> IntentResult:
        """Compute spendable income breakdown."""
        spending, _, currency = self._spending(year, include_planned, include_contracted, left_out=[])
        data = {"spending": spending, "currency": currency}
        return IntentResult(was_intent_successful=True, data=data)

    @fails_with("Failed to compute income tax estimate", append_exception=True)
    def get_income_tax_estimate(
        self, year: int | None = None, include_planned: bool = True, include_contracted: bool = True
    ) -> IntentResult:
        """Get detailed income tax estimate with bracket info.

        Without tax rules for the country and year there is no estimate:
        ``tax_reserve`` is None and ``tax_unavailable_reason`` says why.
        """
        today = datetime.date.today()
        spending, country, currency = self._spending(year, include_planned, include_contracted)

        # tax_base, not taxable_profit: deductible dynamic expenses have already
        # been taken off, and charging them again here would double-count.
        total_income = spending.tax_base
        no_tax = spending.tax_unavailable_reason
        # The same estimate Safe to Spend is computed with, not a second one.
        tax_reserve = spending.income_tax_estimate
        bracket_data = []
        if no_tax is None:
            ref_date = datetime.date(year, 7, 1) if year else today
            bracket_data = self._compute_bracket_data(get_tax_system(country, date=ref_date), total_income)

        prepayments = prepayments_for(year or today.year, self.query(TaxPrepayment), country)
        data = {
            "tax_reserve": tax_reserve,
            # What is prepaid towards this tax over the year; None when nothing is.
            "prepaid": prepaid_total(prepayments, currency) if prepayments else None,
            "income_basis": total_income,
            "received_net": spending.received_net,
            "outstanding_net": spending.outstanding_net,
            "planned_revenue": spending.planned_revenue,
            "contracted_revenue": spending.contracted_revenue,
            "deducted_expenses": spending.business_expenses + spending.dynamic_expenses_deductible,
            "brackets": bracket_data,
            "country": country,
            "country_supported": no_tax is None,
            "tax_unavailable_reason": no_tax,
            "currency": currency,
        }
        return IntentResult(was_intent_successful=True, data=data)

    @fails_with("Failed to load tax prepayments", append_exception=True)
    def get_prepayments(self, year: int | None = None) -> IntentResult:
        """The income tax prepayments of *year*, and of the next year too if *year* is the current one.

        Per tax year: the payments, entered or assumed from an earlier year,
        their total, and the schedules prepayments can follow in the user's
        country, each due date with the amount the tax estimate suggests. The
        coming year has no estimate yet, so this year's stands in for it.
        A year's amounts are in the currency they were entered in, else in the country's.
        """
        today = datetime.date.today()
        year = year or today.year
        entered = self.query(TaxPrepayment)
        spending, country, primary = self._spending(year, include_planned=True, include_contracted=True)
        left_out: list = []
        years = []
        for tax_year in (year, year + 1) if year == today.year else (year,):
            payments = prepayments_for(tax_year, entered, country)
            currency = payments[0].currency if payments else default_currency(country)
            prepaid_total(payments, primary, left_out)  # names what the estimate and the forecast leave out
            estimate = spending.income_tax_reserve
            if estimate is not None:
                estimate = convert(estimate, primary, currency, today)
            years.append(
                {
                    "tax_year": tax_year,
                    "currency": currency,
                    "payments": payments,
                    "assumed": any(p.assumed for p in payments),
                    "total": prepaid_total(payments, currency),
                    "schedules": [
                        {
                            "label": schedule.label,
                            "instalments": [
                                {
                                    "due_date": instalment.due_date,
                                    "share": instalment.share,
                                    "suggested": None if estimate is None else round(estimate * instalment.share, 2),
                                }
                                for instalment in schedule.instalments
                            ],
                        }
                        for schedule in prepayment_schedules(country, tax_year)
                    ],
                }
            )
        data = {"years": years, "unconverted": distinct(left_out)}
        return IntentResult(was_intent_successful=True, data=data)

    @fails_with("Failed to save tax prepayments")
    def save_prepayments(self, tax_year: int, payments: list, currency: str | None = None) -> IntentResult:
        """Replace the prepayments of *tax_year* by *payments*, a list of ``due_date`` and ``amount`` each.

        *currency* is that of the amounts, by default the one of the user's country.
        """
        try:
            currency = validate_currency_code(currency or default_currency(self._get_country()))
            rows = [
                TaxPrepayment.model_validate(
                    coerce_dates({"due_date": p.get("due_date"), "amount": p.get("amount")})
                    | {"tax_year": tax_year, "currency": currency}
                )
                for p in payments
            ]
            for row in rows:
                row.validate_payment()
        except ValidationError as exc:
            return IntentResult(was_intent_successful=False, error_msg=validation_error_message(exc), exception=exc)
        except ValueError as exc:
            return IntentResult(was_intent_successful=False, error_msg=str(exc))
        with self.create_session() as session:
            session.exec(sqlmodel.delete(TaxPrepayment).where(TaxPrepayment.tax_year == tax_year))
            session.add_all(rows)
            session.commit()
        return IntentResult(was_intent_successful=True, data=None)

    @staticmethod
    def _compute_bracket_data(tax_system, income: Decimal) -> list:
        """Build bracket visualization data from the tax system's zone data."""
        zones = tax_system.bracket_info
        income_f = float(income)
        allowance = tax_system.params.basic_allowance
        brackets = []
        prev_end = 0
        for zone in zones:
            up_to = zone["up_to"]
            ztype = zone.get("type")
            if ztype == "zero":
                start = 0
                end = up_to
            elif tax_system.params.formula_type == "german_progressive":
                # §32a zones are bounded by absolute incomes
                start = prev_end
                end = up_to if up_to is not None else start + 100000
            else:
                # Marginal bracket zones: display bracket range offset by allowance
                start = prev_end + allowance if not brackets else prev_end
                end = (up_to + allowance) if up_to is not None else start + 100000
            brackets.append(
                {
                    "label": zone["label"],
                    "start": start,
                    "end": end,
                    "is_current": start <= income_f < (end if up_to is not None else float("inf")),
                }
            )
            prev_end = end
        return brackets

    @fails_with("Failed to get available years", append_exception=True)
    def get_available_years(self) -> IntentResult:
        """Return the current year and every year with issued invoices, descending."""
        invoices = self.query(Invoice)
        years = sorted(
            {inv.revenue_date.year for inv in invoices if inv.is_counted} | {datetime.date.today().year},
            reverse=True,
        )
        return IntentResult(was_intent_successful=True, data=years)

    def supported_countries(self) -> IntentResult:
        """Return list of countries with tax system support."""
        return IntentResult(was_intent_successful=True, data=supported_countries())

    def all_operating_countries(self) -> IntentResult:
        """Return full list of countries for the operating-country dropdown."""
        return IntentResult(was_intent_successful=True, data=all_operating_countries())

    def has_tax_model(self, country: str) -> IntentResult:
        """Check whether a country has a tax data package."""
        return IntentResult(was_intent_successful=True, data=has_tax_model(country))

    @fails_with("Failed to compute monthly VAT", append_exception=True)
    def get_monthly_vat(self, year: int | None = None) -> IntentResult:
        """Get monthly VAT breakdown."""
        invoices = self.query(Invoice)
        country = self._get_country()
        currency = self._get_tax_currency(country)
        left_out: list = []
        months = monthly_vat_breakdown(invoices, year=year, currency=currency, left_out=left_out)
        data = {"months": months, "currency": currency, "unconverted": distinct(left_out)}
        return IntentResult(was_intent_successful=True, data=data)
