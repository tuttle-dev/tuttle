import datetime
import re
import tempfile
from pathlib import Path

import faker
import pytest

from tuttle import i18n
from tuttle.app.preferences.options import INVOICE_TEMPLATES
from tuttle.documents import pdf
from tuttle.documents.invoice import render_invoice
from tuttle.documents.pdf import PdfEngineUnavailable, convert_html_to_pdf, pdf_engine_unavailable_message
from tuttle.documents.timesheet import render_timesheet
from tuttle.model import TimeTrackingItem
from tuttle_tests import factories

pytestmark = pytest.mark.real_pdf_engine


@pytest.fixture
def fake():
    return faker.Faker()


class TestRenderTimesheet:
    """Tests for render_timesheet"""

    def test_logged_duration_has_no_clock_times(self, fake):
        timesheet = factories.create_fake_timesheet(fake)
        timesheet.items.append(
            TimeTrackingItem(
                begin=datetime.datetime(2026, 8, 20),
                end=datetime.datetime(2026, 8, 20, 2),
                duration=datetime.timedelta(hours=2),
                title="Logged amount",
                tag="#amount",
                description="",
                duration_only=True,
            )
        )
        html = render_timesheet(user=factories.create_fake_user(fake), timesheet=timesheet, out_dir=None)
        assert "Logged amount" in html
        assert "00:00 – 02:00" not in html

    def test_returns_html_when_out_dir_is_none(self, fake):
        user = factories.create_fake_user(fake)
        timesheet = factories.create_fake_timesheet(fake)
        document_format = "html"
        style = "anvil"
        only_final = False

        result = render_timesheet(
            user=user,
            timesheet=timesheet,
            out_dir=None,
            document_format=document_format,
            style=style,
            only_final=only_final,
        )

        assert isinstance(result, str)

    def test_creates_only_final_file(self, fake):
        user = factories.create_fake_user(fake)
        timesheet = factories.create_fake_timesheet(fake)
        document_format = "pdf"
        style = "anvil"
        only_final = True

        with tempfile.TemporaryDirectory() as out_dir:
            render_timesheet(
                user=user,
                timesheet=timesheet,
                out_dir=out_dir,
                document_format=document_format,
                style=style,
                only_final=only_final,
            )

            prefix = timesheet.prefix
            pdf_file = Path(out_dir) / Path(f"{prefix}.pdf")
            assert pdf_file.is_file()

            dir = Path(out_dir) / Path(prefix)
            assert not dir.exists()


class TestRenderInvoice:
    """Tests for render_invoice"""

    def test_returns_html_when_out_dir_is_none(self, fake):
        user = factories.create_fake_user(fake)
        invoice = factories.create_fake_invoice(fake)
        document_format = "html"
        only_final = False

        result = render_invoice(
            user=user,
            invoice=invoice,
            out_dir=None,
            document_format=document_format,
            only_final=only_final,
        )

        assert isinstance(result, str)

    def test_deposit_invoice_html_shows_document_type(self, fake):
        user = factories.create_fake_user(fake)
        invoice = factories.create_fake_invoice(fake)
        invoice.document_type = "deposit"

        html = render_invoice(
            user=user,
            invoice=invoice,
            out_dir=None,
            document_format="html",
            only_final=False,
        )

        # A deposit announces itself in the meta table, not through a banner.
        assert "document-type-banner" not in html
        assert "Deposit Invoice" in html
        assert "Deposit due" in html

    def test_creates_only_final_file(self, fake):
        user = factories.create_fake_user(fake)
        invoice = factories.create_fake_invoice(fake)
        document_format = "pdf"
        only_final = True

        with tempfile.TemporaryDirectory() as out_dir:
            render_invoice(
                user=user,
                invoice=invoice,
                out_dir=out_dir,
                document_format=document_format,
                only_final=only_final,
            )

            prefix = invoice.prefix
            pdf_file = Path(out_dir) / Path(f"{prefix}.pdf")
            assert pdf_file.is_file()

            dir = Path(out_dir) / Path(prefix)
            assert not dir.exists()

    def test_due_date_shown_when_enabled(self, fake):
        user = factories.create_fake_user(fake)
        invoice = factories.create_fake_invoice(fake, render=False)
        assert invoice.effective_due_date is not None

        html = render_invoice(
            user=user,
            invoice=invoice,
            out_dir=None,
            document_format="html",
            include_due_date=True,
        )

        assert "Due Date" in html
        assert str(invoice.effective_due_date.year) in html

    def test_due_date_hidden_when_disabled(self, fake):
        user = factories.create_fake_user(fake)
        invoice = factories.create_fake_invoice(fake, render=False)
        assert invoice.effective_due_date is not None

        html = render_invoice(
            user=user,
            invoice=invoice,
            out_dir=None,
            document_format="html",
            include_due_date=False,
        )

        assert "Due Date" not in html


