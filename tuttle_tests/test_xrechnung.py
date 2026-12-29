"""The XRechnung profile writes a valid XRechnung, or says what is missing.

It had no schema of that name, so no invoice got a PDF, and its XML lacked what
XRechnung makes mandatory. The rules (BR-..., PEPPOL-...) are those of the
official KoSIT validator, configuration 3.0.2 of 2026-01-31.
"""

import datetime
import re
from decimal import Decimal

import pytest
from pypdf import PdfReader
from sqlmodel import Session, SQLModel, create_engine

from tuttle.app.core.abstractions import SQLModelDataSourceMixin
from tuttle.app.invoicing.intent import InvoicingIntent
from tuttle.app.preferences.options import PreferencesStorageKeys
from tuttle.documents.einvoice import missing_details, serialize_zugferd_xml
from tuttle.model import (
    Address,
    BankAccount,
    Client,
    Contact,
    Contract,
    Cycle,
    Invoice,
    InvoiceItem,
    Project,
    TaxCategory,
    User,
)
from tuttle.storage.app_db import AppDatabase
from tuttle.storage.data_dir import get_data_dir

DATE = datetime.date(2026, 2, 1)


def _user() -> User:
    """A seller with everything an XRechnung needs."""
    return User(
        name="Harry Tuttle",
        subtitle="Heating Engineer",
        email="mail@tuttle.example",
        phone_number="+49 30 1234567",
        VAT_number="DE123456789",
        tax_number="21/815/08150",
        operating_country="Germany",
        address=Address(street="Main Street", number="42", postal_code="10115", city="Berlin", country="Germany"),
        bank_accounts=[BankAccount(name="Business", IBAN="DE89370400440532013000", BIC="COBADEFFXXX")],
    )


def _contract() -> Contract:
    """A contract with an authority, with everything an XRechnung needs."""
    return Contract(
        title="Duct Inspection",
        client=Client(
            name="Ministry of Information",
            buyer_reference="04011000-12345-34",
            address=Address(street="Ministry Road", number="1", postal_code="53113", city="Bonn", country="Germany"),
            invoicing_contact=Contact(first_name="Jack", last_name="Lint", email="jack@ministry.example"),
        ),
        start_date=datetime.date(2026, 1, 10),
        rate=Decimal("80"),
        currency="EUR",
        VAT_rate=Decimal("0.19"),
        term_of_payment=14,
        billing_cycle=Cycle.monthly,
    )


def _invoice(contract: Contract, **kwargs) -> Invoice:
    """One line of work on *contract*."""
    item = InvoiceItem(quantity=8, unit="hour", unit_price=Decimal("80"), VAT_rate=Decimal("0.19"), description="Inspection")
    return Invoice(number="2026-02-01-01", date=DATE, contract=contract, items=[item], **kwargs)


def _outside_scope(invoice: Invoice) -> Invoice:
    """Turn *invoice* into one outside the scope of VAT."""
    for item in invoice.items:
        item.VAT_rate, item.VAT_category = Decimal("0"), TaxCategory.outside_scope
    return invoice


def _xml(invoice: Invoice, user: User) -> str:
    """The schema-checked XRechnung XML."""
    return serialize_zugferd_xml(invoice, user, profile="XRECHNUNG").decode("utf-8")


def _group(xml: str, tag: str) -> str:
    """The first *tag* element of the XML."""
    return re.search(rf"<ram:{tag}>.*?</ram:{tag}>", xml, re.S).group(0)


