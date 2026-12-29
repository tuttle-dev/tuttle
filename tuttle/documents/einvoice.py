"""Electronic invoice generation via ZUGFeRD / Factur-X (python-drafthorse)."""

import functools
import gettext
import os
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO
from typing import Optional

import pycountry
from drafthorse.models.accounting import ApplicableTradeTax, BillingSpecifiedPeriod
from drafthorse.models.document import Document
from drafthorse.models.party import TaxRegistration
from drafthorse.models.payment import PaymentMeans, PaymentTerms
from drafthorse.models.tradelines import LineItem
from drafthorse.pdf import attach_xml
from loguru import logger
from pypdf import PdfWriter
from pypdf.generic import NameObject, create_string_object

from ..currency import convert, default_currency
from ..i18n import _, ngettext
from ..model import CENT, Client, Invoice, TaxCategory, User, normalize_tax_category, round_money
from ..tax import get_tax_system

# -- Helpers ------------------------------------------------------------------

UNIT_CODE_MAP = {
    "hour": "HUR",
    "day": "DAY",
    "month": "MON",
    "unit": "C62",
    "piece": "C62",
    "minute": "MIN",
    # Lump-sum lines: a fixed-price total or a flat contract charge. UN/ECE
    # has no "lump sum" code, so they bill as one countable unit.
    "flat": "C62",
    "fixed_price": "C62",
}


def unit_to_unece(unit: str) -> str:
    """Map Tuttle time-unit strings to UN/ECE Recommendation 20 codes."""
    key = unit.lower().rstrip("s")
    code = UNIT_CODE_MAP.get(key)
    if code is None:
        logger.warning(f"Unknown unit '{unit}', falling back to C62 (unit)")
        return "C62"
    return code


def country_to_iso(name: str) -> Optional[str]:
    """The ISO 3166-1 alpha-2 code of a country, or None if *name* names none.

    Takes an ISO code or a name pycountry knows ("DE", "DEU", "Germany",
    "Czechia"), or the country's name in a language pycountry translates it
    into ("Deutschland", "Schweiz", "Česko"). Nothing is guessed: a misspelt
    or ambiguous name gives None.
    """
    name = (name or "").strip()
    if not name:
        return None
    try:
        return pycountry.countries.lookup(name).alpha_2
    except LookupError:
        pass
    key = name.casefold()
    return _ENGLISH_ALIASES.get(key) or _local_country_names().get(key)


# Everyday English names pycountry does not know, including the operating-country list's "Turkey".
_ENGLISH_ALIASES = {
    "turkey": "TR",
    "uk": "GB",
    "great britain": "GB",
    "britain": "GB",
    "england": "GB",
    "scotland": "GB",
    "wales": "GB",
    "northern ireland": "GB",
}


@functools.cache
def _local_country_names() -> dict[str, str]:
    """ISO codes by country name in every language pycountry has, casefolded.

    A name that two languages give to different countries is left out.
    """
    codes: dict[str, set[str]] = {}
    for language in os.listdir(pycountry.LOCALES_DIR):
        try:
            translation = gettext.translation("iso3166-1", pycountry.LOCALES_DIR, languages=[language])
        except OSError:
            continue
        for country in pycountry.countries:
            for field in ("name", "official_name", "common_name"):
                english = getattr(country, field, None)
                if english:
                    codes.setdefault(translation.gettext(english).strip().casefold(), set()).add(country.alpha_2)
    return {name: found.pop() for name, found in codes.items() if len(found) == 1}


def _country_code(country: str) -> str:
    """BT-40 / BT-55: the ISO code of an address's country. See `missing_details`."""
    code = country_to_iso(country)
    if code is None:
        raise ValueError(f"The country '{country}' is not recognised.")
    return code


def _rate_to_percent(vat_rate: Decimal) -> Decimal:
    """Convert a VAT rate fraction (0–1) to a plain xs:decimal-safe percentage.

    Decimal arithmetic can produce scientific notation (e.g. 0E-10) for zero,
    which xs:decimal rejects. Always return Decimal("0") for zero rates.
    """
    pct = vat_rate * 100
    return Decimal("0") if pct == 0 else pct


def _amount(value) -> Decimal:
    """A monetary amount with exactly two decimals, as EN16931 requires (BR-DEC).

    The model already rounds every amount to the cent; this also fixes the
    notation, so 0 becomes 0.00 and a value read back from the database as
    5000.0000000000 becomes 5000.00.
    """
    return round_money(value)


