"""Writes a table as text for the clipboard, or as a CSV, Excel or PDF file."""

import csv
import datetime
import tempfile
from pathlib import Path

import jinja2
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from ..documents.rendering import convert_html_to_pdf, get_template_path
from ..i18n import fmt_date
from .listings import Column, Kind, Table

_NUMBER_FORMATS = {Kind.money: "#,##0.00", Kind.date: "yyyy-mm-dd", Kind.time: "hh:mm"}
_RIGHT_ALIGNED = (Kind.money, Kind.number)
_MAX_COLUMN_WIDTH = 60
#: What a spreadsheet takes for the start of a formula when it opens a CSV file.
_FORMULA_STARTS = ("=", "+", "-", "@")


def as_text(table: Table) -> str:
    """The table as tab-separated lines, which also paste into the cells of a spreadsheet.

    The column titles come first, except for a single item, which is
    usually pasted into a sentence or a form.
    """
    rows = table.page_rows(date_format=datetime.date.isoformat)
    if len(rows) > 1:
        rows.insert(0, [column.label for column in table.page_columns])
    return "\n".join("\t".join(" ".join(cell.split()) for cell in row) for row in rows)


def write_csv(table: Table, path: Path) -> None:
    """Comma-separated values with ISO dates and decimal points.

    The byte order mark tells Excel that the file is UTF-8.
    """
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(column.label for column in table.sheet_columns)
        for row in table.sheet_rows():
            writer.writerow(_csv_cell(value) for value in row)


def _csv_cell(value) -> str:
    """A cell as CSV text: times without seconds, blanks for None.

    An apostrophe keeps text that starts like a formula from running as one.
    """
    if value is None:
        return ""
    if isinstance(value, datetime.time):
        return f"{value:%H:%M}"
    if isinstance(value, str) and value.lstrip().startswith(_FORMULA_STARTS):
        return f"'{value}"
    return str(value)


def write_xlsx(table: Table, path: Path) -> None:
    """An Excel workbook with real numbers and dates, a fixed header row and filters."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = table.listing.title
    sheet.append([column.label for column in table.sheet_columns])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row_number, row in enumerate(table.sheet_rows(), start=2):
        for column_number, (column, value) in enumerate(zip(table.sheet_columns, row), start=1):
            _write_cell(sheet, row_number, column_number, column, value)
    for column_number, cells in enumerate(sheet.columns, start=1):
        longest = max(len(str(cell.value)) for cell in cells if cell.value is not None)
        sheet.column_dimensions[get_column_letter(column_number)].width = min(longest + 3, _MAX_COLUMN_WIDTH)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    workbook.save(path)


def _write_cell(sheet: Worksheet, row_number: int, column_number: int, column: Column, value) -> None:
    """Write one value. Text stays text: a title that starts with "=" must not run as a formula."""
    cell = sheet.cell(row_number, column_number)
    if isinstance(value, str):
        cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
        cell.data_type = "s"
        return
    cell.value = value
    if column.kind in _NUMBER_FORMATS:
        cell.number_format = _NUMBER_FORMATS[column.kind]


def write_pdf(table: Table, path: Path, owner: str = "") -> None:
    """The table on landscape A4 pages, its header repeated on each.

    Like the app itself, it is in English: it shows the user's own list, not
    a document for a client.
    """
    template_dir = get_template_path("list")
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(template_dir), autoescape=True)
    count = len(table.records)
    html = env.get_template("list.html").render(
        title=table.listing.title,
        subtitle=" · ".join(filter(None, [owner, fmt_date(datetime.date.today()), f"{count} {_items(count)}"])),
        columns=[{"label": c.label, "right": c.kind in _RIGHT_ALIGNED} for c in table.page_columns],
        rows=table.page_rows(date_format=fmt_date),
    )
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "list.html"
        page.write_text(html, encoding="utf-8")
        convert_html_to_pdf(in_path=page, out_path=path)


def _items(count: int) -> str:
    """ "item" or "items"."""
    return "item" if count == 1 else "items"


WRITERS = {"csv": write_csv, "xlsx": write_xlsx, "pdf": write_pdf}
