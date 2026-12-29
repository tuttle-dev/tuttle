"""Invoices and payment reminders as HTML and PDF."""

import functools
import glob
import shutil
from pathlib import Path
from typing import Optional

import jinja2
from babel.dates import format_date
from babel.numbers import format_currency, format_decimal
from loguru import logger
from segno.helpers import make_epc_qr

from ..i18n import _, babel_locale, fmt_quantity, ngettext, use_language
from ..model import BankAccount, Invoice, User, round_quantity
from .pdf import convert_html_to_pdf, document_environment, get_shared_template_path, get_template_path


def unit_label(raw_unit, quantity=None) -> str:
    """Name of an invoice item's unit (e.g. "hour") in the current language.

    When ``quantity`` is given, the form matches it as the invoice shows it,
    rounded to two decimals ("1 hour", "2 hours"). Plural spellings ("hours")
    are accepted, as in ``einvoice.unit_to_unece``. Unknown units pass through
    unchanged.
    """
    try:
        count = 1 if quantity is None else float(round_quantity(quantity))
    except TypeError, ValueError, ArithmeticError:
        count = 1
    unit = raw_unit.lower().replace(" ", "_").rstrip("s")
    if unit == "hour":
        return ngettext("hour", "hours", count)
    if unit == "day":
        return ngettext("day", "days", count)
    if unit == "piece":
        return ngettext("piece", "pieces", count)
    if unit == "flat":
        return _("flat")
    if unit == "fixed_price":
        return _("fixed price")
    return raw_unit


def generate_payment_qr(bank_account: Optional[BankAccount], invoice: Invoice) -> Optional[str]:
    """Generate a SEPA payment (EPC/Girocode) QR code for an invoice, if eligible.

    The code asks for the amount due, which on a final invoice, or a reminder for
    one, is what the deposits left.

    Returns an SVG data URI, or None if ``bank_account`` is missing or incomplete,
    the invoice isn't in EUR (the EPC QR format is SEPA-only), or nothing is due.
    """
    if bank_account is None or not (bank_account.BIC and bank_account.IBAN and bank_account.name):
        return None
    if invoice.currency != "EUR":
        return None
    amount_due = invoice.remaining_balance
    if amount_due <= 0:
        return None

    try:
        qr = make_epc_qr(
            name=bank_account.name,
            iban=bank_account.IBAN,
            amount=float(amount_due),
            text=invoice.number,
            bic=bank_account.BIC,
        )
    except ValueError as ex:
        logger.warning(f"Could not generate payment QR code for invoice {invoice.number}: {ex}")
        return None

    return qr.svg_data_uri(scale=4)


@functools.cache
def invoice_template_env(template_name: str, language: str, currency: str) -> jinja2.Environment:
    """Jinja environment for an invoice template, cached per language and currency.

    Cached because compiling the templates takes longer than rendering them;
    Jinja still reloads a template whose file has changed. The filters read the
    language when they run, but Jinja already applies them to constants
    (``"hour" | unit_label``) when it compiles. So the language is part of the
    key, and templates must be compiled inside ``use_language(language)``.
    """

    def as_currency(number):
        return format_currency(number, currency=currency, locale=babel_locale())

    def as_date(d):
        if d is None:
            return ""
        return format_date(d, format="long", locale=babel_locale())

    def as_date_short(d):
        if d is None:
            return ""
        return format_date(d, format="medium", locale=babel_locale())

    def as_percentage(number):
        return f"{format_decimal(number * 100, format='0.0', locale=babel_locale())} %"

    def as_quantity(number):
        return fmt_quantity(round_quantity(number), locale=babel_locale())

    template_env = document_environment(get_template_path(template_name), get_shared_template_path())
    template_env.filters["as_currency"] = as_currency
    template_env.filters["as_date"] = as_date
    template_env.filters["as_date_short"] = as_date_short
    template_env.filters["as_percentage"] = as_percentage
    template_env.filters["as_quantity"] = as_quantity
    template_env.filters["unit_label"] = unit_label
    return template_env


