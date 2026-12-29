"""Install the demo user with all data and documents."""

from datetime import date
from typing import Callable

from loguru import logger
from pandas import DataFrame
from sqlmodel import Session, create_engine

from tuttle.calendar.ics import ICSCalendar
from tuttle.demo.business import (
    create_demo_business,
    create_demo_expenses,
    create_demo_goals,
    create_demo_prepayments,
    create_demo_salary,
    create_demo_task_rules,
    create_demo_user,
)
from tuttle.demo.calendar import create_demo_manual_entries, create_fake_calendar
from tuttle.demo.invoices import DEMO_INVOICE_NOTES, create_demo_invoices
from tuttle.documents.invoice import render_invoice
from tuttle.documents.timesheet import render_timesheet
from tuttle.model import Invoice, InvoiceNote, User
from tuttle.storage.data_dir import get_data_dir
from tuttle.storage.schema_upgrade import ensure_schema


def _render_demo_documents(user: User, invoice: Invoice, language: str, template: str):
    """Render *invoice* and its timesheet to PDF, in the client's language if it has one."""
    language = invoice.contract.client.language or language
    try:
        render_invoice(
            user=user,
            invoice=invoice,
            out_dir=get_data_dir() / "Invoices",
            template_name=template,
            only_final=True,
            language=language,
            include_signature=True,
        )
        for timesheet in invoice.timesheets:
            render_timesheet(
                user=user,
                timesheet=timesheet,
                out_dir=get_data_dir() / "Timesheets",
                only_final=True,
                language=language,
            )
    except Exception as ex:
        logger.warning(f"Could not render demo invoice {invoice.number}: {ex}")


def install_demo_data(
    db_path: str,
    on_cache_timetracking_dataframe: Callable[[DataFrame], None],
    invoice_language: str = "en",
    invoice_template: str = "invoice-modern",
):
    """
    Install the Harry Tuttle demo in the database.

    Args:
    db_path (str): The path to the database.
    on_cache_timetracking_dataframe (Callable): Called with the demo calendar's
        time tracking data, to store it as the demo user's.
    invoice_language (str): Language of documents for clients without one of their own.
    invoice_template (str): Template to render the invoices with.
    """
    db_url = f"""sqlite:///{db_path}"""
    logger.info(f"Installing demo data in {db_url}...")
    ensure_schema(db_url)
    db_engine = create_engine(db_url)
    today = date.today()

    user = create_demo_user()
    projects, client_contacts = create_demo_business(user, today)

    logger.info("Creating the demo calendar...")
    calendar = ICSCalendar(name="Demo calendar", ics_calendar=create_fake_calendar(list(projects.values())))
    time_data = calendar.to_data()
    on_cache_timetracking_dataframe(time_data)

    invoices = create_demo_invoices(projects, time_data, today)

    with Session(db_engine, expire_on_commit=False) as session:
        session.add(user)
        session.add_all(projects.values())
        session.add_all(client_contacts)
        session.add_all(invoices)
        session.add_all(create_demo_expenses(today))
        session.add_all(create_demo_prepayments(today))
        session.add(create_demo_salary())
        session.add_all(InvoiceNote(text=text) for text in DEMO_INVOICE_NOTES)
        session.add_all(create_demo_goals(today))
        session.add_all(create_demo_manual_entries(today))
        session.commit()

        logger.info(f"Rendering {len(invoices)} demo invoices...")
        for invoice in invoices:
            _render_demo_documents(user, invoice, invoice_language, invoice_template)
        session.commit()

    logger.info("Adding task rules...")
    with Session(db_engine) as session:
        create_demo_task_rules(session, today)
        session.commit()

    db_engine.dispose()
    logger.info("Demo data installed.")
