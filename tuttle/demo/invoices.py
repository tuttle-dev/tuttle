"""The invoices Harry Tuttle writes, and how his clients pay them."""

import random
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from typing import Callable, Dict, Iterator, List, Optional

from pandas import DataFrame

from tuttle import timetracking
from tuttle.demo.calendar import DEMO_SEED, add_workdays, month_start
from tuttle.invoicing import generation
from tuttle.model import ContractCharge, Invoice, InvoiceItem, Project

DEMO_INVOICE_NOTES = (
    "Thank you for your business. Please include the invoice number with your payment.",
    "No form 27B/6 required: just quote the invoice number when you pay.",
)


def _invoice_numbers() -> Callable[[date], str]:
    """Invoice numbers in the app's default scheme: the date and a sequence number for the day."""
    issued: Counter = Counter()

    def number(day: date) -> str:
        issued[day] += 1
        return f"{day:%Y-%m-%d}-{issued[day]:02d}"

    return number


def _billing_periods(start: date, months: int, today: date, workdays_after: int) -> Iterator[tuple[date, date, date]]:
    """First day, last day and invoice date of each *months*-month period from *start* invoiced by *today*.

    A period is invoiced *workdays_after* weekdays after it ends.
    """
    while True:
        end = month_start(start, -months) - timedelta(days=1)
        invoice_date = add_workdays(end, workdays_after)
        if invoice_date > today:
            return
        yield start, end, invoice_date
        start = end + timedelta(days=1)


def _bill_tracked_time(
    time_data: DataFrame,
    project: Project,
    start: date,
    end: date,
    invoice_date: date,
    number: Callable[[date], str],
    charges: Optional[List[ContractCharge]] = None,
) -> Optional[Invoice]:
    """Invoice the time tracked on *project* from *start* to *end*, with its timesheet, as Create Invoice does."""
    try:
        timesheet = timetracking.generate_timesheet(time_data, project, start, end, date=invoice_date)
    except ValueError:
        return None  # nothing tracked in that period
    invoice = generation.generate_invoice(
        timesheets=[timesheet],
        contract=project.contract,
        project=project,
        number=number(invoice_date),
        date=invoice_date,
        charges=charges,
    )
    timesheet.invoice = invoice
    return invoice


def _bill_by_hand(
    time_data: DataFrame,
    project: Project,
    start: date,
    end: date,
    invoice_date: date,
    number: Callable[[date], str],
) -> Optional[Invoice]:
    """Invoice *project* from *start* to *end* by a typed quantity, without a timesheet, as a manual invoice does.

    Harry bills the tracked hours rounded down to full ten.
    """
    days = time_data.index.date
    tracked = time_data[(time_data["tag"] == project.tag) & (days >= start) & (days <= end)]
    hours = timetracking.total_event_hours(tracked) // 10 * 10
    if not hours:
        return None
    contract = project.contract
    return Invoice(
        number=number(invoice_date),
        date=invoice_date,
        contract=contract,
        project=project,
        items=[
            InvoiceItem(
                start_date=start,
                end_date=end,
                quantity=hours,
                unit=contract.unit.value,
                unit_price=contract.rate,
                description=project.title,
                VAT_rate=contract.VAT_rate,
                VAT_category=contract.VAT_category,
            )
        ],
    )


def _copy_items(invoice: Invoice, extra: float = 0) -> List[InvoiceItem]:
    """New items like those of *invoice*, each with *extra* added to its quantity."""
    return [
        InvoiceItem(
            start_date=item.start_date,
            end_date=item.end_date,
            quantity=item.quantity + extra,
            unit=item.unit,
            unit_price=item.unit_price,
            description=item.description,
            VAT_rate=item.VAT_rate,
            VAT_category=item.VAT_category,
            contract_charge=item.contract_charge,
        )
        for item in invoice.items
    ]


# How many days after the invoice date each client pays, at the earliest and
# latest: always within the 14-day term, so only the demo's deliberate
# examples are overdue.
_PAYMENT_DAYS = {
    "Central Services": (9, 14),
    "Sam Lowry": (3, 6),
    "Shangri-La Towers": (10, 14),
    "Ductwork Security Inc.": (6, 12),
}


def _payment_date(invoice: Invoice) -> date:
    """The weekday the client pays *invoice*, at their usual pace."""
    earliest, latest = _PAYMENT_DAYS[invoice.contract.client.name]
    day = invoice.date + timedelta(days=random.Random(f"{DEMO_SEED}:{invoice.number}").randint(earliest, latest))
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def _send(invoice: Invoice, today: date, paid: Optional[bool] = None) -> Invoice:
    """Mark *invoice* sent on its date, and paid once the client's payment comes in unless *paid* says otherwise."""
    invoice.sent = True
    invoice.sent_date = invoice.date
    paid_date = _payment_date(invoice)
    invoice.paid = paid_date <= today if paid is None else paid
    invoice.paid_date = min(paid_date, today) if invoice.paid else None
    return invoice


def _remind(invoice: Invoice, on: date, fee: Decimal) -> Invoice:
    """A first payment reminder for *invoice*, sent *on* that day with two more weeks to pay."""
    return Invoice(
        document_type="reminder",
        number=invoice.number,
        date=on,
        contract=invoice.contract,
        project=invoice.project,
        reminder_for=invoice,
        reminder_level=1,
        reminder_fee=fee,
        reminder_due_date=on + timedelta(days=14),
        sent=True,
        sent_date=on,
        items=_copy_items(invoice),
    )


