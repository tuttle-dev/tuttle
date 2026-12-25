"""Reminders of an invoice count up, whichever document of the chain they are created from."""

import pytest

from tuttle.app.invoicing.intent import InvoicingIntent
from tuttle.model import Invoice

from .test_cancel_reminders_with_invoice import _ok, chain  # noqa: F401 (chain is a fixture)


@pytest.mark.parametrize("created_from", ["the invoice", "the first reminder", "the second reminder"])
def test_a_reminder_is_numbered_after_the_last_one(chain, created_from):  # noqa: F811
    """The third reminder is number 3 and has a PDF file of its own."""
    intent, invoice, first, second = chain
    source = {"the invoice": invoice, "the first reminder": first, "the second reminder": second}[created_from]

    third = _ok(intent.create_reminder(source.id, "2026-05-01", "2026-05-15"))

    assert third.reminder_level == 3
    assert len({_file_name(intent, inv) for inv in (invoice, first, second, third)}) == 4


def test_a_cancelled_reminder_keeps_its_number_and_file(chain):  # noqa: F811
    """The one that replaces it takes the next number, so restoring it leaves no two alike."""
    intent, invoice, first, second = chain
    _ok(intent.toggle_cancelled(second.id))

    replacement = _ok(intent.create_reminder(first.id, "2026-05-01", "2026-05-15"))

    assert replacement.reminder_level == 3
    assert _file_name(intent, replacement) != _file_name(intent, second)


def test_deleting_the_first_of_two_made_from_the_invoice_keeps_the_second(chain):  # noqa: F811
    """A reminder belongs to the document it is created from, not to the reminder numbered before it."""
    intent, invoice, _, second = chain
    third = _ok(intent.create_reminder(invoice.id, "2026-05-01", "2026-05-15"))

    _ok(intent.delete(second.id))

    remaining = _ok(intent._invoicing_data_source.get_invoice_by_id(third.id))
    assert remaining.reminder_chain_head_id == invoice.id


def _file_name(intent: InvoicingIntent, invoice: Invoice) -> str:
    """The name of the PDF an invoice or reminder is written to."""
    return _ok(intent._invoicing_data_source.get_invoice_by_id(invoice.id)).file_name
