"""Deleting an invoice or a reminder leaves no reminder without its invoice.

The invoice list shows a reminder below its invoice, so one without would be
invisible, yet still overdue.
"""

import pytest

from tuttle.app.invoicing.intent import InvoicingIntent
from tuttle.model import Invoice

from .test_cancel_reminders_with_invoice import _ok, chain  # noqa: F401 (chain is a fixture)


def _reload(intent: InvoicingIntent, invoice: Invoice) -> Invoice:
    """The invoice or reminder as it is stored now."""
    return _ok(intent._invoicing_data_source.get_invoice_by_id(invoice.id))


def test_a_later_reminder_stays_with_the_invoice(chain):  # noqa: F811
    """With the first reminder deleted, the second follows the invoice and is paid with it."""
    intent, invoice, first, second = chain

    _ok(intent.delete(first.id))
    assert _reload(intent, second).reminder_chain_head_id == invoice.id

    _ok(intent.toggle_paid(invoice.id))
    assert _reload(intent, second).paid


def test_a_reminder_moves_only_one_step_back(chain):  # noqa: F811
    """With the second of three deleted, the third follows the first."""
    intent, _, first, second = chain
    third = _ok(intent.create_reminder(second.id, "2026-05-01", "2026-05-15"))

    _ok(intent.delete(second.id))

    assert _reload(intent, third).reminder_for_id == first.id


@pytest.mark.parametrize("cancelled", [False, True], ids=["open", "cancelled"])
def test_an_invoice_with_reminders_is_not_deleted(chain, cancelled):  # noqa: F811
    """The message says what to do, and nothing is deleted."""
    intent, invoice, first, second = chain
    if cancelled:
        _ok(intent.toggle_cancelled(invoice.id))

    result = intent.delete(invoice.id)

    assert not result.was_intent_successful
    assert result.error_msg == f"Invoice {invoice.number} has reminders. Delete them first, or cancel the invoice instead."
    assert [_reload(intent, inv).reminder_chain_head_id for inv in (invoice, first, second)] == [invoice.id] * 3


def test_an_invoice_can_be_deleted_after_its_reminders(chain):  # noqa: F811
    """Whatever the order in which the reminders go."""
    intent, invoice, first, second = chain

    for document in (first, second, invoice):
        _ok(intent.delete(document.id))

    assert _ok(intent._invoicing_data_source.get_all_invoices()) == []
