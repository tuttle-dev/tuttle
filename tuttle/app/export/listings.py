"""What each of the app's lists looks like as a table.

A ``Listing`` names the columns of one list: contacts, invoices, time entries
and so on. Every export, whatever its format, and the text copied to the
clipboard are written from it, so a column is defined once, here.
"""

import datetime
import enum
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from operator import attrgetter, itemgetter
from typing import Any, Optional

from ...model import Address, Client, Contract, Invoice, RecurringExpense, round_money
from ..core.formatting import fmt_currency


class Kind(enum.Enum):
    """What a column holds, which decides how each format writes it."""

    text = "text"
    number = "number"
    money = "money"
    date = "date"
    time = "time"


@dataclass(frozen=True)
class Column:
    """One column of a list.

    A spreadsheet has room for every detail, one per column. Copied text and
    PDFs are read as they are, so they get the columns that identify an item.
    """

    label: str
    value: Callable[[Any], Any]
    kind: Kind = Kind.text
    in_sheet: bool = True
    on_page: bool = True


def sheet_only(label: str, value: Callable[[Any], Any], kind: Kind = Kind.text) -> Column:
    """A column for CSV and Excel files."""
    return Column(label, value, kind, on_page=False)


def page_only(label: str, value: Callable[[Any], Any], kind: Kind = Kind.text) -> Column:
    """A column for copied text and PDFs, which sums up what a spreadsheet splits."""
    return Column(label, value, kind, in_sheet=False)


@dataclass(frozen=True)
class Listing:
    """A list of the app: its title, its columns, and how the UI names one of its rows."""

    title: str
    noun: str
    columns: tuple[Column, ...]
    key: Callable[[Any], Any] = attrgetter("id")
    currency: Callable[[Any], str] = lambda record: "EUR"


@dataclass(frozen=True)
class Table:
    """The chosen records of a listing, in the order they were chosen."""

    listing: Listing
    records: Sequence[Any]

    @property
    def sheet_columns(self) -> list[Column]:
        """The columns of a CSV or Excel file."""
        return [column for column in self.listing.columns if column.in_sheet]

    @property
    def page_columns(self) -> list[Column]:
        """The columns of copied text and PDFs."""
        return [column for column in self.listing.columns if column.on_page]

    def sheet_rows(self) -> list[list[Any]]:
        """Typed cell values: money as ``Decimal`` in the cent, dates as dates, None for a blank."""
        return [[_typed(column, record) for column in self.sheet_columns] for record in self.records]

    def page_rows(self, date_format: Callable[[datetime.date], str]) -> list[list[str]]:
        """Cells as they are read, money with its currency."""
        return [
            [_written(column, record, self.listing.currency(record), date_format) for column in self.page_columns]
            for record in self.records
        ]


def _typed(column: Column, record: Any) -> Any:
    """The value of a cell, with empty text as None and money rounded to the cent."""
    value = column.value(record)
    if value is None or value == "":
        return None
    return round_money(value) if column.kind is Kind.money else value


def _written(column: Column, record: Any, currency: str, date_format: Callable[[datetime.date], str]) -> str:
    """The value of a cell as text."""
    value = _typed(column, record)
    if value is None:
        return ""
    if column.kind is Kind.money:
        return fmt_currency(value, currency)
    if column.kind is Kind.date:
        return date_format(value)
    if column.kind is Kind.time:
        return f"{value:%H:%M}"
    if column.kind is Kind.number:
        return f"{Decimal(str(value)).normalize():f}"
    return str(value)


# ---------------------------------------------------------------------------
# Values that take more than an attribute
# ---------------------------------------------------------------------------


def _linked(path: str) -> Callable[[Any], Any]:
    """Reads an attribute of a linked record, such as "contract.client.name", or None where a link is missing."""

    def read(record: Any) -> Any:
        """Follow the path as far as it goes."""
        for name in path.split("."):
            if record is None:
                return None
            record = getattr(record, name)
        return record

    return read


def _yes_no(flag: Any) -> str:
    """A flag as a word."""
    return "Yes" if flag else "No"


