"""Copies and exports items the user selected in one of the app's lists."""

import shutil
import tempfile
from pathlib import Path
from typing import Callable

from loguru import logger

from ...documents.rendering import PdfEngineUnavailable
from ...export.listings import LISTINGS, Table
from ...export.writers import WRITERS, as_text, write_pdf
from ..clients.intent import ClientsIntent
from ..contacts.intent import ContactsIntent
from ..contracts.intent import ContractsIntent
from ..core.abstractions import Intent
from ..core.intent_result import IntentResult
from ..invoicing.intent import InvoicingIntent
from ..projects.intent import ProjectsIntent
from ..salary.intent import SalaryIntent
from ..tasks.intent import TasksIntent
from ..timeline.intent import TimelineIntent
from ..timetracking.intent import TimeTrackingIntent
from ..users.data_source import UserDataSource


class _ExportError(ValueError):
    """An export that cannot be made. The message tells the user what to do."""


class ExportIntent(Intent):
    """Turns selected rows into text or a file.

    The rows are named by the keys the UI has for them, in the order it shows
    them. The records behind them are read afresh, the same way the list
    itself reads them.
    """

    def __init__(self):
        """Set up the loader behind each list."""
        self._loaders: dict[str, Callable[[], IntentResult]] = {
            "contacts": ContactsIntent().get_all,
            "clients": ClientsIntent().get_all,
            "contracts": ContractsIntent().get_all,
            "projects": ProjectsIntent().get_all,
            "invoices": InvoicingIntent().get_all,
            "expenses": SalaryIntent().get_expenses,
            "time_entries": TimeTrackingIntent().get_entries,
            "tasks": TasksIntent().get_all,
            "timeline": TimelineIntent().get_events,
        }
        self._user_data_source = UserDataSource()

    def as_text(self, kind: str, keys: list) -> IntentResult:
        """The selected items as text for the clipboard."""
        try:
            return IntentResult(was_intent_successful=True, data=as_text(self._table(kind, keys)))
        except _ExportError as ex:
            return IntentResult(was_intent_successful=False, error_msg=str(ex))
        except Exception as ex:
            logger.exception(ex)
            return IntentResult(
                was_intent_successful=False,
                error_msg="The selection could not be copied. Details are in the application log.",
            )

    def save(self, kind: str, keys: list, file_format: str, path: str) -> IntentResult:
        """Write the selected items to a CSV, Excel ("xlsx") or PDF file at *path*.

        A file that is already there is only replaced once the new one is complete.
        """
        target = Path(path)
        try:
            table = self._table(kind, keys)
            with tempfile.TemporaryDirectory() as tmp:
                draft = Path(tmp) / f"list.{file_format}"
                if file_format == "pdf":
                    write_pdf(table, draft, owner=self._owner())
                else:
                    WRITERS[file_format](table, draft)
                shutil.copyfile(draft, target)
        except (_ExportError, PdfEngineUnavailable) as ex:
            return IntentResult(was_intent_successful=False, error_msg=str(ex))
        except OSError as ex:
            logger.exception(ex)
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"{target.name} could not be written. Close it if it is open in another program, "
                "or save to another folder.",
            )
        except Exception as ex:
            logger.exception(ex)
            return IntentResult(
                was_intent_successful=False,
                error_msg="The file could not be created. Details are in the application log.",
            )
        return IntentResult(was_intent_successful=True, data=str(target))

    def _table(self, kind: str, keys: list) -> Table:
        """The records with these keys, in the order of the keys."""
        listing = LISTINGS[kind]
        if not keys:
            raise _ExportError(f"No {listing.noun} are selected. Select some first.")
        result = self._loaders[kind]()
        if not result.was_intent_successful:
            raise _ExportError(result.error_msg)
        records = {listing.key(record): record for record in result.data}
        if any(key not in records for key in keys):
            raise _ExportError(f"Some of the selected {listing.noun} have changed. Open the list again and select them anew.")
        return Table(listing, [records[key] for key in keys])

    def _owner(self) -> str:
        """The name of the user whose list it is."""
        user = self._user_data_source.get_user()
        return user.name if user else ""
