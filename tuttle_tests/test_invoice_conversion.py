"""An invoice's total is converted into the primary currency of the user, not of a user in Germany."""

import datetime
from decimal import Decimal

import pytest
from sqlmodel import Session

from tuttle import currency as currency_mod
from tuttle.app.core.dispatch import dispatch
from tuttle.app.users.data_source import UserDataSource
from tuttle.model import Invoice, InvoiceItem, Project
from tuttle.storage.app_db import AppDatabase


@pytest.fixture
def new_invoice(harry_tuttle_db):
    """Store an invoice of 1000 in a given currency and return its id."""

    def store(currency: str, date: datetime.date = datetime.date(2026, 3, 10)) -> int:
        """Bill one unit on a demo project whose contract is switched to *currency*."""
        source = UserDataSource()
        with Session(source.db_engine) as session:
            project = session.get(Project, 1)
            project.contract.currency = currency
            invoice = Invoice(
                number=f"{currency}-1",
                date=date,
                contract=project.contract,
                project=project,
                items=[
                    InvoiceItem(quantity=1, unit="hour", unit_price=Decimal(1000), description="Repair", VAT_rate=Decimal(0))
                ],
            )
            session.add(invoice)
            session.commit()
            return invoice.id

    return store


@pytest.fixture
def operating_country(harry_tuttle_db):
    """Set the demo user's operating country, and put it back afterwards."""
    source = UserDataSource()
    before = source.get_user().operating_country

    def set_to(country: str):
        """Store *country* in the profile."""
        user = source.get_user()
        user.operating_country = country
        source.store(user)

    yield set_to
    set_to(before)


def conversion(invoice_id: int):
    """What the invoice view shows for the conversion."""
    result = dispatch("invoicing.get_conversion", {"id": invoice_id})
    assert result["ok"], result["error"]
    return result["data"]


@pytest.mark.parametrize("country, currency, primary", [("Sweden", "EUR", "SEK"), ("Germany", "USD", "EUR")])
def test_converts_into_the_currency_of_the_operating_country(new_invoice, operating_country, country, currency, primary):
    """Without a saved primary currency, the operating country decides, as on the dashboard."""
    operating_country(country)
    shown = conversion(new_invoice(currency))
    assert shown["rate"] == f"1 {currency} = 0.9000 {primary} (ECB monthly average, Mar 2026)"
    assert shown["total"] == {"SEK": "≈ SEK900.00", "EUR": "≈ €900.00"}[primary]


def test_shows_nothing_for_an_invoice_in_the_users_own_currency(new_invoice, operating_country):
    """A Swedish invoice of a user in Sweden needs no conversion."""
    operating_country("Sweden")
    assert conversion(new_invoice("SEK")) is None


def test_a_saved_primary_currency_comes_first(new_invoice, operating_country):
    """The currency chosen in the settings outranks the operating country."""
    operating_country("Sweden")
    app_db = AppDatabase()
    app_db.set_setting("currency.primary", "USD")
    try:
        assert "USD" in conversion(new_invoice("EUR"))["rate"]
    finally:
        app_db.delete_setting("currency.primary")


def test_shows_nothing_without_an_exchange_rate(new_invoice, operating_country, monkeypatch):
    """An amount that can't be converted is left out, not shown as zero."""
    operating_country("Sweden")

    def offline(base, quote, month):
        """Fail as the rate source does without a network."""
        raise OSError("offline")

    monkeypatch.setattr(currency_mod, "_fetch_monthly_average", offline)
    # A month of its own: the rate of March is already stored by the tests above.
    assert conversion(new_invoice("EUR", datetime.date(2026, 4, 10))) is None