class TestTheXML:
    """What XRechnung makes mandatory on top of EN 16931."""

    def test_names_the_standard_and_the_process(self):
        """BT-24 selects the validator's XRechnung rules; BT-23 is PEPPOL-EN16931-R001."""
        xml = _xml(_invoice(_contract()), _user())
        assert "<ram:ID>urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0</ram:ID>" in xml
        assert "<ram:ID>urn:fdc:peppol.eu:2017:poacc:billing:01:1.0</ram:ID>" in xml

    def test_carries_the_buyer_reference(self):
        """BT-10, BR-DE-15."""
        assert "<ram:BuyerReference>04011000-12345-34</ram:BuyerReference>" in _xml(_invoice(_contract()), _user())

    def test_carries_the_seller_contact(self):
        """BG-6 with name, phone and email: BR-DE-2, BR-DE-5 to BR-DE-7."""
        contact = _group(_group(_xml(_invoice(_contract()), _user()), "SellerTradeParty"), "DefinedTradeContact")
        assert "<ram:PersonName>Harry Tuttle</ram:PersonName>" in contact
        assert "<ram:CompleteNumber>+49 30 1234567</ram:CompleteNumber>" in contact
        assert "<ram:URIID>mail@tuttle.example</ram:URIID>" in contact

    def test_carries_the_buyer_electronic_address(self):
        """BT-49, PEPPOL-EN16931-R010: where the invoice goes, the invoicing contact's email."""
        buyer = _group(_xml(_invoice(_contract()), _user()), "BuyerTradeParty")
        assert '<ram:URIID schemeID="EM">jack@ministry.example</ram:URIID>' in buyer

    def test_outside_the_scope_of_vat_the_breakdown_has_a_rate_but_the_line_has_none(self):
        """BR-DE-14 wants BT-119, while BR-O-05 forbids BT-152."""
        xml = _xml(_outside_scope(_invoice(_contract())), _user())
        assert "RateApplicablePercent" not in _group(xml, "IncludedSupplyChainTradeLineItem")
        assert "<ram:RateApplicablePercent>0</ram:RateApplicablePercent>" in _group(xml, "ApplicableHeaderTradeSettlement")

    def test_a_deposit_invoice_has_a_type_code_xrechnung_knows(self):
        """BR-DE-17 does not list 386, the prepayment invoice."""
        invoice = _invoice(_contract(), document_type="deposit")
        assert "<ram:TypeCode>380</ram:TypeCode>" in _xml(invoice, _user())
        assert "<ram:TypeCode>386</ram:TypeCode>" in serialize_zugferd_xml(invoice, _user()).decode("utf-8")


class TestMissingDetails:
    """Each detail whose absence makes the official validator reject the invoice."""

    def test_nothing_is_missing(self):
        """A complete invoice needs no correction, outside the scope of VAT either."""
        assert missing_details(_invoice(_contract()), _user(), "XRECHNUNG") is None
        assert missing_details(_outside_scope(_invoice(_contract())), _user(), "XRECHNUNG") is None

    @pytest.mark.parametrize(
        "path, value, message",
        [
            ("client.buyer_reference", None, "Add the buyer reference (Leitweg-ID) of Ministry of Information."),
            ("client.invoicing_contact", None, "Choose an invoicing contact for Ministry of Information."),
            (
                "client.invoicing_contact.email",
                None,
                "Add an email address to Jack Lint, the invoicing contact of Ministry of Information.",
            ),
            ("client.address", None, "Add the postal code and city of Ministry of Information."),
            ("client.address.city", "", "Add the postal code and city of Ministry of Information."),
            ("term_of_payment", None, "Add a term of payment to the contract Duct Inspection."),
        ],
    )
    def test_says_what_the_client_or_contract_lacks(self, path, value, message):
        """The message names the record to complete."""
        contract = _contract()
        *parents, field = path.split(".")
        owner = contract
        for parent in parents:
            owner = getattr(owner, parent)
        setattr(owner, field, value)

        assert missing_details(_invoice(contract), _user(), "XRECHNUNG") == message
        assert missing_details(_invoice(contract), _user()) is None

    @pytest.mark.parametrize(
        "field, value, message",
        [
            ("phone_number", None, "Add your phone number."),
            ("email", "", "Add your email address."),
            ("address", None, "Add your postal code and city."),
            ("bank_accounts", [], "Add your bank account."),
        ],
    )
    def test_says_what_the_user_lacks(self, field, value, message):
        """The other profiles do without these."""
        user = _user()
        setattr(user, field, value)

        assert missing_details(_invoice(_contract()), user, "XRECHNUNG") == message
        assert missing_details(_invoice(_contract()), user) is None

    def test_names_the_contact_whose_address_is_incomplete(self):
        """The invoice goes to the contact's address, so that is the one to complete."""
        contract = _contract()
        contract.client.invoicing_contact.address = Address(street="Ringstraße", number="3", country="Austria")

        assert missing_details(_invoice(contract), _user(), "XRECHNUNG") == "Add the postal code and city of Jack Lint."

    def test_a_blank_is_not_a_detail(self):
        """Spaces are as good as nothing to the validator."""
        user = _user()
        user.phone_number = "  "
        assert missing_details(_invoice(_contract()), user, "XRECHNUNG") == "Add your phone number."

    def test_vat_numbers_start_with_a_country_code(self):
        """BR-CO-09, unless the invoice is outside the scope of VAT and leaves them out."""
        user, contract = _user(), _contract()
        user.VAT_number, contract.client.vat_number = "123456789", "ZZ1"

        message = missing_details(_invoice(contract), user, "XRECHNUNG")

        assert message == (
            "Correct your VAT number: '123456789' does not start with a country code such as DE. "
            "Correct the VAT number of Ministry of Information: 'ZZ1' does not start with a country code such as DE."
        )
        assert missing_details(_outside_scope(_invoice(contract)), user, "XRECHNUNG") is None

    @pytest.mark.parametrize("vat_number", ["DE123456789", "EL123456789", "XI123456789", "CHE-123.456.789"])
    def test_accepts_the_prefixes_the_validator_knows(self, vat_number):
        """Greece writes EL and Northern Ireland XI, which are no ISO codes."""
        user = _user()
        user.VAT_number = vat_number
        assert missing_details(_invoice(_contract()), user, "XRECHNUNG") is None

    def test_wants_the_tax_number_the_invoice_may_show(self):
        """Outside the scope of VAT, the VAT number stays out and cannot identify the seller."""
        user = _user()
        user.tax_number = None
        assert missing_details(_invoice(_contract()), user, "XRECHNUNG") is None
        assert missing_details(_outside_scope(_invoice(_contract())), user, "XRECHNUNG") == "Add your tax number."
        user.VAT_number = None
        assert missing_details(_invoice(_contract()), user, "XRECHNUNG") == "Add your VAT number or tax number."


