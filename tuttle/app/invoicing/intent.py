import datetime as _dt
from datetime import date
from decimal import Decimal
from typing import Optional

from loguru import logger

from ... import einvoice, invoicing, mail, rendering, timetracking
from ...app_db import AppDatabase
from ...data_dir import get_data_dir
from ...fx import convert, primary_currency, rate
from ...i18n import SUPPORTED, use_language
from ...model import Client, Invoice, InvoiceItem, Project, Timesheet, User, round_quantity
from ...time import ChargeBasis
from ..auth.data_source import UserDataSource
from ..core.abstractions import Intent
from ..core.formatting import fmt_currency
from ..core.intent_result import IntentResult, fails_with
from ..preferences.intent import PreferencesIntent
from ..preferences.model import (
    DEFAULT_E_INVOICE_PROFILE,
    DEFAULT_INVOICE_NUMBER_SCHEME,
    DEFAULT_INVOICE_TEMPLATE,
    E_INVOICE_PROFILES,
    INVOICE_NUMBER_SCHEMES,
    INVOICE_TEMPLATES,
    PreferencesStorageKeys,
    invoice_template_or_default,
)
from ..projects.intent import ProjectsIntent
from ..timetracking.data_source import TimeTrackingDataFrameSource
from .data_source import InvoicingDataSource


def _as_date(value, what: str) -> date:
    """Coerce an RPC date argument, which arrives as an ISO string, to a date."""
    if isinstance(value, date):
        return value
    try:
        return _dt.date.fromisoformat(value)
    except TypeError, ValueError:
        raise ValueError(f"Enter a valid {what}.") from None


def _pdf_failure(document: str, ex: Exception) -> str:
    """User-facing warning for a saved document whose PDF could not be created."""
    if isinstance(ex, rendering.PdfEngineUnavailable):
        # Same text for every document, so a timesheet and an invoice failing
        # together read as one warning.
        return f"Saved without a PDF. {ex}"
    return f"{document} PDF could not be generated. Details are in the application log."


def _e_invoice_gap(invoice: Invoice, user: Optional[User], profile: Optional[str]) -> Optional[str]:
    """The warning for an invoice saved without e-invoice XML because a detail is missing or wrong, else None."""
    if not profile or user is None or einvoice.unsupported_reason(invoice):
        return None
    missing = einvoice.missing_details(invoice, user, profile)
    return f"Saved without e-invoice data. {missing}" if missing else None


def _vat_rate_refusal(contract) -> Optional[IntentResult]:
    """The error to show when ``contract``'s stored VAT rate cannot be billed, else None."""
    try:
        contract.billable_vat_rate()
    except ValueError as ex:
        return IntentResult(was_intent_successful=False, error_msg=str(ex))
    return None


def _document_language(client: Optional[Client]) -> str:
    """Language of documents for ``client``: its own, else the app-wide default."""
    if client is not None and client.language:
        return client.language
    return AppDatabase().get_setting(PreferencesStorageKeys.language_key.value) or "en"


