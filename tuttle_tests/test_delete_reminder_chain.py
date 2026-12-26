"""Deleting an invoice or one of its reminders removes the reminder chain below it.

A reminder is only listed below the invoice it chases. Deleting its predecessor
must not leave it behind without a chain, where it stays overdue unseen.
"""

import datetime
from decimal import Decimal

import pytest
from sqlmodel import Session, SQLModel, create_engine

from tuttle.app.core.abstractions import SQLModelDataSourceMixin
from tuttle.app.invoicing.intent import InvoicingIntent
from tuttle.model import Address, Client, Contract, Invoice, Project, User
from tuttle.time import ContractType, Cycle

DATE = datetime.date(2026, 2, 1)


def _ok(result):
    assert result.was_intent_successful, result.error_msg
    return result.data


@pytest.fixture
def chain(monkeypatch) -> tuple[InvoicingIntent, Invoice, Invoice, Invoice]:
    """An invoice with a first and a second reminder."""
    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(SQLModelDataSourceMixin, "create_session", lambda self: Session(engine))
    with Session(engine) as session:
        session.add(
            User(
                name="Harry Tuttle",
                subtitle="Heating Engineer",
                email="mail@tuttle.example",
                operating_country="Germany",
                address=Address(street="Main Street", number="450", postal_code="55555", city="Sao Paolo", country="Brazil"),
            )
        )
        project = Project(
            title="Boiler Repair",
            description="Burner",
            tag="#boiler",
            start_date=datetime.date(2026, 1, 10),
            contract=Contract(
                VAT_rate=Decimal("0.19"),
                term_of_payment=14,
                title="Boiler Repair",
                client=Client(name="Sam Lowry"),
                start_date=datetime.date(2026, 1, 10),
                type=ContractType.fixed_price,
                fixed_price=Decimal("800"),
                currency="EUR",
                billing_cycle=Cycle.monthly,
            ),
        )
        session.add(project)
        session.commit()
        project_id = project.id

    intent = InvoicingIntent()
    invoice = _ok(intent.create(project_id, DATE, DATE, DATE))
    _ok(intent.toggle_sent(invoice.id))
    first = _ok(intent.create_reminder(invoice.id, "2026-03-01", "2026-03-15", "5.00"))
    _ok(intent.toggle_sent(first.id))
    second = _ok(intent.create_reminder(first.id, "2026-04-01", "2026-04-15", "10.00"))
    return intent, invoice, first, second


def _remaining_ids(intent: InvoicingIntent) -> set[int]:
    return {invoice.id for invoice in _ok(intent._invoicing_data_source.get_all_invoices())}


class TestDeletingADocumentWithReminders:
    def test_deleting_the_invoice_deletes_its_reminders(self, chain):
        intent, invoice, first, second = chain

        _ok(intent.delete_invoice_by_id(invoice.id))

        assert _remaining_ids(intent) == set()

    def test_deleting_a_reminder_deletes_the_reminders_created_from_it(self, chain):
        intent, invoice, first, second = chain

        _ok(intent.delete_invoice_by_id(first.id))

        assert _remaining_ids(intent) == {invoice.id}

    def test_deleting_the_last_reminder_leaves_the_invoice_and_earlier_reminder(self, chain):
        intent, invoice, first, second = chain

        _ok(intent.delete_invoice_by_id(second.id))

        assert _remaining_ids(intent) == {invoice.id, first.id}
