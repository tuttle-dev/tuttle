"""Reminders of an invoice count up, whichever document of the chain they are created from."""

import pytest

from tuttle.app.invoicing.intent import InvoicingIntent
from tuttle.model import Invoice

from .test_cancel_reminders_with_invoice import _ok, chain  # noqa: F401 (chain is a fixture)


@pytest.mark.parametrize("created_from", ["the invoice", "the first reminder", "the second reminder"])
def test_a_reminder_follows_the_last_one(chain, created_from):  # noqa: F811
    """The third reminder is number 3 and has a PDF file of its own."""
    intent, invoice, first, second = chain
    source = {"the invoice": invoice, "the first reminder": first, "the second reminder": second}[created_from]

    third = _ok(intent.create_reminder(source.id, "2026-05-01", "2026-05-15"))

    assert third.reminder_level == 3
    assert third.reminder_for_id == second.id
    assert len({_file_name(intent, inv) for inv in (invoice, first, second, third)}) == 4


def test_a_cancelled_reminder_is_not_counted(chain):  # noqa: F811
    """With the second reminder withdrawn, the next one follows the first."""
    intent, invoice, first, second = chain
    _ok(intent.toggle_cancelled(second.id))

    replacement = _ok(intent.create_reminder(invoice.id, "2026-05-01", "2026-05-15"))

    assert replacement.reminder_level == 2
    assert replacement.reminder_for_id == first.id


def _file_name(intent: InvoicingIntent, invoice: Invoice) -> str:
    """The name of the PDF an invoice or reminder is written to."""
    return _ok(intent._invoicing_data_source.get_invoice_by_id(invoice.id)).file_name