ALL_INVOICE_TEMPLATES = list(INVOICE_TEMPLATES)


def test_every_invoice_template_can_be_chosen():
    """A template nobody can choose still has to be maintained, and drifts."""
    templates = Path(__file__).resolve().parent.parent / "templates"
    assert {path.parent.name for path in templates.glob("invoice*/invoice.html")} == set(INVOICE_TEMPLATES)


#: invoice-grayshades reports VAT only in the totals block, not per line item.
VAT_COLUMN_TEMPLATES = [t for t in ALL_INVOICE_TEMPLATES if t != "invoice-grayshades"]


def _outside_scope_invoice(fake):
    from decimal import Decimal

    from tuttle.model import TaxCategory

    invoice = factories.create_fake_invoice(fake)
    invoice.contract.VAT_rate = Decimal("0")
    invoice.contract.VAT_category = TaxCategory.outside_scope
    for item in invoice.items:
        item.VAT_rate = Decimal("0")
        item.VAT_category = TaxCategory.outside_scope
    return invoice


def _render(user, invoice, template_name, language="en") -> str:
    return render_invoice(
        user=user,
        invoice=invoice,
        out_dir=None,
        document_format="html",
        template_name=template_name,
        language=language,
    )


class TestRenderOutsideScopeInvoice:
    """An invoice outside the scope of VAT must not print a 0% VAT rate."""

    @pytest.mark.parametrize("template_name", ALL_INVOICE_TEMPLATES)
    def test_shows_legal_note(self, fake, template_name):
        html = _render(factories.create_fake_user(fake), _outside_scope_invoice(fake), template_name)
        assert "Not subject to VAT — the place of supply is the recipient's country." in html

    @pytest.mark.parametrize("language", i18n.SUPPORTED)
    @pytest.mark.parametrize("template_name", ALL_INVOICE_TEMPLATES)
    def test_legal_note_names_no_country_or_law(self, fake, template_name, language):
        """The note is the same for every operating country, so it must not cite one."""
        html = _render(factories.create_fake_user(fake), _outside_scope_invoice(fake), template_name, language)
        note = re.search(r'<div class="tax-note">(.*?)</div>', html, re.DOTALL).group(1)
        assert not re.search(r"§|\d|UStG|German|německ|deutsch|alem[áã]|tedesc", note, re.IGNORECASE), note

    @pytest.mark.parametrize("template_name", ALL_INVOICE_TEMPLATES)
    def test_vat_rate_is_replaced_by_a_dash(self, fake, template_name):
        html = _render(factories.create_fake_user(fake), _outside_scope_invoice(fake), template_name)
        assert "0.0 %" not in html
        assert "0 %" not in html
        assert "(0%)" not in html
        if template_name in VAT_COLUMN_TEMPLATES:
            assert "&mdash;" in html

    @pytest.mark.parametrize("template_name", VAT_COLUMN_TEMPLATES)
    def test_standard_invoice_keeps_its_vat_rate(self, fake, template_name):
        """Regression guard: the ordinary invoice must be untouched."""
        invoice = factories.create_fake_invoice(fake)
        html = _render(factories.create_fake_user(fake), invoice, template_name)
        assert "Not subject to VAT" not in html
        assert "&mdash;" not in html

    @pytest.mark.parametrize(
        "language,needle",
        [
            ("en", "Not subject to VAT"),
            ("de", "Nicht steuerbar"),
            ("es", "No sujeto a IVA"),
            ("it", "Non soggetto a IVA"),
        ],
    )
    def test_note_is_localized(self, fake, language, needle):
        html = _render(
            factories.create_fake_user(fake),
            _outside_scope_invoice(fake),
            "invoice-modern",
            language=language,
        )
        assert needle in html

    def test_renders_a_pdf(self, fake, tmp_path):
        render_invoice(
            user=factories.create_fake_user(fake),
            invoice=_outside_scope_invoice(fake),
            out_dir=tmp_path,
            document_format="pdf",
            template_name="invoice-modern",
            only_final=True,
        )
        assert list(tmp_path.rglob("*.pdf"))


