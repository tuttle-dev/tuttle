"""Copying and exporting the items selected in a list, through the RPC calls the UI makes."""

import csv
import datetime
from decimal import Decimal

import openpyxl
import pandas
import pymupdf
import pytest

from tuttle.app.core.dispatch import dispatch
from tuttle.app.export.intent import ExportIntent
from tuttle.app.export.listings import LISTINGS, Column, Kind, Listing, Table
from tuttle.app.export.writers import WRITERS, as_text, write_csv, write_xlsx
from tuttle.app.timetracking.aggregation import df_to_records
from tuttle.model import Address, Client, Contact, Contract, Invoice, Project

#: Where the UI gets each list from, and the field that names a row.
SOURCES = {
    "contacts": ("contacts.get_all", "id"),
    "clients": ("clients.get_all", "id"),
    "contracts": ("contracts.get_all", "id"),
    "projects": ("projects.get_all", "id"),
    "invoices": ("invoicing.get_all", "id"),
    "expenses": ("salary.get_expenses", "id"),
    "time_entries": ("timetracking.get_calendar_data", "key"),
    "tasks": ("tasks.get_all", "id"),
    "timeline": ("timeline.get_events", "key"),
}


def _rows(kind: str) -> list[dict]:
    """The rows of a list as the UI receives them."""
    method, _key = SOURCES[kind]
    data = dispatch(method, {})["data"]
    return data["events"] if kind == "time_entries" else data


def _keys(kind: str) -> list:
    """The key of every row of a list."""
    return [row[SOURCES[kind][1]] for row in _rows(kind)]


def _read_csv(path) -> list[dict]:
    """The rows of a CSV file by column title."""
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def _table(*values, kind: Kind = Kind.text) -> Table:
    """A table of one column with these values."""
    return Table(Listing("Things", "things", (Column("Thing", lambda record: record, kind),)), values)


class TestEveryList:
    """Each list of the demo user can be copied and exported as a whole."""

    def test_has_a_loader(self, harry_tuttle_db):
        """A listing without a loader, or the other way round, would only fail once the user exports it."""
        assert set(ExportIntent()._loaders) == set(LISTINGS) == set(SOURCES)

    @pytest.mark.parametrize("kind", SOURCES)
    def test_rows_have_unique_keys(self, harry_tuttle_db, kind):
        """Two rows with one key would be selected together and exported as the same item."""
        keys = _keys(kind)
        assert keys and len(set(keys)) == len(keys)

    @pytest.mark.parametrize("kind", SOURCES)
    def test_is_copied_as_text(self, harry_tuttle_db, kind):
        """One line per item under the column titles."""
        keys = _keys(kind)
        result = dispatch("export.as_text", {"kind": kind, "keys": keys})
        assert result["ok"], result["error"]
        lines = result["data"].split("\n")
        assert len(lines) == len(keys) + 1
        assert {line.count("\t") for line in lines} == {len(lines[0].split("\t")) - 1}

    @pytest.mark.parametrize("file_format", ["csv", "xlsx", "pdf"])
    @pytest.mark.parametrize("kind", SOURCES)
    def test_is_exported(self, harry_tuttle_db, tmp_path, kind, file_format):
        """Every item arrives in the file."""
        keys = _keys(kind)
        path = tmp_path / f"list.{file_format}"
        result = dispatch("export.save", {"kind": kind, "keys": keys, "file_format": file_format, "path": str(path)})
        assert result["ok"], result["error"]
        if file_format == "csv":
            assert len(_read_csv(path)) == len(keys)
        elif file_format == "xlsx":
            assert openpyxl.load_workbook(path).active.max_row == len(keys) + 1
        else:
            assert path.read_bytes().startswith(b"%PDF")