def _price(value) -> Decimal:
    """BT-146 item net price: two decimals, or up to four when the price has them.

    EN16931 sets no decimal limit on prices, so a sub-cent price is kept
    rather than rounded to the cent.
    """
    price = Decimal(str(value)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    cents = price.quantize(CENT)
    return cents if cents == price else price.normalize()


def _quantity(value) -> Decimal:
    """BT-129 invoiced quantity with at most four decimals and no trailing zeros: 8, 0.5, 1.3333."""
    quantity = Decimal(str(value)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    if quantity == quantity.to_integral_value():
        return quantity.quantize(Decimal("1"))
    return quantity.normalize()


def _set_period(period: BillingSpecifiedPeriod, start: date, end: date) -> None:
    """BG-14 / BG-26: the first and the last day of the work."""
    period.start = start
    period.end = end


#: BT-121 exemption reason code required by EN16931 BR-O-10 (BT-120 carries the text).
VATEX_OUTSIDE_SCOPE = "VATEX-EU-O"


def _tax_currency(user: User) -> str:
    """The currency VAT is accounted in — the operating country's tax currency. See `missing_details`."""
    if not user.operating_country:
        raise ValueError("The operating country is not set, so the currency VAT is accounted in is unknown.")
    try:
        return get_tax_system(user.operating_country).currency
    except NotImplementedError:
        # No tax model: VAT is accounted in the country's own currency.
        return default_currency(user.operating_country)


def _vat_in_tax_currency(invoice: Invoice, total_tax: Decimal, currency: str, tax_currency: str) -> Decimal:
    """BT-111 — the invoice's VAT total expressed in the accounting currency.

    For the cases Tuttle supports (reverse charge, outside scope) a foreign-
    currency invoice carries no VAT, so this is zero and needs no rate at all.
    """
    if not total_tax:
        return Decimal("0.00")
    converted = convert(total_tax, currency, tax_currency, invoice.date)
    if converted is None:
        raise ValueError(
            f"Invoice {invoice.number or invoice.id} carries VAT in {currency} but "
            f"the {currency}/{tax_currency} rate for {invoice.date:%Y-%m} could not "
            "be resolved, so BT-111 cannot be computed."
        )
    return converted


# -- Schema name mapping ------------------------------------------------------

ZUGFERD_SCHEMAS = {
    "EN16931": "FACTUR-X_EN16931",
    "EXTENDED": "FACTUR-X_EXTENDED",
    "BASIC": "FACTUR-X_BASIC",
    "MINIMUM": "FACTUR-X_MINIMUM",
    # XRechnung only adds rules to EN 16931, so it has no schema of its own.
    "XRECHNUNG": "FACTUR-X_EN16931",
}

GUIDELINE_IDS = {
    "EN16931": "urn:cen.eu:en16931:2017",
    "EXTENDED": "urn:cen.eu:en16931:2017#conformant#urn:factur-x.eu:1p0:extended",
    "BASIC": "urn:cen.eu:en16931:2017#compliant#urn:factur-x.eu:1p0:basic",
    "MINIMUM": "urn:factur-x.eu:1p0:minimum",
    "XRECHNUNG": "urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0",
}

#: BT-23, which XRechnung requires: the Peppol process for an invoice that is sent to be paid.
BUSINESS_PROCESS = "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"


# -- Supported document types --------------------------------------------------


def unsupported_reason(invoice: Invoice) -> Optional[str]:
    """Why *invoice* cannot be expressed as ZUGFeRD XML, or None if it can.

    Deposit invoices use type code 386 (prepayment), or 380 in an XRechnung,
    which has no code for them; final invoices use 380
    with BT-113 (prepaid amount) to deduct what the deposits already billed.
    Payment reminders are not invoices in the EN 16931 sense and are excluded.
    """
    if invoice.is_reminder:
        return "a payment reminder is not an invoice in the EN16931 sense"
    return None


def _address_owner(client: Client) -> str:
    """Whose address an invoice to *client* goes to: the invoicing contact's name, or the client's."""
    contact = client.invoice_recipient_contact
    return contact.name if contact and contact.address and contact.name else client.name


def _has_country_prefix(vat_number: str) -> bool:
    """BR-CO-09: whether a VAT number starts with the code of its country ("EL" for Greece, "XI" for Northern Ireland)."""
    prefix = vat_number[:2]
    return prefix in ("EL", "XI") or (prefix.isupper() and pycountry.countries.get(alpha_2=prefix) is not None)


def _missing_for_xrechnung(invoice: Invoice, user: User) -> list[str]:
    """What to add before *invoice* is a valid XRechnung.

    XRechnung makes mandatory what EN 16931 leaves open, and authorities reject
    an invoice without it.
    """
    contract = invoice.contract
    client = contract.client
    contact = client.invoice_recipient_contact
    address = client.invoice_recipient_address
    payee = contract.bank_account or user.bank_account
    tax_id = user.tax_number if invoice.is_outside_scope else user.VAT_number or user.tax_number
    required = (
        # BT-10
        (client.buyer_reference, f"Add the buyer reference (Leitweg-ID) of {client.name}."),
        # BT-49, the buyer's electronic address
        (contact and contact.email, client.missing_invoice_email()),
        # BR-DE-8, BR-DE-9
        (address and address.city and address.postal_code, f"Add the postal code and city of {_address_owner(client)}."),
        # BR-DE-6, BR-DE-7
        (user.phone_number, "Add your phone number."),
        (user.email, "Add your email address."),
        # BR-DE-3, BR-DE-4
        (user.address and user.address.city and user.address.postal_code, "Add your postal code and city."),
        # BR-DE-16, BR-CO-26
        (tax_id, "Add your tax number." if invoice.is_outside_scope else "Add your VAT number or tax number."),
        # BR-DE-1
        (payee and payee.IBAN, "Add your bank account."),
        # BR-CO-25
        (contract.term_of_payment is not None, f"Add a term of payment to the contract {contract.title}."),
    )
    corrections = [
        correction for present, correction in required if not (present.strip() if isinstance(present, str) else present)
    ]
    if not invoice.is_outside_scope:  # BR-O-02 keeps the VAT numbers out otherwise
        for vat_number, whose in (
            (user.VAT_number, "your VAT number"),
            (client.vat_number, f"the VAT number of {client.name}"),
        ):
            if vat_number and not _has_country_prefix(vat_number):
                corrections.append(f"Correct {whose}: '{vat_number}' does not start with a country code such as DE.")
    return corrections


def missing_details(invoice: Invoice, user: User, profile: str = "EN16931") -> Optional[str]:
    """What to correct before *invoice* can carry e-invoice XML of *profile*, or None.

    The XML states each party's country as an ISO code (BT-40, BT-55) and the
    currency VAT is accounted in, which is the operating country's (BT-6).
    Tuttle guesses none of them. An XRechnung needs more, see
    `_missing_for_xrechnung`.
    """
    corrections = _missing_for_xrechnung(invoice, user) if profile == "XRECHNUNG" else []
    if not user.operating_country:
        corrections.append("Add your operating country.")
    client = invoice.contract.client
    name = _address_owner(client)
    owner = f"{name}'" if name.endswith("s") else f"{name}'s"
    for address, whose in ((user.address, "your"), (client.invoice_recipient_address, owner)):
        if not address:
            continue
        country = (address.country or "").strip()
        if not country:
            corrections.append(f"Add the country of {whose} address.")
        elif country_to_iso(country) is None:
            corrections.append(f"Correct the country of {whose} address: '{country}' is not recognised.")
    return " ".join(corrections) or None


# -- Core builder -------------------------------------------------------------


def build_zugferd_document(
    invoice: Invoice,
    user: User,
    profile: str = "EN16931",
) -> Document:
    """Build a drafthorse Document from a Tuttle Invoice.

    Free text such as the payment terms is written in the current document
    language (see ``i18n.use_language``).

    Args:
        invoice: A Tuttle Invoice with loaded relationships (contract, items, project).
        user: The freelancer / seller.
        profile: ZUGFeRD profile level (EN16931, EXTENDED, BASIC, MINIMUM, XRECHNUNG).

    Returns:
        A drafthorse Document ready for serialization.
    """
    contract = invoice.contract
    client = contract.client

    doc = Document()
    guideline_id = GUIDELINE_IDS.get(profile, GUIDELINE_IDS["EN16931"])
    doc.context.guideline_parameter.id = guideline_id
    is_xrechnung = profile == "XRECHNUNG"
    if is_xrechnung:
        doc.context.business_parameter.id = BUSINESS_PROCESS

    # -- Header ---------------------------------------------------------------
    doc.header.id = invoice.number or str(invoice.id)
    # BR-DE-17: XRechnung has no code for a prepayment invoice.
    doc.header.type_code = "386" if invoice.is_deposit and not is_xrechnung else "380"
    doc.header.issue_date_time = invoice.date

    is_minimum = profile == "MINIMUM"
    # BASIC and MINIMUM have no place for a party's contact (BG-6, BG-9).
    has_contacts = profile not in ("BASIC", "MINIMUM")
    # BR-O-11/12: category O never coexists with another category on one invoice.
    outside_scope = invoice.is_outside_scope

    if client.buyer_reference:
        doc.trade.agreement.buyer_reference = client.buyer_reference

    # -- Seller (User) --------------------------------------------------------
    doc.trade.agreement.seller.name = user.name
    if has_contacts:
        doc.trade.agreement.seller.contact.person_name = user.name
        if user.phone_number:
            doc.trade.agreement.seller.contact.telephone.number = user.phone_number
        if user.email:
            doc.trade.agreement.seller.contact.email.address = user.email
    if user.address:
        if not is_minimum:
            doc.trade.agreement.seller.address.line_one = f"{user.address.street} {user.address.number}".strip()
            doc.trade.agreement.seller.address.city_name = user.address.city
            doc.trade.agreement.seller.address.postcode = user.address.postal_code
        doc.trade.agreement.seller.address.country_id = _country_code(user.address.country)
    # BR-O-02 forbids the seller VAT identifier on invoices outside the scope of
    # tax. §14 UStG still wants an identifier, so fall back to the tax number,
    # which CII carries under a different scheme ("FC", Steuernummer).
    if outside_scope:
        if user.tax_number:
            doc.trade.agreement.seller.tax_registrations.add(TaxRegistration(id=("FC", user.tax_number)))
        else:
            logger.warning(
                "Invoice is outside the scope of VAT but the user has no tax "
                "number; the e-invoice will carry no seller tax identifier."
            )
    elif user.VAT_number:
        doc.trade.agreement.seller.tax_registrations.add(TaxRegistration(id=("VA", user.VAT_number)))
    elif user.tax_number:
        # No USt-IdNr yet: §14 UStG still needs an identifier, and FC (Steuernummer)
        # is legal on any invoice — unlike VA (BR-O-02).
        doc.trade.agreement.seller.tax_registrations.add(TaxRegistration(id=("FC", user.tax_number)))
    # BR-CO-26: a tax number under FC does not identify the seller. Without a VAT
    # number in the XML, it is the seller identifier (BT-29) as well.
    if user.tax_number and not is_minimum and (outside_scope or not user.VAT_number):
        doc.trade.agreement.seller.id = user.tax_number
    if user.email and not is_minimum:
        doc.trade.agreement.seller.electronic_address.uri_ID = ("EM", user.email)

    # -- Buyer (Client) -------------------------------------------------------
    # As on the PDF: the client is the buyer, and the invoicing contact is only
    # its contact person, though the invoice may go to the contact's address.
    doc.trade.agreement.buyer.name = client.name
    buyer_contact = client.invoice_recipient_contact
    if has_contacts and buyer_contact:
        if buyer_contact.name:
            doc.trade.agreement.buyer.contact.person_name = buyer_contact.name
        if buyer_contact.email:
            doc.trade.agreement.buyer.contact.email.address = buyer_contact.email
    if buyer_contact and buyer_contact.email and not is_minimum:
        doc.trade.agreement.buyer.electronic_address.uri_ID = ("EM", buyer_contact.email)
    buyer_address = client.invoice_recipient_address
    if buyer_address:
        if not is_minimum:
            doc.trade.agreement.buyer.address.line_one = f"{buyer_address.street} {buyer_address.number}".strip()
            doc.trade.agreement.buyer.address.city_name = buyer_address.city
            doc.trade.agreement.buyer.address.postcode = buyer_address.postal_code
        doc.trade.agreement.buyer.address.country_id = _country_code(buyer_address.country)
    buyer_vat = getattr(client, "vat_number", None)
    if buyer_vat and not outside_scope:  # BR-O-02
        doc.trade.agreement.buyer.tax_registrations.add(TaxRegistration(id=("VA", buyer_vat)))

    # -- Currency -------------------------------------------------------------
    currency = contract.currency or "EUR"
    doc.trade.settlement.currency_code = currency

    # -- Payment means (not in MINIMUM) ----------------------------------------
    # The bank account named on the contract takes precedence; otherwise the
    # user's default account (which ``User.bank_account`` resolves to).
    payee = contract.bank_account or user.bank_account
    if not is_minimum and payee and payee.IBAN:
        pm = PaymentMeans()
        pm.type_code = "58"  # SEPA credit transfer
        pm.payee_account.iban = payee.IBAN
        if payee.BIC and profile not in ("BASIC",):
            pm.payee_institution.bic = payee.BIC
        doc.trade.settlement.payment_means.add(pm)

    # -- Line items & tax (not in MINIMUM) -------------------------------------
    # Every amount comes from the model, already rounded to the cent, so the
    # EN16931 sums (BR-CO-10 to BR-CO-17) hold exactly and the grand total is
    # the total on the PDF.
    if not is_minimum:
        for idx, item in enumerate(invoice.items, start=1):
            li = LineItem()
            li.document.line_id = str(idx)
            li.product.name = item.description or _("Item {n}", n=idx)

            unit_code = unit_to_unece(item.unit)
            category = normalize_tax_category(item.VAT_category).value

            li.agreement.net.amount = _price(item.unit_price)
            li.agreement.net.basis_quantity = (Decimal("1"), unit_code)
            li.delivery.billed_quantity = (_quantity(item.quantity), unit_code)
            li.settlement.trade_tax.type_code = "VAT"
            li.settlement.trade_tax.category_code = category
            # BR-O-05: an outside-scope line carries no rate at all.
            if category != TaxCategory.outside_scope.value:
                li.settlement.trade_tax.rate_applicable_percent = _rate_to_percent(item.VAT_rate)
            li.settlement.monetary_summation.total_amount = _amount(item.subtotal)
            if item.start_date and item.end_date:
                _set_period(li.settlement.period, item.start_date, item.end_date)
            doc.trade.items.add(li)

        # The time of supply (§ 14 Abs. 4 Nr. 6 UStG). Lump sums have no dates.
        dated = [item for item in invoice.items if item.start_date and item.end_date]
        if dated:
            _set_period(
                doc.trade.settlement.period,
                min(item.start_date for item in dated),
                max(item.end_date for item in dated),
            )

        # -- Tax summary ------------------------------------------------------
        # One breakdown per category and rate, not per rate alone: a zero-rated
        # line and an outside-scope line both sit at 0% but must not collapse
        # into one breakdown.
        for entry in invoice.vat_breakdown:
            trade_tax = ApplicableTradeTax()
            trade_tax.calculated_amount = _amount(entry.tax_amount)
            trade_tax.basis_amount = _amount(entry.taxable_amount)
            trade_tax.type_code = "VAT"
            trade_tax.category_code = entry.category.value
            if entry.category is TaxCategory.outside_scope:
                # BR-O-10 requires a reason; BR-48 exempts O from carrying a rate.
                trade_tax.exemption_reason_code = VATEX_OUTSIDE_SCOPE
                trade_tax.exemption_reason = _("Not subject to VAT")
                if is_xrechnung:  # BR-DE-14 wants the rate all the same
                    trade_tax.rate_applicable_percent = Decimal("0")
            else:
                trade_tax.rate_applicable_percent = _rate_to_percent(entry.rate)
            doc.trade.settlement.trade_tax.add(trade_tax)

    # -- Monetary summation ---------------------------------------------------
    line_total_sum = _amount(invoice.sum)
    total_tax = _amount(invoice.VAT_total)
    grand_total = line_total_sum + total_tax

    # BT-113: a final invoice (Schlussrechnung) states the full contract
    # amount then deducts the gross totals already billed as deposits.
    prepaid = Decimal("0.00")
    if invoice.is_final_invoice:
        prepaid = sum((_amount(d["gross"]) for d in invoice.deposit_deductions), Decimal("0.00"))
    due_amount = grand_total - prepaid

    if not is_minimum:
        doc.trade.settlement.monetary_summation.line_total = line_total_sum
        doc.trade.settlement.monetary_summation.charge_total = Decimal("0.00")
        doc.trade.settlement.monetary_summation.allowance_total = Decimal("0.00")
    doc.trade.settlement.monetary_summation.tax_basis_total = line_total_sum
    doc.trade.settlement.monetary_summation.tax_total = (total_tax, currency)

    # BT-6 / BT-111: when the invoice currency differs from the VAT accounting
    # currency, EN16931 requires the tax currency code and the VAT total in it.
    tax_currency = _tax_currency(user)
    if not is_minimum and tax_currency != currency:
        doc.trade.settlement.tax_currency_code = tax_currency
        doc.trade.settlement.monetary_summation.tax_total_other_currency.add(
            (
                _amount(_vat_in_tax_currency(invoice, total_tax, currency, tax_currency)),
                tax_currency,
            )
        )

    doc.trade.settlement.monetary_summation.grand_total = grand_total
    if prepaid and not is_minimum:
        doc.trade.settlement.monetary_summation.prepaid_total = prepaid
    doc.trade.settlement.monetary_summation.due_amount = due_amount

    # -- Payment terms (not in MINIMUM) ----------------------------------------
    # A term of 0 days is due on the invoice date. BR-CO-25 wants a due date or
    # terms whenever an amount is due.
    if not is_minimum and contract.term_of_payment is not None:
        terms = PaymentTerms()
        due_date = invoice.date + timedelta(days=contract.term_of_payment)
        terms.due = datetime(due_date.year, due_date.month, due_date.day, tzinfo=timezone.utc)
        terms.description = ngettext(
            "Net {days} day", "Net {days} days", contract.term_of_payment, days=contract.term_of_payment
        )
        doc.trade.settlement.terms.add(terms)

    return doc


def serialize_zugferd_xml(
    invoice: Invoice,
    user: User,
    profile: str = "EN16931",
    validate: bool = True,
) -> bytes:
    """Generate ZUGFeRD/Factur-X XML from a Tuttle Invoice.

    Args:
        invoice: A Tuttle Invoice with loaded relationships.
        user: The freelancer / seller.
        profile: ZUGFeRD profile level.
        validate: Whether to validate against XSD (raises on failure).

    Returns:
        The serialized XML as bytes.
    """
    doc = build_zugferd_document(invoice, user, profile=profile)
    schema = ZUGFERD_SCHEMAS.get(profile) if validate else None
    return doc.serialize(schema=schema)


def _attach(pdf: bytes, xml: bytes, profile: str) -> bytes:
    """Attach *xml* to *pdf* under the file name that ZUGFeRD sets for the profile.

    That is "xrechnung.xml" for XRechnung and "factur-x.xml" for all others.
    drafthorse always writes the latter, so it is replaced in the three places
    that state it: the list of files, the file's entry and the PDF's metadata.
    """
    result = attach_xml(pdf, xml)
    if profile != "XRECHNUNG":
        return result
    name = "xrechnung.xml"
    writer = PdfWriter(clone_from=BytesIO(result), keep_initial_header=True)
    root = writer.root_object
    root["/Names"]["/EmbeddedFiles"]["/Names"][0] = create_string_object(name)
    entry = root["/AF"][0].get_object()
    entry[NameObject("/F")] = entry[NameObject("/UF")] = create_string_object(name)
    metadata = root["/Metadata"]
    metadata.set_data(metadata.get_data().replace(b"factur-x.xml", name.encode()))
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def embed_zugferd_in_pdf(
    pdf_path: str,
    invoice: Invoice,
    user: User,
    profile: str = "EN16931",
) -> None:
    """Embed ZUGFeRD XML into an existing PDF file (in-place).

    Args:
        pdf_path: Path to the PDF file to augment.
        invoice: A Tuttle Invoice with loaded relationships.
        user: The freelancer / seller.
        profile: ZUGFeRD profile level.

    Raises:
        ValueError: If the invoice is of a document type the builder cannot
            represent faithfully (see `unsupported_reason`).
    """
    reason = unsupported_reason(invoice)
    if reason:
        raise ValueError(f"Cannot embed e-invoice XML for invoice {invoice.number or invoice.id}: {reason}.")
    xml = serialize_zugferd_xml(invoice, user, profile=profile)
    with open(pdf_path, "rb") as f:
        original_pdf = f.read()
    result_pdf = _attach(original_pdf, xml, profile)
    with open(pdf_path, "wb") as f:
        f.write(result_pdf)
    logger.info(f"Embedded ZUGFeRD ({profile}) XML into {pdf_path}")