def render_invoice(
    user: User,
    invoice: Invoice,
    out_dir,
    document_format: str = "pdf",
    template_name: str = "invoice-modern",
    only_final: bool = False,
    language: str = "en",
    e_invoice_profile: Optional[str] = None,
    include_logo: bool = True,
    include_due_date: bool = True,
    include_signature: bool = True,
    include_qr_code: bool = False,
    accent_color: Optional[str] = None,
):
    """Render an Invoice using an HTML template.

    Args:
        user: The freelancer / app user.
        invoice: The invoice to render.
        out_dir: Output directory. If None, returns the raw HTML string.
        document_format: "pdf" or "html".
        template_name: Directory name under templates/ (e.g. "invoice-modern").
        only_final: Keep only the final output file and remove intermediates.
        language: Language of labels, dates and amounts, a key of ``i18n.SUPPORTED``.
        e_invoice_profile: If set, embed ZUGFeRD/Factur-X XML into the PDF.
            One of "EN16931", "EXTENDED", "BASIC", "MINIMUM", "XRECHNUNG", or None.
        include_qr_code: Whether to render a SEPA payment (EPC/Girocode) QR code in the
            payment section, when the invoice is in EUR and a complete bank account is set.
        accent_color: Hex color string (e.g. "#C8281E") to use as the invoice accent color.
            Falls back to the template's hardcoded default when None or empty.
    """
    with use_language(language):
        template_path = get_template_path(template_name)
        shared_path = get_shared_template_path()
        template_env = invoice_template_env(template_name, language, invoice.contract.currency)

        is_reminder = getattr(invoice, "is_reminder", False)
        reminder_title = ""
        if is_reminder:
            reminder_title = _("{n}. Payment Reminder", n=getattr(invoice, "reminder_level", 1))

        # Mirror the XML (einvoice.py): VAT number when it may appear and is set,
        # else the tax number, else nothing.
        if not invoice.is_outside_scope and user.VAT_number:
            seller_tax_id_label = _("VAT No.")
            seller_tax_id = user.VAT_number
        else:
            seller_tax_id_label = _("Tax No.")
            seller_tax_id = user.tax_number or ""

        # The bank account named on the contract takes precedence; without one the
        # user's default account is used.
        payee_account = (invoice.contract.bank_account if invoice.contract else None) or user.bank_account
        qr_code_data_uri = generate_payment_qr(payee_account, invoice) if include_qr_code else None

        # Deposit and final invoices are the two halves of one settlement: the
        # deposit states what share of the contract it bills, the final states the
        # whole contract and deducts every deposit already issued. A reminder for a
        # final invoice restates those deductions. All need the invoice fully
        # hydrated — callers render from a session-loaded instance.
        is_deposit = invoice.is_deposit
        is_final = invoice.is_final_invoice
        deposit_deductions = invoice.deposit_deductions
        remaining_balance = invoice.remaining_balance

        contract_title = ""
        contract_total = None
        milestone_title = ""
        milestone_percentage = None
        if invoice.contract:
            contract_title = invoice.contract.title or ""
            contract_total = invoice.contract.fixed_price
        if is_deposit and invoice.milestone is not None:
            milestone_title = invoice.milestone.title or ""
            milestone_percentage = invoice.milestone.percentage

        invoice_template = template_env.get_template("invoice.html")
        html = invoice_template.render(
            user=user,
            invoice=invoice,
            lang=language,
            seller_tax_id=seller_tax_id,
            seller_tax_id_label=seller_tax_id_label,
            is_reminder=is_reminder,
            reminder_title=reminder_title,
            is_deposit=is_deposit,
            is_final=is_final,
            deposit_deductions=deposit_deductions,
            remaining_balance=remaining_balance,
            contract_title=contract_title,
            contract_total=contract_total,
            milestone_title=milestone_title,
            milestone_percentage=milestone_percentage,
            notes=invoice.notes,
            include_logo=include_logo,
            include_due_date=include_due_date,
            include_signature=include_signature,
            qr_code_data_uri=qr_code_data_uri,
            accent_color=accent_color or "",
            bank_account=payee_account,
        )
        if out_dir is None:
            return html

        invoice_dir = Path(out_dir) / Path(invoice.prefix)
        invoice_dir.mkdir(parents=True, exist_ok=True)
        invoice_path = invoice_dir / Path(f"{invoice.prefix}.html")
        with open(invoice_path, "w", encoding="utf-8") as invoice_file:
            invoice_file.write(html)

        # Copy all CSS files and subdirectories from the template. Shared
        # stylesheets go first so a template's own rules can override them.
        for css in shared_path.glob("*.css"):
            shutil.copy(css, invoice_dir / css.name)
        for item in template_path.iterdir():
            dest = invoice_dir / item.name
            if item.is_file() and item.suffix == ".css":
                shutil.copy(item, dest)
            elif item.is_dir() and not item.name.startswith("."):
                shutil.copytree(item, dest, dirs_exist_ok=True)

        if document_format == "pdf":
            css_paths = [path for path in glob.glob(f"{invoice_dir}/**/*.css", recursive=True)]
            pdf_out = invoice_dir / Path(f"{invoice.prefix}.pdf")
            convert_html_to_pdf(
                in_path=str(invoice_path),
                css_paths=css_paths,
                out_path=pdf_out,
            )
            if e_invoice_profile:
                from .einvoice import embed_zugferd_in_pdf, unsupported_reason

                reason = unsupported_reason(invoice)
                if reason:
                    logger.warning(
                        f"Skipping e-invoice XML for {invoice.number or invoice.id}: {reason}. "
                        "The PDF is written without embedded XML."
                    )
                else:
                    embed_zugferd_in_pdf(
                        pdf_path=str(pdf_out),
                        invoice=invoice,
                        user=user,
                        profile=e_invoice_profile,
                    )
        if only_final:
            final_output_path = out_dir / Path(f"{invoice.prefix}.{document_format}")
            if document_format == "pdf":
                shutil.move(invoice_dir / Path(f"{invoice.prefix}.pdf"), final_output_path)
            else:
                shutil.move(invoice_dir / Path(f"{invoice.prefix}.html"), final_output_path)
            shutil.rmtree(invoice_dir)
    invoice.rendered = True