def create_demo_invoices(projects: Dict[str, Project], time_data: DataFrame, today: date) -> List[Invoice]:
    """Harry's invoices, built from his calendar the way the app builds them.

    Each client pays a few days after the invoice, within the term, so the
    latest invoices may still be open. The exceptions show the rest of the
    workflow: an overdue invoice with a payment reminder, an overdue one
    still waiting for its reminder, a cancelled invoice and its correction, a
    draft, an invoice typed in by hand, deposits and a final invoice.
    """
    number = _invoice_numbers()
    invoices: List[Invoice] = []

    # The latest quarter is typed in by hand, for fewer hours than tracked. It
    # has no timesheet: its billing period keeps the quarter's calendar time
    # out of Planned revenue.
    maintenance = projects["#heatingengineering"]
    periods = list(_billing_periods(maintenance.start_date, 3, today, workdays_after=2))
    for k, (start, end, on) in enumerate(periods):
        bill = _bill_by_hand if k == len(periods) - 1 else _bill_tracked_time
        if invoice := bill(time_data, maintenance, start, end, on, number):
            invoices.append(_send(invoice, today))

    # Shangri-La Towers' invoices close with a saved note. The invoice of two
    # months ago is unpaid, and a reminder has gone out.
    emergency = projects["#emergency"]
    for start, end, on in _billing_periods(emergency.start_date, 1, today, workdays_after=1):
        if not (invoice := _bill_tracked_time(time_data, emergency, start, end, on, number)):
            continue
        invoice.notes = DEMO_INVOICE_NOTES[1]
        if start == month_start(today, 2):
            invoices += [_send(invoice, today, paid=False), _remind(invoice, today - timedelta(days=9), Decimal("5"))]
        else:
            invoices.append(_send(invoice, today))

    retrofit = projects["#boilerretrofit"]
    periods = list(_billing_periods(retrofit.start_date, 1, today, workdays_after=3))
    for k, (start, end, on) in enumerate(periods):
        corrected = k == 1 and k < len(periods) - 1
        # The one-off survey fee goes on the first invoice only.
        charges = list(retrofit.contract.charges) if k == 0 else None
        invoice_date = add_workdays(on, 3) if corrected else on
        if not (invoice := _bill_tracked_time(time_data, retrofit, start, end, invoice_date, number, charges)):
            continue
        invoice.notes = DEMO_INVOICE_NOTES[1]
        if k == len(periods) - 1:
            # Last month's invoice is a draft, not sent yet.
            invoices.append(invoice)
            continue
        if corrected:
            # First sent with two days too many, cancelled and sent again.
            invoices.append(
                Invoice(
                    number=number(on),
                    date=on,
                    contract=invoice.contract,
                    project=invoice.project,
                    sent=True,
                    sent_date=on,
                    cancelled=True,
                    notes=invoice.notes,
                    items=_copy_items(invoice, extra=2),
                )
            )
        invoices.append(_send(invoice, today))

    duct_review = projects["#ductcontrol"]
    for start, end, on in _billing_periods(duct_review.start_date, 1, today, workdays_after=4):
        if invoice := _bill_tracked_time(time_data, duct_review, start, end, on, number):
            invoices.append(_send(invoice, today))

    # The first instalment of the modernisation, paid.
    modernisation = projects["#modernisation"]
    first = modernisation.contract.payment_milestones[0]
    deposit_date = modernisation.start_date + timedelta(days=10)
    deposit = generation.generate_deposit_invoice(
        contract=modernisation.contract,
        project=modernisation,
        milestone=first,
        number=number(deposit_date),
        date=deposit_date,
    )
    deposit.milestone = first
    first.invoiced = True
    invoices.append(_send(deposit, today, paid=True))

    # Sam Lowry paid the deposit. The final invoice states the full price,
    # deducts the deposit, and is overdue, with no reminder yet: a task asks
    # for one.
    repair = projects["#heatingrepair"]
    deposit_date = repair.start_date + timedelta(days=3)
    deposit = generation.generate_deposit_invoice(
        contract=repair.contract,
        project=repair,
        milestone=repair.contract.payment_milestones[0],
        number=number(deposit_date),
        date=deposit_date,
    )
    deposit.milestone = repair.contract.payment_milestones[0]
    final_date = today - timedelta(days=21)
    final = generation.generate_final_invoice(
        contract=repair.contract,
        project=repair,
        deposit_invoices=[deposit],
        number=number(final_date),
        date=final_date,
    )
    for milestone in repair.contract.payment_milestones:
        milestone.invoiced = True
    invoices += [_send(deposit, today, paid=True), _send(final, today, paid=False)]

    inspection = projects["#ductinspection"]
    inspection_date = inspection.end_date + timedelta(days=3)
    invoices.append(
        _send(
            Invoice(
                number=number(inspection_date),
                date=inspection_date,
                contract=inspection.contract,
                project=inspection,
                items=[
                    InvoiceItem(
                        start_date=inspection.start_date,
                        end_date=inspection.end_date,
                        quantity=inspection.contract.volume,
                        unit="hour",
                        unit_price=inspection.contract.rate,
                        description="Duct inspection",
                        VAT_rate=inspection.contract.VAT_rate,
                    )
                ],
            ),
            today,
            paid=True,
        )
    )

    return invoices