class TestSelection:
    """Only what was selected is exported, in the order the list shows it."""

    def test_keeps_the_order_of_the_list(self, harry_tuttle_db, tmp_path):
        """The UI sorts and filters; the export follows it."""
        invoices = sorted(_rows("invoices"), key=lambda invoice: invoice["number"], reverse=True)[2:7]
        path = tmp_path / "invoices.csv"
        keys = [invoice["id"] for invoice in invoices]
        dispatch("export.save", {"kind": "invoices", "keys": keys, "file_format": "csv", "path": str(path)})
        assert [row["Number"] for row in _read_csv(path)] == [invoice["number"] for invoice in invoices]

    def test_amounts_match_the_list(self, harry_tuttle_db, tmp_path):
        """The figures are the ones the invoice list shows, with the currency beside them."""
        invoices = _rows("invoices")
        path = tmp_path / "invoices.csv"
        keys = [invoice["id"] for invoice in invoices]
        dispatch("export.save", {"kind": "invoices", "keys": keys, "file_format": "csv", "path": str(path)})
        exported = [(Decimal(row["Total"]), row["Currency"]) for row in _read_csv(path)]
        assert exported == [(Decimal(f"{invoice['total']:.2f}"), invoice["currency"]) for invoice in invoices]

    def test_a_final_invoice_shows_what_its_deposits_left(self, harry_tuttle_db, tmp_path):
        """Its total covers the whole contract, so the payable amount stands in a column of its own."""
        final = next(invoice for invoice in _rows("invoices") if invoice["is_final_invoice"])
        path = tmp_path / "final.csv"
        dispatch("export.save", {"kind": "invoices", "keys": [final["id"]], "file_format": "csv", "path": str(path)})
        (row,) = _read_csv(path)
        assert Decimal(row["Total"]) - Decimal(row["Deposits deducted"]) == Decimal(row["Payable"])
        assert Decimal(row["Deposits deducted"]) > 0

    def test_an_item_that_is_gone_stops_the_export(self, harry_tuttle_db, tmp_path):
        """A file that silently lacks an item is worse than none."""
        path = tmp_path / "contacts.csv"
        keys = [*_keys("contacts"), 999_999]
        result = dispatch("export.save", {"kind": "contacts", "keys": keys, "file_format": "csv", "path": str(path)})
        assert not result["ok"]
        assert "Open the list again" in result["error"]
        assert not path.exists()

    def test_nothing_selected(self, harry_tuttle_db):
        """The message says what to do."""
        assert "Select some first" in dispatch("export.as_text", {"kind": "projects", "keys": []})["error"]

    def test_a_file_that_cannot_be_written(self, harry_tuttle_db, tmp_path):
        """No raw exception reaches the user."""
        path = tmp_path / "missing" / "contacts.xlsx"
        params = {"kind": "contacts", "keys": _keys("contacts"), "file_format": "xlsx", "path": str(path)}
        result = dispatch("export.save", params)
        assert not result["ok"]
        assert result["error"].startswith("contacts.xlsx could not be written.")

    def test_a_failed_export_keeps_the_file_it_was_to_replace(self, harry_tuttle_db, tmp_path, monkeypatch):
        """The old file is worth more than half a new one."""

        def fail_halfway(table, path):
            """Write something, then break."""
            path.write_text("half")
            raise ValueError("broken")

        monkeypatch.setitem(WRITERS, "csv", fail_halfway)
        path = tmp_path / "contacts.csv"
        path.write_text("last year")
        params = {"kind": "contacts", "keys": _keys("contacts"), "file_format": "csv", "path": str(path)}
        assert not dispatch("export.save", params)["ok"]
        assert path.read_text() == "last year"


class TestMissingLinks:
    """A contract may have no client yet. Its row has a blank there, like the list."""

    @staticmethod
    def _cells(kind: str, record) -> dict:
        """The cells of a record by column title, once written in both forms."""
        table = Table(LISTINGS[kind], [record])
        table.page_rows(date_format=datetime.date.isoformat)
        return dict(zip((column.label for column in table.sheet_columns), table.sheet_rows()[0]))

    def test_no_client(self):
        """Neither the contract nor what hangs on it stops the export."""
        today = datetime.date(2026, 3, 2)
        contract = Contract(title="Ducts", start_date=today, currency="EUR", VAT_rate=Decimal("0.19"), rate=80)
        project = Project(title="Ducts", tag="#ducts", description="", start_date=today, contract=contract)
        invoice = Invoice(number="1", date=today, contract=contract, project=project)
        assert self._cells("contracts", contract)["Client"] is None
        assert self._cells("projects", project)["Client"] is None
        assert self._cells("invoices", invoice)["Client"] is None

    def test_no_contract(self):
        """The model allows an invoice without one."""
        cells = self._cells("invoices", Invoice(number="1", date=datetime.date(2026, 3, 2)))
        assert (cells["Client"], cells["Contract"], cells["Project"]) == (None, None, None)

    def test_a_client_has_its_own_address(self):
        """The invoicing contact's only stands in for a missing one."""
        contact = Contact(first_name="Jill", address=Address(city="Contact Town"))
        assert self._cells("clients", Client(name="A", invoicing_contact=contact))["City"] == "Contact Town"
        client = Client(name="B", invoicing_contact=contact, address=Address(city="Client Town"))
        assert self._cells("clients", client)["City"] == "Client Town"
        assert self._cells("clients", Client(name="C"))["City"] is None


