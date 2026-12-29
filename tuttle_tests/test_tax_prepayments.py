"""Income tax prepayments leave the account when they are due, and are never a tax on top of the estimated one."""

import datetime
from decimal import Decimal

import pytest

from tuttle import tax
from tuttle.finance.cash_flow import cash_flow_series
from tuttle.finance.spendable_income import compute_spendable_income
from tuttle.finance.tax_prepayments import prepaid_total, prepayments_for
from tuttle.model import (
    Address,
    Client,
    Contract,
    Cycle,
    Invoice,
    InvoiceItem,
    Project,
    RecurringExpense,
    TaxPrepayment,
    TimeUnit,
)
from tuttle.tax import PrepaymentInstalment, PrepaymentSchedule, prepayment_schedules, supported_countries

NEW_YEAR = datetime.date(2026, 1, 1)


def _day(text: str) -> datetime.date:
    """A date from its ISO form."""
    return datetime.date.fromisoformat(text)


def _payments(tax_year: int, currency: str = "EUR", **amounts) -> list:
    """Prepayments for *tax_year* from ``d0310="2500"``: 10 March of that year. ``n0115`` is in the year after."""
    return [
        TaxPrepayment(
            tax_year=tax_year,
            due_date=datetime.date(tax_year + (key[0] == "n"), int(key[1:3]), int(key[3:5])),
            amount=Decimal(amount),
            currency=currency,
        )
        for key, amount in amounts.items()
    ]


def _notice(tax_year: int, amount: str) -> list:
    """A German notice: *amount* on each of the four due dates."""
    return _payments(tax_year, d0310=amount, d0610=amount, d0910=amount, d1210=amount)


def _invoices(net: str = "8000", year: int = 2026, months=range(1, 13)) -> list:
    """An unpaid invoice of *net* in each of *months* of *year*, due on the 15th."""
    client = Client(
        name="Central Services",
        address=Address(street="Main Street", number="42", postal_code="55555", city="Metro", country="Germany"),
    )
    contract = Contract(
        title="Heating",
        client=client,
        start_date=NEW_YEAR,
        rate=Decimal("100"),
        currency="EUR",
        unit=TimeUnit.hour,
        units_per_workday=8,
        term_of_payment=14,
        billing_cycle=Cycle.monthly,
    )
    project = Project(title="Boiler", tag="#boiler", description="", start_date=NEW_YEAR, contract=contract)
    invoices = []
    for month in months:
        inv = Invoice(number=str(month), date=datetime.date(year, month, 1), contract=contract, project=project, sent=True)
        InvoiceItem(
            invoice=inv, quantity=1, unit="flat", unit_price=Decimal(net), VAT_rate=Decimal("0.19"), description="Work"
        )
        invoices.append(inv)
    return invoices


def _forecast(prepayments=(), today=NEW_YEAR, months=12, country="Germany", expenses=(), invoices=None) -> dict:
    """The cash flow of 2026's invoices with *prepayments*."""
    invoices = _invoices() if invoices is None else invoices
    return cash_flow_series(
        invoices, [], [], list(expenses), None, months, country=country, today=today, prepayments=list(prepayments)
    )


def _prepaid_by_month(cash: dict) -> dict:
    """Month to prepayments due in it, for the months that have any."""
    return {b["month"][:7]: b["outflow_prepayments"] for b in cash["buckets"] if b["outflow_prepayments"]}


# ── Tax data ──────────────────────────────────────────────────


@pytest.mark.parametrize("country", supported_countries())
@pytest.mark.parametrize("year", [2026, 2027])
def test_every_country_says_when_income_tax_is_prepaid(country, year):
    """Dates are in order, start in the tax year, and cover at most the year's tax."""
    schedules = prepayment_schedules(country, year)
    assert schedules
    assert len({s.label for s in schedules}) == len(schedules)
    for schedule in schedules:
        dates = [i.due_date for i in schedule.instalments]
        assert dates == sorted(set(dates))
        assert dates[0].year == year and dates[-1].year <= year + 1
        assert all(i.share > 0 for i in schedule.instalments)
        assert sum(i.share for i in schedule.instalments) <= Decimal("1.0000001")


def test_the_last_us_instalment_is_due_in_the_year_after_the_tax_year():
    """15 January belongs to the tax year before."""
    (quarterly,) = prepayment_schedules("United States", 2026)
    assert [i.due_date for i in quarterly.instalments] == [
        _day("2026-04-15"),
        _day("2026-06-15"),
        _day("2026-09-15"),
        _day("2027-01-15"),
    ]