@pytest.fixture
def issue(monkeypatch):
    """Issue an invoice for *contract* from the app, with the XRechnung profile chosen in the settings."""
    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(SQLModelDataSourceMixin, "create_session", lambda self: Session(engine))
    AppDatabase().set_setting(PreferencesStorageKeys.e_invoice_profile_key.value, "XRECHNUNG")

    def _issue(contract: Contract):
        """Save *contract* with a project and invoice eight hours of it."""
        with Session(engine) as session:
            session.add(_user())
            project = Project(
                title="Duct Inspection",
                description="Ducts",
                tag="#ducts",
                start_date=datetime.date(2026, 1, 10),
                contract=contract,
            )
            session.add(project)
            session.commit()
            project_id = project.id
        return InvoicingIntent().create(project_id, DATE, DATE, DATE, manual_quantity=8)

    return _issue


class TestIssuing:
    """The invoice always gets its PDF; the XML is only in it when it is valid."""

    @staticmethod
    def _pdf(result) -> PdfReader:
        """The PDF of the invoice that was created."""
        return PdfReader(get_data_dir() / "Invoices" / result.data.file_name)

    def _attachments(self, result) -> dict:
        """The files embedded in the PDF of the invoice that was created."""
        return self._pdf(result).attachments

    def test_the_pdf_carries_the_xrechnung(self, issue):
        """The profile used to leave the invoice without a PDF."""
        result = issue(_contract())

        assert result.was_intent_successful, result.error_msg
        assert not result.warning
        (xml,) = self._attachments(result)["xrechnung.xml"]
        assert b"xrechnung_3.0" in xml

    @pytest.mark.parametrize(
        ("profile", "name"), [("XRECHNUNG", "xrechnung.xml"), ("EN16931", "factur-x.xml"), ("BASIC", "factur-x.xml")]
    )
    def test_the_attachment_has_the_name_of_its_profile(self, issue, profile, name):
        """ZUGFeRD sets the name, and the list of files, the file's entry and the metadata have to agree."""
        AppDatabase().set_setting(PreferencesStorageKeys.e_invoice_profile_key.value, profile)

        pdf = self._pdf(issue(_contract()))

        assert list(pdf.attachments) == [name]
        entry = pdf.root_object["/AF"][0].get_object()
        assert (entry["/F"], entry["/UF"]) == (name, name)
        metadata = pdf.root_object["/Metadata"].get_data().decode()
        assert re.findall(r"[\w-]+\.xml\b", metadata) == [name]

    def test_without_a_buyer_reference_a_warning_says_so(self, issue):
        """The PDF is written, without data an authority would reject."""
        contract = _contract()
        contract.client.buyer_reference = None

        result = issue(contract)

        assert result.was_intent_successful, result.error_msg
        assert result.warning == (
            "Saved without e-invoice data. Add the buyer reference (Leitweg-ID) of Ministry of Information."
        )
        assert not self._attachments(result)