class TestText:
    """What lands on the clipboard."""

    def test_a_single_item_has_no_column_titles(self):
        """It is usually pasted into a sentence or a form."""
        assert as_text(_table("Harry")) == "Harry"
        assert as_text(_table("Harry", "Jill")) == "Thing\nHarry\nJill"

    def test_line_breaks_and_tabs_stay_out_of_the_cells(self):
        """They would shift the cells when pasted into a spreadsheet."""
        assert as_text(_table("a\tb\nc")) == "a b c"

    def test_hours_read_naturally(self):
        """No trailing zeros, and no exponents either."""
        assert as_text(_table(4.0, 1.5, 100, kind=Kind.number)) == "Thing\n4\n1.5\n100"


class TestSheets:
    """What a spreadsheet makes of the files."""

    def test_excel_gets_numbers_and_dates(self, tmp_path):
        """Not their text, so it can add and sort them."""
        path = tmp_path / "sheet.xlsx"
        write_xlsx(_table(Decimal("1234.5"), kind=Kind.money), path)
        cell = openpyxl.load_workbook(path).active["A2"]
        assert (cell.value, cell.data_type, cell.number_format) == (1234.5, "n", "#,##0.00")
        write_xlsx(_table(datetime.date(2026, 3, 31), kind=Kind.date), path)
        assert openpyxl.load_workbook(path).active["A2"].is_date

    def test_a_title_is_never_a_formula(self, tmp_path):
        """Titles come from calendars and documents of others."""
        path = tmp_path / "sheet.xlsx"
        write_xlsx(_table('=HYPERLINK("https://example.com")', "bell\x07"), path)
        sheet = openpyxl.load_workbook(path).active
        assert (sheet["A2"].data_type, sheet["A3"].value) == ("s", "bell")

    def test_a_title_is_no_formula_in_csv_either(self, tmp_path):
        """A spreadsheet that opens the file would run it. Numbers keep their sign."""
        path = tmp_path / "sheet.csv"
        write_csv(_table("=1+1", "@SUM(A1)", " +1", "a = b"), path)
        assert [row["Thing"] for row in _read_csv(path)] == ["'=1+1", "'@SUM(A1)", "' +1", "a = b"]
        write_csv(_table(Decimal("-5"), kind=Kind.money), path)
        assert _read_csv(path) == [{"Thing": "-5.00"}]

    def test_csv_keeps_umlauts_and_line_breaks(self, tmp_path):
        """The byte order mark is what makes Excel read the file as UTF-8."""
        path = tmp_path / "sheet.csv"
        write_csv(_table("Müller, Söhne\nund Co."), path)
        assert path.read_bytes().startswith(b"\xef\xbb\xbf")
        assert _read_csv(path) == [{"Thing": "Müller, Söhne\nund Co."}]


@pytest.mark.real_pdf_engine
def test_pdf_repeats_its_header_on_every_page(harry_tuttle_db, tmp_path):
    """A long list stays readable past the first page."""
    path = tmp_path / "timeline.pdf"
    params = {"kind": "timeline", "keys": _keys("timeline"), "file_format": "pdf", "path": str(path)}
    assert dispatch("export.save", params)["ok"]
    with pymupdf.open(path) as document:
        pages = [page.get_text() for page in document]
    assert len(pages) > 1
    assert "Harry Tuttle" in pages[0]
    assert all("Category" in page and "Description" in page for page in pages)


def test_identical_calendar_events_are_told_apart():
    """A calendar can hold the same event twice; each is a row of its own."""
    begin = pandas.Timestamp("2026-03-02 09:00", tz="CET")
    event = {
        "title": "Repair",
        "tag": "#repair",
        "end": begin + pandas.Timedelta(hours=1),
        "duration": pandas.Timedelta(hours=1),
    }
    first, second = df_to_records(pandas.DataFrame([event, event], index=[begin, begin]))
    assert first["key"] != second["key"]