def test_a_year_without_tax_data_keeps_the_latest_due_dates():
    """Due dates stay the same for years, so those of the last known year still hold."""
    latest = max(tax.available_years("Germany"))
    (schedule,) = prepayment_schedules("Germany", latest + 3)
    assert schedule == PrepaymentSchedule(
        "Quarterly",
        [PrepaymentInstalment(datetime.date(latest + 3, month, 10), Decimal("0.25")) for month in (3, 6, 9, 12)],
    )


def test_a_country_without_a_tax_model_has_no_due_dates():
    """Neither a country Tuttle has no tax data for, nor none at all."""
    assert prepayment_schedules("Norway", 2026) == []
    assert prepayment_schedules("", 2026) == []


# ── Which prepayments a year has ──────────────────────────────


def test_a_year_without_a_notice_repeats_the_last_amount_as_assumed():
    """A notice that raised the amount in summer applies to all of the next year."""
    raised_in_summer = _payments(2026, d0310="2400", d0610="2400", d0910="3000", d1210="3000")
    assumed = prepayments_for(2027, raised_in_summer, "Germany")
    assert [(p.due_date.isoformat(), p.amount, p.assumed) for p in assumed] == [
        ("2027-03-10", 3000, True),
        ("2027-06-10", 3000, True),
        ("2027-09-10", 3000, True),
        ("2027-12-10", 3000, True),
    ]


def test_a_notice_replaces_what_was_assumed_and_never_reaches_back():
    """Entered amounts win over assumed ones, and say nothing about earlier years."""
    entered = _notice(2027, "1000")
    assert not any(p.assumed for p in prepayments_for(2027, _notice(2026, "3000") + entered, "Germany"))
    assert prepayments_for(2026, entered, "Germany") == []


def test_a_notice_of_zero_ends_the_prepayments():
    """Zero is an amount to carry on, not a missing one."""
    entered = _notice(2026, "3000") + _notice(2027, "0")
    assert prepaid_total(prepayments_for(2028, entered, "Germany"), "EUR") == 0


@pytest.mark.parametrize("day", ["01", "15", "17"])
def test_the_rhythm_carries_on_too(day):
    """Monthly stays monthly, also when the payments were not made on the very day they are due."""
    quarterly = _payments(2026, **{f"d{month:02d}{day}": "900" for month in (2, 5, 8, 11)})
    monthly = _payments(2026, **{f"d{month:02d}{day}": "300" for month in range(1, 13)})
    assert [p.amount for p in prepayments_for(2027, quarterly, "France")] == [900] * 4
    assert [p.amount for p in prepayments_for(2027, monthly, "France")] == [300] * 12


@pytest.mark.parametrize("one_off", [{"n0515": "8000"}, {"d1228": "300"}, {"d0701": "50"}])
def test_a_one_off_payment_is_not_carried_on(one_off):
    """An extra payment, after the year or between the due dates, does not become next year's amount."""
    entered = _notice(2026, "2500") + _payments(2026, **one_off)
    assert [p.amount for p in prepayments_for(2027, entered, "Germany")] == [2500] * 4


def test_payments_off_the_schedule_carry_on_their_total():
    """With no payment in a month tax is due in, the year's total is all there is to go by."""
    entered = _payments(2026, d0701="6000", d1101="4000")
    assert [p.amount for p in prepayments_for(2027, entered, "Germany")] == [2500] * 4


def test_a_schedule_covering_half_the_tax_carries_on_its_amounts():
    """Estonia prepays only two quarters of the tax; the amounts must not be scaled up to all of it."""
    entered = _payments(2026, d0915="700", d1215="700")
    assumed = prepayments_for(2027, entered, "Estonia")
    assert [(p.due_date.isoformat(), p.amount) for p in assumed] == [("2027-09-15", 700), ("2027-12-15", 700)]


def test_a_notice_from_before_a_move_is_not_carried_on():
    """German euros say nothing about next year's prepayments in Poland, but this year's stay owed."""
    entered = _notice(2026, "3000")
    assert prepayments_for(2027, entered, "Poland") == []
    assert len(prepayments_for(2026, entered, "Poland")) == 4


# ── Cash flow ─────────────────────────────────────────────────


def test_prepayments_leave_in_full_in_the_month_they_are_due():
    """Each notice amount shows once, in its own month, and is not marked as assumed."""
    cash = _forecast(_notice(2026, "2500"))
    assert _prepaid_by_month(cash) == {"2026-03": 2500, "2026-06": 2500, "2026-09": 2500, "2026-12": 2500}
    assert not any(b["prepayments_assumed"] for b in cash["buckets"])


