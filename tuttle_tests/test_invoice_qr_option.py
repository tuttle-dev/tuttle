from types import SimpleNamespace
from unittest.mock import patch

from tuttle.app.invoicing.intent import InvoicingIntent


def _ok(data):
    return SimpleNamespace(was_intent_successful=True, data=data)


def test_resolved_render_options_includes_qr_code_preference():
    qr_enabled = True
    prefs = SimpleNamespace(
        get_preferred_invoice_template=lambda: _ok("classic"),
        get_include_logo=lambda: _ok(True),
        get_include_due_date=lambda: _ok(True),
        get_include_signature=lambda: _ok(True),
        get_include_qr_code=lambda: _ok(qr_enabled),
    )
    user_ds = SimpleNamespace(get_user=lambda: SimpleNamespace(accent_color="#0ea5e9"))

    intent = InvoicingIntent.__new__(InvoicingIntent)
    intent._preferences_intent = prefs
    intent._user_data_source = user_ds

    invoice = SimpleNamespace(client=SimpleNamespace(country="Germany", language="en"))
    with patch("tuttle.app.invoicing.intent.AppDatabase") as db_cls:
        db_cls.return_value.get_setting.return_value = None
        opts = intent._resolved_render_options(invoice)

    assert opts["include_qr_code"] is True

    qr_enabled = False
    with patch("tuttle.app.invoicing.intent.AppDatabase") as db_cls:
        db_cls.return_value.get_setting.return_value = None
        opts_off = intent._resolved_render_options(invoice)

    assert opts_off["include_qr_code"] is False
