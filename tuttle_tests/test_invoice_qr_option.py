from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tuttle.app.invoicing.intent import InvoicingIntent


def test_resolved_render_options_includes_qr_code_preference():
    prefs = MagicMock()
    prefs.get_preferred_invoice_template.return_value = SimpleNamespace(was_intent_successful=True, data="classic")
    prefs.get_include_logo.return_value = SimpleNamespace(was_intent_successful=True, data=True)
    prefs.get_include_due_date.return_value = SimpleNamespace(was_intent_successful=True, data=True)
    prefs.get_include_signature.return_value = SimpleNamespace(was_intent_successful=True, data=True)
    prefs.get_include_qr_code.return_value = SimpleNamespace(was_intent_successful=True, data=True)

    user_ds = MagicMock()
    user_ds.get_user.return_value = SimpleNamespace(accent_color="#0ea5e9")

    intent = InvoicingIntent.__new__(InvoicingIntent)
    intent._preferences_intent = prefs
    intent._user_data_source = user_ds

    invoice = SimpleNamespace(client=SimpleNamespace(country="Germany", language="en"))
    with patch("tuttle.app.invoicing.intent.AppDatabase") as db_cls:
        db_cls.return_value.get_setting.return_value = None
        opts = intent._resolved_render_options(invoice)

    assert opts["include_qr_code"] is True

    prefs.get_include_qr_code.return_value = SimpleNamespace(was_intent_successful=True, data=False)
    with patch("tuttle.app.invoicing.intent.AppDatabase") as db_cls:
        db_cls.return_value.get_setting.return_value = None
        opts_off = intent._resolved_render_options(invoice)

    assert opts_off["include_qr_code"] is False
