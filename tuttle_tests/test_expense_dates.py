"""A recurring expense counts from its start date to its end date, both optional."""

import datetime
from decimal import Decimal

import pytest

from tuttle.finance.cash_flow import cash_flow_series
from tuttle.finance.salary import compute_effective_salary
from tuttle.finance.spendable_income import compute_spendable_income
from tuttle.model import Cycle, RecurringExpense

from .test_tax import _make_invoice

TODAY = datetime.date.today()
LAST_YEAR = TODAY.year - 1
YESTERDAY = TODAY - datetime.timedelta(days=1)
TOMORROW = TODAY + datetime.timedelta(days=1)


def _rent(title="Rent", amount="1000", start=None, end=None, **kwargs):
    values = {"period": Cycle.monthly, "tax_deductible": True, "currency": "EUR"} | kwargs
    return RecurringExpense(title=title, amount=Decimal(amount), start_date=start, end_date=end, **values)


def _months_of_2026(**dates) -> Decimal:
    return _rent(**dates).months_active(datetime.date(2026, 1, 1), datetime.date(2026, 12, 31))


@pytest.mark.parametrize(
    "start, end, months",
    [
        (None, None, 12),
        (datetime.date(2026, 7, 1), None, 6),
        (None, datetime.date(2026, 3, 31), 3),
        (datetime.date(2026, 4, 16), datetime.date(2026, 5, 31), Decimal("1.5")),
        (datetime.date(2026, 6, 10), datetime.date(2026, 6, 12), Decimal("0.1")),
        (datetime.date(2020, 1, 1), datetime.date(2030, 1, 1), 12),
        (datetime.date(2027, 1, 1), None, 0),
        (None, datetime.date(2025, 12, 31), 0),
    ],
)
def test_months_active_counts_part_months_by_day(start, end, months):
    assert _months_of_2026(start=start, end=end) == pytest.approx(Decimal(months))


def test_an_expense_and_its_replacement_add_up_to_the_whole_year():
    before = _months_of_2026(end=datetime.date(2026, 3, 14))
    after = _months_of_2026(start=datetime.date(2026, 3, 15))
    assert before + after == pytest.approx(Decimal(12))


def test_status_includes_the_first_and_the_last_day():
    assert _rent(start=TODAY, end=TODAY).status == "Active"
    assert _rent().status == "Active"
    assert _rent(start=TOMORROW).status == "Upcoming"
    assert _rent(end=YESTERDAY).status == "Ended"


def test_the_year_counts_each_fixed_expense_for_its_own_months():
    expenses = [
        _rent("New office", start=datetime.date(LAST_YEAR, 7, 1)),
        _rent("Old office", amount="600", end=datetime.date(LAST_YEAR, 6, 30)),
        _rent("Pension", amount="1200", end=datetime.date(LAST_YEAR, 9, 30), period=Cycle.yearly, tax_deductible=False),
        _rent("Not yet", start=datetime.date(LAST_YEAR + 1, 1, 1)),
        _rent("No longer", end=datetime.date(LAST_YEAR - 1, 12, 31)),
    ]
    spending = compute_spendable_income([], "Germany", expenses=expenses, currency="EUR", year=LAST_YEAR)
    assert {line.title: line.amount for line in spending.fixed_expenses} == {
        "New office": 6000,
        "Old office": 3600,
        "Pension": 900,
    }
    assert spending.business_expenses == 9600
    assert spending.fixed_expenses_post_tax == 900


def test_the_year_counts_a_share_of_income_for_its_own_months():
    """Half a year of 10% costs half of what a whole year does, on the same income."""
    invoice = _make_invoice(datetime.date(LAST_YEAR, 6, 1), [(1, 120000, 0.19)])

    def spending(**dates):
        health = _rent("Health", amount="0", rate=Decimal("10"), **dates)
        return compute_spendable_income([invoice], "Germany", expenses=[health], currency="EUR", year=LAST_YEAR)

    assert spending().dynamic_expenses_deductible == 12000
    half = spending(end=datetime.date(LAST_YEAR, 6, 30))
    assert half.dynamic_expenses_deductible == 6000
    assert half.dynamic_expenses[0].amount == 6000
    assert spending(end=datetime.date(LAST_YEAR - 1, 12, 31)).dynamic_expenses == []


def test_the_salary_counts_only_what_is_charged_today():
    share = {"amount": "0", "rate": Decimal("10")}
    expenses = [
        _rent("Current"),
        _rent("Ended", end=YESTERDAY),
        _rent("Upcoming", start=TOMORROW),
        _rent("Ended share", end=YESTERDAY, **share),
        _rent("Current share", start=TODAY, **share),
    ]
    salary = compute_effective_salary([_make_invoice(TODAY, [(1, 10000, 0.19)])], expenses, "Germany")
    assert salary.monthly_expenses == 1000
    assert [line.title for line in salary.dynamic_expenses] == ["Current share"]


def test_the_cash_flow_charges_an_expense_only_in_its_own_months():
    expenses = [
        _rent("Old office", end=datetime.date(2026, 11, 30)),
        _rent("New office", amount="1500", start=datetime.date(2026, 12, 16)),
    ]
    cash = cash_flow_series([], [], [], expenses, None, forecast_months=4, country="Germany", today=datetime.date(2026, 10, 5))
    assert [bucket["outflow"] for bucket in cash["buckets"]] == [1000, 1000, 774.19, 1500]


def test_an_ended_expense_without_an_exchange_rate_is_not_reported_missing(monkeypatch):
    monkeypatch.setattr("tuttle.finance.expenses.convert", lambda *args: None)
    dollars = {"currency": "USD", "end": YESTERDAY.replace(year=TODAY.year - 2, day=1)}
    expenses = [_rent("Old software", **dollars), _rent("Software", currency="USD")]
    invoice = _make_invoice(TODAY, [(1, 10000, 0.19)])

    missing = ["Expense Software (USD)"]
    assert compute_spendable_income([invoice], "Germany", expenses=expenses, currency="EUR").unconverted == missing
    assert compute_effective_salary([invoice], expenses, "Germany", currency="EUR").unconverted == missing
    assert cash_flow_series([], [], [], expenses, None, country="Germany")["unconverted"] == missing
