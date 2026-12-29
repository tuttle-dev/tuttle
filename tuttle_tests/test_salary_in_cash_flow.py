"""The salary the user set is an outflow of the cash flow forecast, paid from taxed income."""

import datetime
from decimal import Decimal

import pytest

from tuttle import currency as currency_mod
from tuttle.finance.forecasting import cash_flow_series
from tuttle.model import Cycle, RecurringExpense, SalaryTarget

from .test_tax import _make_invoice

TODAY = datetime.date.today()


def _salary(amount="2500", currency="EUR") -> SalaryTarget:
    """A salary as the user sets it on the Salary page."""
    return SalaryTarget(amount=Decimal(amount), currency=currency)


def _forecast(salary=None, country="Germany", months=6) -> dict:
    """The forecast of a freelancer with one open invoice, rent and a pension paid from taxed income."""
    invoice = _make_invoice(TODAY, [(1, 20000, 0.19)], vat_rate=0.19)
    invoice.sent = True
    expenses = [
        RecurringExpense(title="Rent", amount=Decimal("500"), period=Cycle.monthly, tax_deductible=True),
        RecurringExpense(title="Pension", amount=Decimal(0), rate=Decimal("10"), period=Cycle.monthly),
    ]
    return cash_flow_series([invoice], [], [], expenses, None, forecast_months=months, country=country, salary=salary)


def test_without_a_salary_the_forecast_has_none():
    """An estimate is no decision, so it does not count."""
    assert all(b["outflow_salary"] == 0 for b in _forecast()["buckets"])


def test_a_salary_counts_from_next_month_on():
    """The invoices this month's salary is paid from are not in the forecast."""
    this_month, *later = _forecast(_salary())["buckets"]
    assert this_month["outflow_salary"] == 0
    assert [b["outflow_salary"] for b in later] == [2500] * 5


def test_a_salary_lowers_net_and_balance_and_nothing_else():
    """It is paid from taxed income: the tax reserve and the contributions stay as they are."""
    without, with_salary = _forecast(), _forecast(_salary())
    for months_paid, (before, after) in enumerate(zip(without["buckets"], with_salary["buckets"], strict=True)):
        assert after["inflow_total"] == before["inflow_total"]
        assert after["outflow"] - after["outflow_salary"] == pytest.approx(before["outflow"])
        assert after["net"] == pytest.approx(before["net"] - after["outflow_salary"])
        assert after["balance"] == pytest.approx(before["balance"] - 2500 * months_paid)
    assert with_salary["total_outflow"] == pytest.approx(without["total_outflow"] + 5 * 2500)
    assert with_salary["net_cash_flow"] == pytest.approx(without["net_cash_flow"] - 5 * 2500)


def test_a_salary_counts_without_a_tax_model(monkeypatch):
    """The user decided on it, so it needs no estimate."""
    monkeypatch.setattr(currency_mod, "rate", lambda base, quote, on: Decimal(1))
    forecast = _forecast(_salary(), country="Norway")
    assert not forecast["tax_included"]
    assert forecast["buckets"][1]["outflow_salary"] == 2500


def test_a_salary_in_another_currency_is_converted(monkeypatch):
    """It was set before the app's currency changed."""
    monkeypatch.setattr(currency_mod, "rate", lambda base, quote, on: Decimal("0.5"))
    forecast = _forecast(_salary(currency="USD"))
    assert forecast["currency"] == "EUR"
    assert forecast["buckets"][1]["outflow_salary"] == 1250


def test_a_salary_without_an_exchange_rate_is_left_out_and_named(monkeypatch):
    """Never counted as if it were in the app's currency."""
    monkeypatch.setattr(currency_mod, "rate", lambda base, quote, on: None)
    forecast = _forecast(_salary(currency="USD"))
    assert all(b["outflow_salary"] == 0 for b in forecast["buckets"])
    assert forecast["unconverted"] == ["Salary (USD)"]