def _address_columns(address_of: Callable[[Any], Optional[Address]]) -> tuple[Column, ...]:
    """An address on one line, or split into its parts in a spreadsheet."""

    def part(name: str) -> Callable[[Any], Optional[str]]:
        """Reads one part of the address, if there is one."""
        return lambda record: getattr(address_of(record), name, None)

    def line(record: Any) -> str:
        """The address on one line, without its empty parts."""
        address = address_of(record)
        if address is None:
            return ""
        parts = (f"{address.street} {address.number}", f"{address.postal_code} {address.city}", address.country)
        return ", ".join(text.strip() for text in parts if text and text.strip())

    return (
        page_only("Address", line),
        sheet_only("Street", part("street")),
        sheet_only("Number", part("number")),
        sheet_only("Postal code", part("postal_code")),
        sheet_only("City", part("city")),
        sheet_only("Country", part("country")),
    )


def _client_address(client: Client) -> Optional[Address]:
    """The client's own address, or its invoicing contact's if it has none."""
    if client.address and not client.address.is_empty:
        return client.address
    return client.invoicing_contact.address if client.invoicing_contact else None


def _contract_price(contract: Contract) -> str:
    """The price as the contract list shows it: the fixed price, or the rate per unit."""
    if contract.is_fixed_price:
        return contract.fixed_price_formatted
    if contract.rate is None:
        return ""
    return f"{fmt_currency(contract.rate, contract.currency)}/{contract.unit_abbrev}"


def _invoice_type(invoice: Invoice) -> str:
    """The kind of document an invoice is."""
    if invoice.is_reminder:
        return f"Reminder {invoice.reminder_level}"
    return {"deposit": "Deposit", "final": "Final invoice"}.get(invoice.document_type, "Invoice")


def _period_start(invoice: Invoice) -> Optional[datetime.date]:
    """The first day the invoice bills."""
    return min((item.start_date for item in invoice.items if item.start_date), default=None)


def _period_end(invoice: Invoice) -> Optional[datetime.date]:
    """The last day the invoice bills."""
    return max((item.end_date for item in invoice.items if item.end_date), default=None)


def _expense_cost(expense: RecurringExpense) -> str:
    """The cost as the expense list shows it: an amount per period, or a share of income."""
    if expense.rate is not None:
        return f"{expense.rate.normalize():f}% of income"
    return f"{fmt_currency(expense.amount, expense.currency)} / {expense.period}"


def _clock_time(field: str) -> Callable[[dict], Optional[datetime.time]]:
    """Reads the time of day a time entry starts or ends, if it has clock times."""

    def read(entry: dict) -> Optional[datetime.time]:
        """None for an all-day event and for an amount of time logged on a day."""
        if entry["all_day"] or entry["duration_only"] or not entry[field]:
            return None
        return datetime.datetime.fromisoformat(entry[field]).time()

    return read


# ---------------------------------------------------------------------------
# The lists
# ---------------------------------------------------------------------------