class InvoicingIntent(Intent):
    """Invoicing CRUD, creation orchestration, and status toggles."""

    def __init__(self):
        self._projects_intent = ProjectsIntent()
        self._invoicing_data_source = InvoicingDataSource()
        self._timetracking_data_source = TimeTrackingDataFrameSource()
        self._user_data_source = UserDataSource()
        self._preferences_intent = PreferencesIntent()

    # -- RPC-facing CRUD -------------------------------------------------------

    def get_all(self) -> IntentResult:
        return self._invoicing_data_source.get_all_invoices()

    @fails_with("The converted total could not be calculated. Details are in the application log.")
    def get_conversion(self, id) -> IntentResult[Optional[dict]]:
        """An invoice's total in the user's primary currency, and the exchange rate used, as text.

        None when the invoice is already in the primary currency (the usual
        case) or no rate is available, so the UI shows nothing.
        """
        result = self._invoicing_data_source.get_invoice_by_id(id)
        if not result.was_intent_successful:
            return result
        invoice = result.data
        user = self._user_data_source.get_user()
        primary = primary_currency((user.operating_country if user else "") or "")
        exchange_rate = rate(invoice.currency, primary, invoice.date)
        if invoice.currency == primary or exchange_rate is None:
            return IntentResult(was_intent_successful=True, data=None)
        total = convert(invoice.total, invoice.currency, primary, invoice.date)
        return IntentResult(
            was_intent_successful=True,
            data={
                "rate": f"1 {invoice.currency} = {exchange_rate:.4f} {primary} (ECB monthly average, {invoice.date:%b %Y})",
                "total": f"≈ {fmt_currency(total, primary)}",
            },
        )

    def delete(self, id) -> IntentResult:
        return self.delete_invoice_by_id(id)

    def create(
        self,
        project_id,
        invoice_date,
        from_date,
        to_date,
        render=True,
        manual_quantity=None,
        manual_items=None,
        with_timesheet=True,
        notes=None,
    ) -> IntentResult:
        """Orchestrates invoice creation: resolve project, read prefs, delegate."""
        try:
            invoice_date = _as_date(invoice_date, "invoice date")
            from_date = _as_date(from_date, "billing period start")
            to_date = _as_date(to_date, "billing period end")
        except ValueError as ex:
            return IntentResult(was_intent_successful=False, error_msg=str(ex))
        if to_date < from_date:
            return IntentResult(was_intent_successful=False, error_msg="The billing period ends before it starts.")
        proj_result = self._projects_intent.get_by_id(project_id)
        if not proj_result.was_intent_successful:
            return proj_result
        app_db = AppDatabase()
        template_name = invoice_template_or_default(app_db.get_setting(PreferencesStorageKeys.invoice_template_key.value))
        number_scheme = (
            app_db.get_setting(PreferencesStorageKeys.invoice_number_scheme_key.value) or DEFAULT_INVOICE_NUMBER_SCHEME
        )
        e_invoice_profile = app_db.get_setting(PreferencesStorageKeys.e_invoice_profile_key.value) or DEFAULT_E_INVOICE_PROFILE

        return self.create_invoice(
            invoice_date=invoice_date,
            project=proj_result.data,
            from_date=from_date,
            to_date=to_date,
            render=render,
            manual_quantity=manual_quantity,
            manual_items=manual_items,
            template_name=template_name,
            number_scheme=number_scheme,
            with_timesheet=with_timesheet,
            e_invoice_profile=e_invoice_profile or None,
            notes=notes,
        )

    # -- Status toggles (accept id, fetch internally) --------------------------

    def _toggle(self, field: str, invoice_id: int) -> IntentResult:
        result = self._invoicing_data_source.get_invoice_by_id(invoice_id)
        if not result.was_intent_successful or not result.data:
            return IntentResult(was_intent_successful=False, error_msg="Invoice not found")
        return getattr(self, f"toggle_invoice_{field}_status")(result.data)

    def send_mail(self, id) -> IntentResult:
        result = self._invoicing_data_source.get_invoice_by_id(id)
        if not result.was_intent_successful or not result.data:
            return IntentResult(was_intent_successful=False, error_msg="Invoice not found")
        invoice = result.data
        if invoice.is_reminder:
            return self.send_reminder_by_mail(invoice)
        return self.send_invoice_by_mail(invoice)

    def create_reminder(
        self,
        invoice_id,
        reminder_date,
        new_due_date,
        reminder_fee=None,
    ) -> IntentResult:
        """RPC entry-point for creating a reminder."""

        def _to_date(v):
            return v if isinstance(v, date) else _dt.date.fromisoformat(v)

        app_db = AppDatabase()
        template_name = invoice_template_or_default(app_db.get_setting(PreferencesStorageKeys.invoice_template_key.value))
        fee = Decimal(str(reminder_fee)) if reminder_fee else None
        return self._create_reminder(
            invoice_id=int(invoice_id),
            reminder_date=_to_date(reminder_date),
            new_due_date=_to_date(new_due_date),
            reminder_fee=fee,
            template_name=template_name,
        )

    def create_deposit(
        self,
        project_id,
        milestone_id,
        invoice_date,
    ) -> IntentResult[Invoice]:
        """Create a deposit invoice (Abschlagsrechnung) for one payment milestone.

        Invoicing the last open milestone produces a final invoice instead: the
        closing instalment of a schedule *is* the settlement, and issuing it as
        a plain deposit would leave the contract without the Schlussrechnung
        that German tax law expects.
        """
        try:
            invoice_date = _as_date(invoice_date, "invoice date")
        except ValueError as ex:
            return IntentResult(was_intent_successful=False, error_msg=str(ex))
        proj_result = self._projects_intent.get_by_id(project_id)
        if not proj_result.was_intent_successful or proj_result.data is None:
            return IntentResult(was_intent_successful=False, error_msg="Project not found.")

        project = proj_result.data
        contract = project.contract
        if contract is None or not contract.is_fixed_price:
            return IntentResult(
                was_intent_successful=False,
                error_msg="Deposit invoices require a fixed-price contract.",
            )
        refusal = _vat_rate_refusal(contract)
        if refusal is not None:
            return refusal

        milestone = next((m for m in contract.payment_milestones if m.id == int(milestone_id)), None)
        if milestone is None:
            return IntentResult(was_intent_successful=False, error_msg="Payment milestone not found.")
        if milestone.invoiced:
            return IntentResult(
                was_intent_successful=False,
                error_msg="This milestone has already been invoiced.",
            )

        open_milestones = [m for m in contract.payment_milestones if not m.invoiced]
        if len(open_milestones) == 1:
            # ``create_final`` closes out every remaining milestone itself.
            return self.create_final(project_id, invoice_date)

        try:
            invoice = invoicing.generate_deposit_invoice(
                contract=contract,
                project=project,
                milestone=milestone,
                number=self._next_invoice_number(invoice_date),
                date=invoice_date,
            )
            for item in invoice.items:
                item.validate_vat()

            self._invoicing_data_source.save_invoice(invoice)
            self._mark_milestones_invoiced([milestone])

            invoice, warnings = self._render_saved_invoice(invoice.id, "deposit invoice")
            return IntentResult(
                was_intent_successful=True,
                data=invoice,
                warning="; ".join(warnings),
            )
        except Exception as ex:
            logger.error(f"Failed to create deposit invoice: {ex}")
            logger.exception(ex)
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"Failed to create deposit invoice: {ex}",
            )

    def create_final(
        self,
        project_id,
        invoice_date,
    ) -> IntentResult[Invoice]:
        """Create a final invoice (Schlussrechnung) settling a contract's deposits."""
        try:
            invoice_date = _as_date(invoice_date, "invoice date")
        except ValueError as ex:
            return IntentResult(was_intent_successful=False, error_msg=str(ex))
        proj_result = self._projects_intent.get_by_id(project_id)
        if not proj_result.was_intent_successful or proj_result.data is None:
            return IntentResult(was_intent_successful=False, error_msg="Project not found.")

        project = proj_result.data
        contract = project.contract
        if contract is None or not contract.is_fixed_price:
            return IntentResult(
                was_intent_successful=False,
                error_msg="Final invoices require a fixed-price contract.",
            )
        final = project.final_invoice
        if final is not None:
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"Final invoice {final.number} already settles this project. Cancel it to issue a new final invoice.",
            )

        # The deposits of a cancelled final invoice are open to be settled again.
        deposits_result = self._invoicing_data_source.get_deposit_invoices(contract.id, project.id)
        if not deposits_result.was_intent_successful:
            return deposits_result
        deposit_invoices = deposits_result.data or []
        refusal = _vat_rate_refusal(contract)
        if refusal is not None:
            return refusal

        try:
            invoice = invoicing.generate_final_invoice(
                contract=contract,
                project=project,
                deposit_invoices=deposit_invoices,
                number=self._next_invoice_number(invoice_date),
                date=invoice_date,
                charges=self._eligible_charges(contract),
            )
            for item in invoice.items:
                item.validate_vat()

            # ``generate_final_invoice`` cannot set deposit_for_id before the
            # final invoice has an id, so the chain is linked after the insert.
            self._invoicing_data_source.save_invoice(invoice)
            self._invoicing_data_source.link_deposits_to_final(
                invoice.id,
                [dep.id for dep in deposit_invoices if dep.id is not None],
            )

            # The settlement bills whatever the deposits left, so no milestone
            # of this contract is still open once it exists.
            self._mark_milestones_invoiced([m for m in contract.payment_milestones if not m.invoiced])

            invoice, warnings = self._render_saved_invoice(invoice.id, "final invoice")

            unpaid = [d for d in deposit_invoices if not d.paid]
            if unpaid:
                nums = ", ".join(d.number or f"#{d.id}" for d in unpaid)
                warnings.append(f"Deposit invoices still unpaid: {nums}")

            return IntentResult(
                was_intent_successful=True,
                data=invoice,
                warning="; ".join(warnings),
            )
        except Exception as ex:
            logger.error(f"Failed to create final invoice: {ex}")
            logger.exception(ex)
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"Failed to create final invoice: {ex}",
            )

    def _mark_milestones_invoiced(self, milestones) -> None:
        ids = [m.id for m in milestones if m.id is not None]
        if not ids:
            return
        self._invoicing_data_source.mark_milestones_invoiced(ids)
        for milestone in milestones:
            milestone.invoiced = True

    def _next_invoice_number(self, invoice_date: date) -> str:
        app_db = AppDatabase()
        scheme = app_db.get_setting(PreferencesStorageKeys.invoice_number_scheme_key.value) or DEFAULT_INVOICE_NUMBER_SCHEME
        return self._invoicing_data_source.generate_invoice_number(invoice_date, scheme=scheme)

    def _render_saved_invoice(self, invoice_id: int, description: str) -> tuple[Invoice, list[str]]:
        """Render a persisted invoice's PDF, returning it and any warnings.

        Rendering happens from a freshly loaded instance so that the deposit
        chain and milestone are hydrated — a final invoice rendered from the
        in-memory object would print no deduction lines and overstate what the
        client owes.
        """
        warnings: list[str] = []
        reloaded = self._invoicing_data_source.get_invoice_by_id(invoice_id)
        invoice = reloaded.data if reloaded.was_intent_successful and reloaded.data else None
        if invoice is None:
            warnings.append(f"The {description} was saved but could not be reloaded for rendering.")
            return invoice, warnings

        options = self._resolved_render_options(invoice)
        if invoice.is_reminder:
            options["include_qr_code"] = self._preferences_intent.get_include_qr_code().data
        user = self._user_data_source.get_user()
        gap = _e_invoice_gap(invoice, user, options["e_invoice_profile"])
        if gap:
            warnings.append(gap)
            options["e_invoice_profile"] = None
        try:
            rendering.render_invoice(
                user=user,
                invoice=invoice,
                out_dir=get_data_dir() / "Invoices",
                only_final=True,
                **options,
            )
            self._invoicing_data_source.save_invoice(invoice)
        except Exception as ex:
            logger.error(f"Error rendering {description}: {ex}")
            logger.exception(ex)
            warnings.append(_pdf_failure("Invoice", ex))
        return invoice, warnings

    def _render_settlement_again(self, final_id: int) -> list[str]:
        """Render a final invoice and its reminders anew after one of its deposits was cancelled or restored.

        Their PDFs state the deductions and the balance due. Returns any warnings.
        """
        chain = self._invoicing_data_source.get_reminder_chain(final_id).data or []
        warnings: list[str] = []
        for inv in chain:
            if inv.rendered:
                warnings += self._render_saved_invoice(inv.id, "reminder" if inv.is_reminder else "final invoice")[1]
        return warnings

    def _resolved_render_options(self, invoice: Invoice) -> dict:
        """Template, language and layout preferences for rendering ``invoice``."""
        app_db = AppDatabase()

        def _pref(getter, default):
            result = getter()
            if result.was_intent_successful and result.data is not None:
                return result.data
            return default

        # The e-invoice profile is resolved like any other preference; rendering
        # decides per document type whether XML can be embedded at all.
        e_invoice_profile = app_db.get_setting(PreferencesStorageKeys.e_invoice_profile_key.value) or DEFAULT_E_INVOICE_PROFILE

        return {
            "language": _document_language(invoice.client),
            "e_invoice_profile": e_invoice_profile or None,
            "template_name": _pref(
                self._preferences_intent.get_preferred_invoice_template,
                DEFAULT_INVOICE_TEMPLATE,
            ),
            "include_logo": _pref(self._preferences_intent.get_include_logo, True),
            "include_due_date": _pref(self._preferences_intent.get_include_due_date, True),
            "include_signature": _pref(self._preferences_intent.get_include_signature, True),
            "accent_color": self._user_data_source.get_user().accent_color or "",
        }

    def toggle_sent(self, id) -> IntentResult:
        return self._toggle("sent", id)

    def toggle_paid(self, id, paid_date=None) -> IntentResult:
        """Mark paid on *paid_date* (ISO string, default today), or unpaid."""
        result = self._invoicing_data_source.get_invoice_by_id(id)
        if not result.was_intent_successful or not result.data:
            return IntentResult(was_intent_successful=False, error_msg="Invoice not found")
        on = _dt.date.fromisoformat(paid_date) if paid_date else None
        return self.toggle_invoice_paid_status(result.data, paid_date=on)

    def set_paid_date(self, id, paid_date) -> IntentResult:
        """Correct the payment date of a paid invoice."""
        result = self._invoicing_data_source.get_invoice_by_id(id)
        if not result.was_intent_successful or not result.data:
            return IntentResult(was_intent_successful=False, error_msg="Invoice not found")
        if not result.data.paid:
            return IntentResult(was_intent_successful=False, error_msg="Only a paid invoice has a payment date.")
        return self._set_paid(result.data, True, _dt.date.fromisoformat(paid_date))

    def toggle_cancelled(self, id) -> IntentResult:
        return self._toggle("cancelled", id)

    # -- Static data -----------------------------------------------------------

    def available_templates(self) -> IntentResult:
        return IntentResult(was_intent_successful=True, data=INVOICE_TEMPLATES)

    def available_languages(self) -> IntentResult:
        return IntentResult(was_intent_successful=True, data=SUPPORTED)

    def available_number_schemes(self) -> IntentResult:
        return IntentResult(was_intent_successful=True, data=INVOICE_NUMBER_SCHEMES)

    def available_e_invoice_profiles(self) -> IntentResult:
        return IntentResult(was_intent_successful=True, data=E_INVOICE_PROFILES)

    def delete_invoice_by_id(self, invoice_id) -> IntentResult[None]:
        """Delete an invoice by id (cascades to timesheets and invoice items).

        An invoice with reminders is kept: without it, they would belong to nothing.
        """
        try:
            result = self._invoicing_data_source.get_invoice_by_id(invoice_id)
            invoice = result.data if result.was_intent_successful else None
            if invoice is not None and not invoice.is_reminder:
                chain = self._invoicing_data_source.get_reminder_chain(invoice_id)
                if not chain.was_intent_successful:
                    chain.log_message_if_any()
                    return IntentResult(
                        was_intent_successful=False,
                        error_msg="The invoice could not be deleted. Details are in the application log.",
                    )
                if len(chain.data) > 1:
                    return IntentResult(
                        was_intent_successful=False,
                        error_msg=f"Invoice {invoice.number} has reminders. Delete them first, or cancel the invoice instead.",
                    )
            self._invoicing_data_source.delete_invoice_by_id(invoice_id)
            if invoice is not None and (invoice.is_deposit or invoice.is_final_invoice):
                self._invoicing_data_source.reconcile_milestones_invoiced(invoice.contract_id)
            return IntentResult(was_intent_successful=True)
        except Exception as ex:
            logger.error(f"Could not delete invoice with id {invoice_id}: {ex}")
            logger.exception(ex)
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"Could not delete invoice: {ex}",
            )

    def get_eligible_charges(self, project_id) -> IntentResult:
        """Charges that the next invoice for this project would carry.

        Lets the invoice dialog preview exactly what will be billed rather
        than the whole charge list — a one-time fee that is already spent
        must not be advertised as upcoming.
        """
        result = self._projects_intent.get_by_id(project_id)
        if not result.was_intent_successful or result.data is None:
            return IntentResult(was_intent_successful=True, data=[])
        contract = result.data.contract
        if contract is None:
            return IntentResult(was_intent_successful=True, data=[])
        return IntentResult(was_intent_successful=True, data=self._eligible_charges(contract))

    def _eligible_charges(self, contract) -> list:
        """Active contract charges that belong on the next invoice.

        A ``once`` charge drops out as soon as it appears on any
        non-cancelled invoice of the same contract, so a setup fee lands on
        the first invoice and never again.
        """
        active = [c for c in contract.charges if c.is_active]
        if not any(c.basis == ChargeBasis.once for c in active):
            return active
        billed = self._invoicing_data_source.get_billed_charge_ids(contract.id)
        return [c for c in active if c.basis != ChargeBasis.once or c.id not in billed]

    def create_invoice(
        self,
        invoice_date: date,
        project: Project,
        from_date: date,
        to_date: date,
        render: bool = True,
        manual_quantity: Optional[float] = None,
        manual_items: Optional[list] = None,
        language: Optional[str] = None,
        template_name: Optional[str] = None,
        number_scheme: str = DEFAULT_INVOICE_NUMBER_SCHEME,
        with_timesheet: bool = True,
        e_invoice_profile: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> IntentResult[Invoice]:
        """Create a new invoice.

        When *manual_items* is provided, each entry is a dict with keys
        ``description``, ``quantity``, ``unit``, and ``unit_price``.  The
        VAT rate is taken from the contract.

        When *manual_quantity* is provided (legacy shorthand) the invoice
        is built from that single quantity and the contract rate.

        Otherwise the existing time-tracking flow is used.

        Documents are written in *language*, by default the client's.
        """
        logger.info(f"Creating invoice for {project.title}...")
        contract = project.contract
        if contract is None:
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"Project “{project.title}” has no contract. Create a contract and assign it to the project before invoicing.",
            )
        refusal = _vat_rate_refusal(contract)
        if refusal is not None:
            return refusal
        language = language or _document_language(contract.client)
        user = self._user_data_source.get_user()
        try:
            invoice_number = self._invoicing_data_source.generate_invoice_number(invoice_date, scheme=number_scheme)

            # A typed quantity is billed to two decimals, as the documents show it,
            # so each line multiplies out to the cent it charges.
            if manual_items is not None:
                unit_fallback = contract.unit.value if contract.unit else "hour"
                items = [
                    InvoiceItem(
                        start_date=from_date,
                        end_date=to_date,
                        quantity=float(round_quantity(it["quantity"])),
                        unit=it.get("unit") or unit_fallback,
                        unit_price=Decimal(str(it["unit_price"])),
                        description=it.get("description", project.title),
                        VAT_rate=contract.VAT_rate,
                        VAT_category=contract.VAT_category,
                    )
                    for it in manual_items
                ]
                invoice = Invoice(
                    date=invoice_date,
                    number=invoice_number,
                    contract=contract,
                    contract_id=contract.id,
                    project=project,
                    project_id=project.id,
                    items=items,
                )
            elif manual_quantity is not None:
                item = InvoiceItem(
                    start_date=from_date,
                    end_date=to_date,
                    quantity=float(round_quantity(manual_quantity)),
                    unit=contract.unit.value if contract.unit else "hour",
                    unit_price=contract.rate,
                    description=project.title,
                    VAT_rate=contract.VAT_rate,
                    VAT_category=contract.VAT_category,
                )
                invoice = Invoice(
                    date=invoice_date,
                    number=invoice_number,
                    contract=contract,
                    contract_id=contract.id,
                    project=project,
                    project_id=project.id,
                    items=[item],
                )
            elif project.contract.is_fixed_price:
                # ── Fixed-price path ──────────────────────────────
                invoice: Invoice = invoicing.generate_fixed_price_invoice(
                    date=invoice_date,
                    number=invoice_number,
                    contract=project.contract,
                    project=project,
                    charges=self._eligible_charges(project.contract),
                )
            else:
                # ── Time-tracking path (existing) ─────────────────
                timetracking_data = self._timetracking_data_source.get_data_frame()
                try:
                    timesheet: Timesheet = timetracking.generate_timesheet(
                        timetracking_data,
                        project,
                        from_date,
                        to_date,
                    )
                except ValueError:
                    return IntentResult(
                        was_intent_successful=False,
                        error_msg=(
                            f"No time tracking data found for project '{project.title}' between {from_date} and {to_date}. "
                            "Track or import time for this period, or create a manual invoice instead."
                        ),
                    )
                invoice: Invoice = invoicing.generate_invoice(
                    date=invoice_date,
                    number=invoice_number,
                    timesheets=[timesheet],
                    contract=project.contract,
                    project=project,
                    charges=self._eligible_charges(project.contract),
                )
                timesheet.invoice = invoice

            try:
                for item in invoice.items:
                    item.validate_vat()
            except ValueError as ex:
                return IntentResult(
                    was_intent_successful=False,
                    error_msg=(
                        f"The contract's tax settings are inconsistent ({ex}). "
                        "Correct the VAT rate or tax category on the contract, then try again."
                    ),
                )
            categories = {item.VAT_category for item in invoice.items}
            if len(categories) > 1:
                # EN16931 BR-O-11/12: category O may not be mixed with any other
                # category. Guarding all mixtures keeps the tax breakdown honest.
                names = ", ".join(sorted(c.value for c in categories))
                error_message = f"Invoice mixes tax categories ({names}); every item must share one category."
                logger.error(error_message)
                return IntentResult(was_intent_successful=False, error_msg=error_message)

            if notes:
                invoice.notes = notes.strip() or None

            render_warnings: list[str] = []
            if render:
                if manual_quantity is None and manual_items is None and with_timesheet and "timesheet" in locals():
                    try:
                        rendering.render_timesheet(
                            user=user,
                            timesheet=timesheet,
                            out_dir=get_data_dir() / "Timesheets",
                            only_final=True,
                            language=language,
                        )
                    except Exception as ex:
                        logger.error(f"Error rendering timesheet for {project.title}: {ex}")
                        logger.exception(ex)
                        render_warnings.append(_pdf_failure("Timesheet", ex))

                resolved_template = template_name or DEFAULT_INVOICE_TEMPLATE
                if not template_name:
                    tmpl_result = self._preferences_intent.get_preferred_invoice_template()
                    if tmpl_result.was_intent_successful and tmpl_result.data:
                        resolved_template = tmpl_result.data

                logo_result = self._preferences_intent.get_include_logo()
                resolved_include_logo = (
                    logo_result.data if logo_result.was_intent_successful and logo_result.data is not None else True
                )

                due_date_result = self._preferences_intent.get_include_due_date()
                resolved_include_due_date = (
                    due_date_result.data
                    if due_date_result.was_intent_successful and due_date_result.data is not None
                    else True
                )

                sig_result = self._preferences_intent.get_include_signature()
                resolved_include_signature = (
                    sig_result.data if sig_result.was_intent_successful and sig_result.data is not None else True
                )

                qr_result = self._preferences_intent.get_include_qr_code()
                resolved_include_qr_code = (
                    qr_result.data if qr_result.was_intent_successful and qr_result.data is not None else False
                )

                gap = _e_invoice_gap(invoice, user, e_invoice_profile)
                if gap:
                    render_warnings.append(gap)
                    e_invoice_profile = None
                try:
                    rendering.render_invoice(
                        user=user,
                        invoice=invoice,
                        out_dir=get_data_dir() / "Invoices",
                        template_name=resolved_template,
                        only_final=True,
                        language=language,
                        e_invoice_profile=e_invoice_profile,
                        include_logo=resolved_include_logo,
                        include_due_date=resolved_include_due_date,
                        include_signature=resolved_include_signature,
                        include_qr_code=resolved_include_qr_code,
                        accent_color=user.accent_color or "",
                    )
                except Exception as ex:
                    logger.error(f"Error rendering invoice for {project.title}: {ex}")
                    logger.exception(ex)
                    render_warnings.append(_pdf_failure("Invoice", ex))

            self._invoicing_data_source.save_invoice(invoice)
            warning_msg = "; ".join(dict.fromkeys(render_warnings))
            return IntentResult(
                was_intent_successful=True,
                data=invoice,
                warning=warning_msg,
            )
        except Exception as ex:
            logger.error(f"Failed to create invoice for {project.title}: {ex}")
            logger.exception(ex)
            return IntentResult(
                was_intent_successful=False,
                error_msg="The invoice could not be created because of an unexpected error. Details are in the application log.",
            )

    def _create_reminder(
        self,
        invoice_id: int,
        reminder_date: date,
        new_due_date: date,
        reminder_fee: Optional[Decimal] = None,
        render: bool = True,
        language: Optional[str] = None,
        template_name: Optional[str] = None,
    ) -> IntentResult[Invoice]:
        """Create a payment reminder for an overdue invoice or previous reminder.

        Its number follows the highest one among the invoice's reminders,
        whichever document it is created from: two with the same number would
        share one PDF file. A cancelled reminder keeps its number and its file.

        The reminder is written in *language*, by default the client's.
        """
        result = self._invoicing_data_source.get_invoice_by_id(invoice_id)
        if not result.was_intent_successful or not result.data:
            return IntentResult(was_intent_successful=False, error_msg="Invoice not found.")
        predecessor = result.data

        # Walk to root via explicit queries to avoid DetachedInstanceError
        root = predecessor
        while root.reminder_for_id is not None:
            parent_result = self._invoicing_data_source.get_invoice_by_id(root.reminder_for_id)
            if not parent_result.was_intent_successful or not parent_result.data:
                break
            root = parent_result.data

        if predecessor.paid:
            return IntentResult(
                was_intent_successful=False,
                error_msg="Cannot create a reminder for a paid invoice.",
            )
        # A cancelled invoice is owed no more, whichever reminder of it is chased.
        if root.cancelled:
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"Invoice {root.number} is cancelled. Restore it first if the client still owes it.",
            )
        if predecessor.cancelled:
            return IntentResult(
                was_intent_successful=False,
                error_msg="Cannot create a reminder for a cancelled invoice.",
            )
        language = language or _document_language(predecessor.client)

        try:
            user = self._user_data_source.get_user()
            chain = self._invoicing_data_source.get_reminder_chain(invoice_id)
            if not chain.was_intent_successful:
                chain.log_message_if_any()
                return IntentResult(
                    was_intent_successful=False,
                    error_msg="The reminder could not be created. Details are in the application log.",
                )
            new_level = max(inv.reminder_level for inv in chain.data) + 1

            items = [
                InvoiceItem(
                    start_date=item.start_date,
                    end_date=item.end_date,
                    quantity=item.quantity,
                    unit=item.unit,
                    unit_price=item.unit_price,
                    description=item.description,
                    VAT_rate=item.VAT_rate,
                    VAT_category=item.VAT_category,
                )
                for item in root.items
            ]

            reminder = Invoice(
                document_type="reminder",
                date=reminder_date,
                number=predecessor.number,
                contract_id=predecessor.contract_id,
                project_id=predecessor.project_id,
                reminder_for_id=predecessor.id,
                reminder_level=new_level,
                reminder_fee=reminder_fee,
                reminder_due_date=new_due_date,
                items=items,
            )

            # Persist first so the reminder gets an id and relationships resolve
            self._invoicing_data_source.save_invoice(reminder)

            # Re-load from DB so all relationships (contract, project, etc.) are hydrated
            reload = self._invoicing_data_source.get_invoice_by_id(reminder.id)
            if reload.was_intent_successful and reload.data:
                reminder = reload.data

            render_warning = ""
            if render:
                resolved_template = template_name or DEFAULT_INVOICE_TEMPLATE
                if not template_name:
                    tmpl_result = self._preferences_intent.get_preferred_invoice_template()
                    if tmpl_result.was_intent_successful and tmpl_result.data:
                        resolved_template = tmpl_result.data

                logo_result = self._preferences_intent.get_include_logo()
                resolved_include_logo = (
                    logo_result.data if logo_result.was_intent_successful and logo_result.data is not None else True
                )

                due_date_result = self._preferences_intent.get_include_due_date()
                resolved_include_due_date = (
                    due_date_result.data
                    if due_date_result.was_intent_successful and due_date_result.data is not None
                    else True
                )

                sig_result = self._preferences_intent.get_include_signature()
                resolved_include_signature = (
                    sig_result.data if sig_result.was_intent_successful and sig_result.data is not None else True
                )

                qr_result = self._preferences_intent.get_include_qr_code()
                resolved_include_qr_code = (
                    qr_result.data if qr_result.was_intent_successful and qr_result.data is not None else False
                )

                try:
                    rendering.render_invoice(
                        user=user,
                        invoice=reminder,
                        out_dir=get_data_dir() / "Invoices",
                        template_name=resolved_template,
                        only_final=True,
                        language=language,
                        include_logo=resolved_include_logo,
                        include_due_date=resolved_include_due_date,
                        include_signature=resolved_include_signature,
                        include_qr_code=resolved_include_qr_code,
                        accent_color=user.accent_color or "",
                    )
                    self._invoicing_data_source.save_invoice(reminder)
                except Exception as ex:
                    logger.error(f"Error rendering reminder: {ex}")
                    logger.exception(ex)
                    render_warning = _pdf_failure("Reminder", ex)

            # Final re-load for clean RPC serialization
            final = self._invoicing_data_source.get_invoice_by_id(reminder.id)
            if final.was_intent_successful and final.data:
                reminder = final.data

            return IntentResult(
                was_intent_successful=True,
                data=reminder,
                warning=render_warning,
            )
        except Exception as ex:
            logger.error(f"Failed to create reminder: {ex}")
            logger.exception(ex)
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"Failed to create reminder: {ex}",
            )

    def send_reminder_by_mail(self, invoice: Invoice) -> IntentResult[None]:
        """Compose and open a reminder email in the user's mail client."""
        invoice_path = get_data_dir() / "Invoices" / invoice.file_name
        if not invoice.rendered:
            return IntentResult(
                was_intent_successful=False,
                error_msg="The reminder has not been rendered.",
            )
        if not invoice_path.exists():
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"The reminder file {invoice_path} does not exist.",
            )
        try:
            user = self._user_data_source.get_user()
            with use_language(_document_language(invoice.client)):
                email = invoicing.generate_invoice_email(invoice, user)
            if email is None:
                return IntentResult(
                    was_intent_successful=False,
                    error_msg=invoice.client.missing_invoice_email()
                    if invoice.client
                    else "This invoice has no contract, so Tuttle doesn't know whom to send it to.",
                )
            mail.compose_email(
                to=email["recipient"],
                subject=email["subject"],
                body=email["body"],
                attachment_paths=[invoice_path],
            )
            return IntentResult(was_intent_successful=True)
        except Exception as ex:
            logger.error(f"Error sending reminder by mail: {ex}")
            logger.exception(ex)
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"Failed to send the reminder by mail: {ex}",
            )

    def send_invoice_by_mail(self, invoice: Invoice) -> IntentResult[None]:
        """attempts to trigger the mail client to send the intent as attachment"""
        invoice_path = get_data_dir() / "Invoices" / invoice.file_name
        if not invoice.rendered:
            return IntentResult(
                was_intent_successful=False,
                error_msg="The invoice has not been rendered.",
            )
        if not invoice_path.exists():
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"The invoice file {invoice_path} does not exist.",
            )
        try:
            user = self._user_data_source.get_user()
            with use_language(_document_language(invoice.client)):
                email = invoicing.generate_invoice_email(invoice, user)
            if email is None:
                return IntentResult(
                    was_intent_successful=False,
                    error_msg=invoice.client.missing_invoice_email()
                    if invoice.client
                    else "This invoice has no contract, so Tuttle doesn't know whom to send it to.",
                )
            mail.compose_email(
                to=email["recipient"],
                subject=email["subject"],
                body=email["body"],
                attachment_paths=[invoice_path],
            )
            if not invoice.sent:
                invoice.sent = True
                invoice.sent_date = date.today()
                self._invoicing_data_source.save_invoice(invoice)

            return IntentResult(
                was_intent_successful=True,
            )
        except Exception as ex:
            logger.error(f"Error sending invoice by mail: {ex}")
            logger.exception(ex)
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"Failed to send the invoice by mail: {ex}",
            )

    def toggle_invoice_sent_status(self, invoice: Invoice) -> IntentResult[Invoice]:
        """
        Toggles the "sent" status of an invoice and updates it in the data source.

        Parameters:
            invoice (Invoice):
                The invoice object whose "sent" status will be toggled.

        Returns:
            IntentResult[Invoice]:
                An IntentResult object containing the updated invoice, or old invoice if update was not successful.
        """
        try:
            invoice.sent = not invoice.sent
            invoice.sent_date = date.today() if invoice.sent else None
            self._invoicing_data_source.save_invoice(invoice)
            return IntentResult(
                was_intent_successful=True,
                data=invoice,
            )
        except Exception as ex:
            logger.error(f"Error toggling invoice sent status: {ex}")
            logger.exception(ex)
            return IntentResult(
                was_intent_successful=False,
                error_msg=(
                    "The sent status could not be changed because of an unexpected error. Details are in the application log."
                ),
            )

    def toggle_invoice_paid_status(self, invoice: Invoice, paid_date: Optional[date] = None) -> IntentResult[Invoice]:
        """Toggle paid status; a newly paid invoice is paid on *paid_date*, default today."""
        return self._set_paid(invoice, not invoice.paid, paid_date or date.today())

    def _set_paid(self, invoice: Invoice, new_paid: bool, paid_date: date) -> IntentResult[Invoice]:
        """Set paid status and payment date. Propagates across reminder and deposit chains."""
        try:
            on = paid_date if new_paid else None
            chain_result = self._invoicing_data_source.get_reminder_chain(invoice.id)
            chain = chain_result.data if chain_result.was_intent_successful and chain_result.data else []
            if chain:
                for inv in chain:
                    fresh = self._invoicing_data_source.get_invoice_by_id(inv.id)
                    if fresh.was_intent_successful and fresh.data:
                        fresh.data.paid, fresh.data.paid_date = new_paid, on
                        self._invoicing_data_source.save_invoice(fresh.data)
            else:
                invoice.paid, invoice.paid_date = new_paid, on
                self._invoicing_data_source.save_invoice(invoice)

            # Settling the Schlussrechnung settles the whole contract: its
            # remaining balance is what is left after the deposits, so a paid
            # final invoice means every deposit in the chain was paid too, also
            # when the payment came in on a reminder for it.
            # A cancelled deposit was never charged, so it stays unpaid.
            head = chain[0] if chain else invoice
            if head.is_final_invoice and new_paid:
                reload = self._invoicing_data_source.get_invoice_by_id(head.id)
                final = reload.data if reload.was_intent_successful and reload.data else head
                for dep in final.deposits:
                    if dep.cancelled:
                        continue
                    dep_fresh = self._invoicing_data_source.get_invoice_by_id(dep.id)
                    if dep_fresh.was_intent_successful and dep_fresh.data and not dep_fresh.data.paid:
                        dep_fresh.data.paid, dep_fresh.data.paid_date = True, paid_date
                        self._invoicing_data_source.save_invoice(dep_fresh.data)

            result = self._invoicing_data_source.get_invoice_by_id(invoice.id)
            return IntentResult(
                was_intent_successful=True,
                data=result.data if result.was_intent_successful else invoice,
            )
        except Exception as ex:
            logger.error(f"Error toggling invoice paid status: {ex}")
            logger.exception(ex)
            return IntentResult(
                was_intent_successful=False,
                error_msg=(
                    "The paid status could not be changed because of an unexpected error. Details are in the application log."
                ),
            )

    def toggle_invoice_cancelled_status(self, invoice: Invoice) -> IntentResult[Invoice]:
        """Toggle cancelled status. Propagates from an invoice to its reminders.

        A cancelled invoice is owed no more, so its reminders are void with it
        and come back when it is restored. A reminder can be cancelled on its
        own, but not restored while its invoice is cancelled.
        """
        new_cancelled = not invoice.cancelled
        if invoice.is_deposit and new_cancelled and invoice.deposit_for_id is not None:
            # The final invoice deducts this deposit. Voided on its own, the deposit
            # would stay deducted there and the client would be asked for too little.
            final = self._invoicing_data_source.get_invoice_by_id(invoice.deposit_for_id).data
            if final is not None and not final.cancelled:
                return IntentResult(
                    was_intent_successful=False,
                    error_msg=(
                        f"Deposit invoice {invoice.number} is settled by final invoice {final.number}. "
                        "Cancel the final invoice first, then the deposit."
                    ),
                )
        chain_result = self._invoicing_data_source.get_reminder_chain(invoice.id)
        chain = chain_result.data if chain_result.was_intent_successful and chain_result.data else [invoice]
        head = chain[0]
        if invoice.is_reminder:
            if not new_cancelled and head.id != invoice.id and head.cancelled:
                return IntentResult(
                    was_intent_successful=False,
                    error_msg=f"Invoice {head.number} is cancelled. Restore the invoice to restore its reminders.",
                )
            chain = [invoice]
        try:
            for inv in chain:
                fresh = self._invoicing_data_source.get_invoice_by_id(inv.id)
                if fresh.was_intent_successful and fresh.data:
                    fresh.data.cancelled = new_cancelled
                    self._invoicing_data_source.save_invoice(fresh.data)
            if invoice.is_deposit or invoice.is_final_invoice:
                self._invoicing_data_source.reconcile_milestones_invoiced(invoice.contract_id)
            warnings = []
            if invoice.is_deposit and invoice.deposit_for_id is not None:
                warnings = self._render_settlement_again(invoice.deposit_for_id)
            result = self._invoicing_data_source.get_invoice_by_id(invoice.id)
            return IntentResult(
                was_intent_successful=True,
                data=result.data if result.was_intent_successful and result.data else invoice,
                warning="; ".join(warnings),
            )
        except Exception as ex:
            logger.error(f"Error toggling invoice cancelled status: {ex}")
            logger.exception(ex)
            return IntentResult(
                was_intent_successful=False,
                error_msg=(
                    "The invoice could not be cancelled or restored because of an unexpected error. "
                    "Details are in the application log."
                ),
            )

    def render_timesheet_for_invoice(self, id) -> IntentResult[Invoice]:
        """Post-hoc render of the timesheet PDF for an existing invoice.

        Used when the user opted out of timesheet rendering at create time
        and later requests it from the Timesheet tab.  Fails gracefully for
        manual invoices (no linked timesheet) and for reminders.
        """
        result = self._invoicing_data_source.get_invoice_by_id(int(id))
        if not result.was_intent_successful or not result.data:
            return IntentResult(was_intent_successful=False, error_msg="Invoice not found")
        invoice = result.data
        if invoice.is_reminder:
            return IntentResult(
                was_intent_successful=False,
                error_msg="Reminders do not have timesheets.",
            )
        if not invoice.timesheets:
            return IntentResult(
                was_intent_successful=False,
                error_msg="This invoice has no linked timesheet.",
            )
        try:
            user = self._user_data_source.get_user()
            timesheet = invoice.timesheets[0]
            rendering.render_timesheet(
                user=user,
                timesheet=timesheet,
                out_dir=get_data_dir() / "Timesheets",
                only_final=True,
                language=_document_language(invoice.client),
            )
            self._invoicing_data_source.save_timesheet(timesheet)
            reload = self._invoicing_data_source.get_invoice_by_id(invoice.id)
            return IntentResult(
                was_intent_successful=True,
                data=reload.data if reload.was_intent_successful else invoice,
            )
        except rendering.PdfEngineUnavailable as ex:
            return IntentResult(was_intent_successful=False, error_msg=str(ex))
        except Exception as ex:
            logger.error(f"Error rendering timesheet for invoice {id}: {ex}")
            logger.exception(ex)
            return IntentResult(
                was_intent_successful=False,
                error_msg=_pdf_failure("Timesheet", ex),
            )
