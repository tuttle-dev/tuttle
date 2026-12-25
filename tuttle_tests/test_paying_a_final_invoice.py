"""Paying a final invoice settles its deposits together with their reminders."""

import datetime

from .test_final_invoice_reminder_balance import _load, _ok, _remind, settlement  # noqa: F401 (settlement is a fixture)

PAID_ON = datetime.date(2026, 9, 1)


def test_the_reminders_of_its_deposits_are_paid_too(settlement):  # noqa: F811
    """They would stay overdue otherwise, below a deposit that is paid."""
    intent, (first, second), final = settlement
    reminder = _remind(intent, first)

    _ok(intent.toggle_paid(final.id, str(PAID_ON)))

    assert [(inv.paid, inv.paid_date) for inv in (_load(intent, i) for i in (first, second, reminder))] == [
        (True, PAID_ON)
    ] * 3


def test_a_deposit_paid_earlier_keeps_its_date(settlement):  # noqa: F811
    """So does its reminder."""
    intent, (first, _), final = settlement
    reminder = _remind(intent, first)
    earlier = datetime.date(2026, 8, 20)
    _ok(intent.toggle_paid(first.id, str(earlier)))

    _ok(intent.toggle_paid(final.id, str(PAID_ON)))

    assert [_load(intent, inv).paid_date for inv in (first, reminder)] == [earlier, earlier]