@pytest.mark.parametrize("amount", ["0", "1000", "2500"])
def test_the_year_pays_the_estimated_tax_once(amount):
    """However much of it is prepaid, all outflows of the year add up to the tax, or to the prepayments if they exceed it."""
    estimate = compute_spendable_income(_invoices(), "Germany", currency="EUR", year=2026).income_tax_reserve
    assert estimate > 4 * 2500
    assert _forecast(_notice(2026, amount))["total_outflow"] == pytest.approx(float(estimate), abs=0.12)


@pytest.mark.parametrize("net", ["1000", "4000", "16000"])
@pytest.mark.parametrize("amount", ["500", "2500"])
def test_next_year_pays_its_own_tax_once(net, amount):
    """Next year's prepayments cover next year's tax, whether its income is below or above this year's."""
    invoices = _invoices() + _invoices(net, year=2027)
    today = _day("2026-12-20")

    def next_year(prepayments) -> float:
        """All outflows of 2027."""
        cash = _forecast(prepayments, today=today, months=13, invoices=invoices)
        return sum(b["outflow"] for b in cash["buckets"] if b["year"] == 2027)

    assert next_year(_notice(2026, amount)) == pytest.approx(max(next_year([]), 4 * float(amount)), abs=0.12)


def test_a_longer_window_does_not_change_the_months_before():
    """The first months look the same whether the chart shows 3 months or 13."""
    invoices = _invoices() + _invoices("16000", year=2027)
    longest = _forecast(_notice(2026, "2500"), today=_day("2026-12-20"), months=13, invoices=invoices)["buckets"]
    for months in (3, 6, 12):
        cash = _forecast(_notice(2026, "2500"), today=_day("2026-12-20"), months=months, invoices=invoices)
        assert cash["buckets"] == longest[:months]


def test_prepayments_above_the_estimate_leave_nothing_to_reserve():
    """The payments are due as the notice says, even if the income no longer justifies them."""
    cash = _forecast(_notice(2026, "20000"))
    assert cash["total_outflow"] == 80000
    assert cash["buckets"][0]["outflow"] == 0


def test_without_prepayments_nothing_changes():
    """The tax is reserved evenly, month by month."""
    by_month = [b["outflow"] for b in _forecast()["buckets"]]
    assert len(set(by_month)) == 1 and by_month[0] > 0
    assert _prepaid_by_month(_forecast()) == {}


def test_what_is_due_before_today_is_paid_but_still_covers_the_tax():
    """In mid-June only September and December are ahead, yet all four lower what is still reserved."""
    notice = _notice(2026, "2500")
    from_june = _forecast(notice, today=_day("2026-06-15"), months=7)
    assert _prepaid_by_month(from_june) == {"2026-09": 2500, "2026-12": 2500}
    all_year = _forecast(notice)
    assert from_june["buckets"][1]["outflow"] == all_year["buckets"][6]["outflow"]
    assert _prepaid_by_month(_forecast(notice, today=_day("2026-06-10"), months=1)) == {"2026-06": 2500}


def test_a_payment_in_january_counts_towards_the_year_before():
    """The US pays the last instalment for 2026 in January 2027: it is no prepayment for 2027."""
    entered = _payments(2026, "USD", d0415="1000", d0615="1000", d0915="1000", n0115="1000")
    cash = _forecast(entered, today=_day("2026-12-20"), months=6, country="United States", invoices=[])
    assert _prepaid_by_month(cash) == {"2027-01": 1000, "2027-04": 1000}
    assert [b["prepayments_assumed"] for b in cash["buckets"]] == [False, False, False, False, True, False]
    assert prepaid_total(prepayments_for(2026, entered, "United States"), "USD") == 4000


def test_next_year_is_forecast_from_this_years_notice():
    """In December, next March's payment already shows, marked as assumed."""
    cash = _forecast(_notice(2026, "2500"), today=_day("2026-12-20"), months=6)
    assert _prepaid_by_month(cash) == {"2027-03": 2500}
    assert cash["buckets"][3]["prepayments_assumed"]


def test_contributions_on_taxed_income_ignore_when_the_tax_is_paid():
    """A pension charged on income after tax costs the same with a notice as without."""
    pension = RecurringExpense(
        title="Pension", amount=Decimal(0), period=Cycle.monthly, rate=Decimal("10"), tax_deductible=False
    )
    without, with_notice = (_forecast(p, expenses=[pension])["total_outflow"] for p in ([], _notice(2026, "2500")))
    assert with_notice == pytest.approx(without, abs=0.12)


def test_known_prepayments_are_forecast_without_a_tax_model():
    """They are the only tax known for the country, and are not left out."""
    cash = _forecast(_notice(2026, "2500"), country="Norway", invoices=[])
    assert not cash["tax_included"]
    assert sum(_prepaid_by_month(cash).values()) == cash["total_outflow"] > 0