class TestSellerTaxIdentifierInFooter:
    """EN16931 BR-O-02 bars the VAT number from an outside-scope e-invoice.

    The printed document must not contradict the embedded XML, so it shows the
    tax number (Steuernummer) instead — and nothing when none is set.
    """

    @staticmethod
    def _user(fake, tax_number):
        user = factories.create_fake_user(fake)
        user.VAT_number = "DE123456789"
        user.tax_number = tax_number
        return user

    @pytest.mark.parametrize("template_name", ALL_INVOICE_TEMPLATES)
    def test_standard_invoice_shows_vat_number(self, fake, template_name):
        html = _render(
            self._user(fake, "21/815/08150"),
            factories.create_fake_invoice(fake),
            template_name,
        )
        assert "DE123456789" in html
        assert "21/815/08150" not in html

    @pytest.mark.parametrize("template_name", ALL_INVOICE_TEMPLATES)
    def test_outside_scope_shows_tax_number_not_vat_number(self, fake, template_name):
        html = _render(
            self._user(fake, "21/815/08150"),
            _outside_scope_invoice(fake),
            template_name,
        )
        assert "21/815/08150" in html
        assert "DE123456789" not in html

    @pytest.mark.parametrize("template_name", ALL_INVOICE_TEMPLATES)
    def test_outside_scope_without_tax_number_shows_neither(self, fake, template_name):
        html = _render(self._user(fake, None), _outside_scope_invoice(fake), template_name)
        assert "DE123456789" not in html

    @pytest.mark.parametrize("template_name", ALL_INVOICE_TEMPLATES)
    def test_standard_invoice_falls_back_to_tax_number_without_vat_number(self, fake, template_name):
        """A seller awaiting the USt-IdNr: the printed invoice shows the tax
        number, mirroring the FC identifier embedded in the XML."""
        user = self._user(fake, "21/815/08150")
        user.VAT_number = None
        html = _render(user, factories.create_fake_invoice(fake), template_name)
        assert "21/815/08150" in html

    @pytest.mark.parametrize(
        "language,label",
        [("en", "VAT No."), ("de", "USt-IdNr."), ("es", "N.º IVA")],
    )
    def test_vat_number_label_is_localized(self, fake, language, label):
        html = _render(
            self._user(fake, None),
            factories.create_fake_invoice(fake),
            "invoice-modern",
            language=language,
        )
        assert f"{label}: DE123456789" in html

    @pytest.mark.parametrize(
        "language,label",
        [("en", "Tax No."), ("de", "St.-Nr."), ("es", "N.º fiscal")],
    )
    def test_tax_number_label_is_localized(self, fake, language, label):
        html = _render(
            self._user(fake, "21/815/08150"),
            _outside_scope_invoice(fake),
            "invoice-modern",
            language=language,
        )
        assert f"{label}: 21/815/08150" in html


class TestPdfEngineUnavailable:
    """plutoprint's macOS build needs macOS 14; older systems get a plain message, not a dlopen error."""

    MACOS_14 = "Creating PDFs requires macOS 14 (Sonoma) or newer. Update macOS to create PDFs."

    def test_old_macos_asks_for_macos_14(self, monkeypatch, tmp_path):
        monkeypatch.setattr(pdf, "plutoprint", None)
        monkeypatch.setattr(pdf.platform, "mac_ver", lambda: ("13.6.1", ("", "", ""), "arm64"))
        html = tmp_path / "doc.html"
        html.write_text("<p>Hi</p>")
        with pytest.raises(PdfEngineUnavailable, match=r"^Creating PDFs requires macOS 14"):
            convert_html_to_pdf(in_path=html, out_path=tmp_path / "doc.pdf")
        assert str(pdf_engine_unavailable_message()) == self.MACOS_14

    def test_other_systems_ask_for_reinstall(self, monkeypatch):
        monkeypatch.setattr(pdf, "plutoprint", None)
        monkeypatch.setattr(pdf.platform, "mac_ver", lambda: ("", ("", "", ""), ""))
        assert pdf_engine_unavailable_message() == ("The PDF engine could not be loaded. Reinstall Tuttle to create PDFs.")

    def test_available_engine_has_no_message(self):
        assert pdf.plutoprint is not None
        assert pdf_engine_unavailable_message() is None
