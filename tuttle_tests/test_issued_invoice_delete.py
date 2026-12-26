"""An invoice the client has already received cannot be deleted.

Deleting a sent or paid invoice would let its number be handed out again to a
different invoice. Those documents must be cancelled instead; drafts can still
be deleted.
"""

import datetime
from decimal import Decimal

import pytest
from sqlmodel import Session, SQLModel, create_engine

from tuttle.app.core.abstractions import SQLModelDataSourceMixin
from tuttle.app.invoicing.data_source import InvoicingDataSource
from tuttle.app.invoicing.intent import InvoicingIntent
from tuttle.model import Client, Contract, Invoice, Project
from tuttle.time import Cycle, TimeUnit

DATE = datetime.date(2026, 2, 1)
NUMBER = "2026-02-01-01"


@pytest.fixture
def in_memory_db(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(SQLModelDataSourceMixin, "create_session", lambda self: Session(engine))
    return engine


def _invoice(engine, number: str = NUMBER, **status) -> int:
    with Session(engine) as session:
        client = Client(name="Sam Lowry")
        contract = Contract(
            title="Heating Engineering",
            client=client,
            start_date=DATE,
            rate=Decimal("100"),
            currency="EUR",
            VAT_rate=Decimal("0.19"),
            unit=TimeUnit.hour,
            units_per_workday=8,
            term_of_payment=14,
            billing_cycle=Cycle.monthly,
        )
        project = Project(
            title="Heating Engineering",
            description="Ductwork",
            tag="#heating",
            contract=contract,
            start_date=DATE,
            end_date=DATE,
        )
        invoice = Invoice(number=number, date=DATE, contract=contract, project=project, **status)
        session.add(invoice)
        session.commit()
        return invoice.id


def _exists(engine, invoice_id: int) -> bool:
    with Session(engine) as session:
        return session.get(Invoice, invoice_id) is not None


@pytest.mark.parametrize("status", [{"sent": True}, {"paid": True}])
def test_a_sent_or_paid_invoice_cannot_be_deleted(in_memory_db, status):
    invoice_id = _invoice(in_memory_db, **status)

    result = InvoicingIntent().delete_invoice_by_id(invoice_id)

    assert not result.was_intent_successful
    assert "Cancel it instead" in result.error_msg
    assert _exists(in_memory_db, invoice_id)


@pytest.mark.parametrize("status", [{"sent": True}, {"paid": True}])
def test_the_number_of_a_sent_or_paid_invoice_is_not_given_out_again(in_memory_db, status):
    invoice_id = _invoice(in_memory_db, **status)

    assert not InvoicingIntent().delete_invoice_by_id(invoice_id).was_intent_successful
    assert InvoicingDataSource().generate_invoice_number(DATE) == "2026-02-01-02"


def test_a_cancelled_issued_invoice_keeps_its_number(in_memory_db):
    invoice_id = _invoice(in_memory_db, sent=True, cancelled=True)

    result = InvoicingIntent().delete_invoice_by_id(invoice_id)

    assert not result.was_intent_successful
    assert "number stays reserved" in result.error_msg
    assert _exists(in_memory_db, invoice_id)


def test_a_draft_invoice_can_still_be_deleted(in_memory_db):
    invoice_id = _invoice(in_memory_db)

    assert InvoicingIntent().delete_invoice_by_id(invoice_id).was_intent_successful
    assert not _exists(in_memory_db, invoice_id)