LISTINGS: dict[str, Listing] = {
    "contacts": Listing(
        title="Contacts",
        noun="contacts",
        columns=(
            page_only("Name", attrgetter("name")),
            sheet_only("First name", attrgetter("first_name")),
            sheet_only("Last name", attrgetter("last_name")),
            Column("Company", attrgetter("company")),
            Column("Email", attrgetter("email")),
            *_address_columns(attrgetter("address")),
        ),
    ),
    "clients": Listing(
        title="Clients",
        noun="clients",
        columns=(
            Column("Name", attrgetter("name")),
            Column("Contact", _linked("invoicing_contact.name")),
            Column("Email", _linked("invoicing_contact.email")),
            Column("VAT number", attrgetter("vat_number")),
            *_address_columns(_client_address),
        ),
    ),
    "contracts": Listing(
        title="Contracts",
        noun="contracts",
        currency=attrgetter("currency"),
        columns=(
            Column("Title", attrgetter("title")),
            Column("Client", _linked("client.name")),
            page_only("Price", _contract_price),
            sheet_only("Type", lambda c: "Fixed price" if c.is_fixed_price else "Time-based"),
            sheet_only("Rate", lambda c: None if c.is_fixed_price else c.rate, Kind.money),
            sheet_only("Unit", lambda c: None if c.is_fixed_price else str(c.unit)),
            sheet_only("Fixed price", lambda c: c.fixed_price if c.is_fixed_price else None, Kind.money),
            sheet_only("Currency", attrgetter("currency")),
            sheet_only("VAT rate (%)", lambda c: round(float(c.VAT_rate) * 100, 2), Kind.number),
            sheet_only("Volume", attrgetter("volume"), Kind.number),
            sheet_only("Billing cycle", lambda c: str(c.billing_cycle).capitalize() if c.billing_cycle else None),
            sheet_only("Payment term (days)", attrgetter("term_of_payment"), Kind.number),
            sheet_only("Signed", attrgetter("signature_date"), Kind.date),
            Column("Start", attrgetter("start_date"), Kind.date),
            Column("End", attrgetter("end_date"), Kind.date),
            Column("Status", attrgetter("status")),
        ),
    ),
    "projects": Listing(
        title="Projects",
        noun="projects",
        columns=(
            Column("Title", attrgetter("title")),
            Column("Tag", attrgetter("tag")),
            Column("Client", _linked("contract.client.name")),
            Column("Contract", _linked("contract.title")),
            Column("Start", attrgetter("start_date"), Kind.date),
            Column("End", attrgetter("end_date"), Kind.date),
            Column("Status", lambda p: p.board_stage()),
            sheet_only("Description", attrgetter("description")),
        ),
    ),
    "invoices": Listing(
        title="Invoices",
        noun="invoices",
        currency=attrgetter("currency"),
        columns=(
            Column("Number", attrgetter("number")),
            Column("Type", _invoice_type),
            Column("Date", attrgetter("date"), Kind.date),
            Column("Due", attrgetter("effective_due_date"), Kind.date),
            Column("Client", _linked("contract.client.name")),
            Column("Project", _linked("project.title")),
            sheet_only("Contract", _linked("contract.title")),
            sheet_only("Period start", _period_start, Kind.date),
            sheet_only("Period end", _period_end, Kind.date),
            Column("Net", attrgetter("sum"), Kind.money),
            Column("VAT", attrgetter("VAT_total"), Kind.money),
            sheet_only("Reminder fee", attrgetter("reminder_fee"), Kind.money),
            Column("Total", attrgetter("total"), Kind.money),
            sheet_only("Deposits deducted", lambda i: i.total - i.remaining_balance, Kind.money),
            sheet_only("Payable", attrgetter("remaining_balance"), Kind.money),
            sheet_only("Currency", attrgetter("currency")),
            Column("Status", lambda i: i.status.capitalize()),
            sheet_only("Sent", attrgetter("sent_date"), Kind.date),
            sheet_only("Paid", attrgetter("paid_date"), Kind.date),
        ),
    ),
    "expenses": Listing(
        title="Recurring expenses",
        noun="expenses",
        currency=attrgetter("currency"),
        columns=(
            Column("Title", attrgetter("title")),
            Column("Category", lambda e: e.category.capitalize()),
            page_only("Cost", _expense_cost),
            sheet_only("Amount", lambda e: e.amount if e.rate is None else None, Kind.money),
            sheet_only("Share of income (%)", lambda e: None if e.rate is None else float(e.rate), Kind.number),
            sheet_only("Minimum income", attrgetter("min_base"), Kind.money),
            sheet_only("Maximum income", attrgetter("max_base"), Kind.money),
            sheet_only("Currency", attrgetter("currency")),
            sheet_only("Period", lambda e: str(e.period).capitalize()),
            sheet_only("Tax deductible", lambda e: _yes_no(e.tax_deductible)),
            Column("Start", attrgetter("start_date"), Kind.date),
            Column("End", attrgetter("end_date"), Kind.date),
            Column("Status", attrgetter("status")),
        ),
    ),
    "time_entries": Listing(
        title="Time entries",
        noun="time entries",
        key=itemgetter("key"),
        columns=(
            Column("Date", lambda e: datetime.date.fromisoformat(e["date"]), Kind.date),
            Column("Start", _clock_time("begin"), Kind.time),
            Column("End", _clock_time("end"), Kind.time),
            Column("Hours", itemgetter("duration_hours"), Kind.number),
            Column("Project", itemgetter("project")),
            sheet_only("Tag", itemgetter("tag")),
            Column("Title", itemgetter("title")),
            sheet_only("Description", itemgetter("description")),
            Column("Status", lambda e: "Planned" if e["is_future"] else "Tracked"),
        ),
    ),
    "tasks": Listing(
        title="Tasks",
        noun="tasks",
        columns=(
            Column("Title", attrgetter("title")),
            Column("Description", attrgetter("description")),
            Column("Due", attrgetter("due_date"), Kind.date),
            Column("Status", lambda t: t.status.capitalize()),
        ),
    ),
    "timeline": Listing(
        title="Timeline",
        noun="timeline events",
        key=attrgetter("key"),
        columns=(
            Column("Date", attrgetter("date"), Kind.date),
            Column("Category", lambda e: e.category.capitalize()),
            Column("Title", attrgetter("title")),
            Column("Description", attrgetter("description")),
        ),
    ),
}
