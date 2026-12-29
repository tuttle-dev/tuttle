"""Test fixtures."""

import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from pypdf import PdfWriter

import tuttle.app.core.abstractions as abstractions
import tuttle.storage.app_db as app_db_mod
from tuttle import currency
from tuttle.app.core.dispatch import _intents, dispatch
from tuttle.app.core.rpc_utils import reset_all
from tuttle.calendar.ics import ICSCalendar
from tuttle.documents import rendering
from tuttle.model import Address, BankAccount, Client, Contact, Contract, Cycle, Project, TimeUnit, User

# Every non-EUR amount in the suite converts at this rate. A fixed number keeps
# assertions stable; the real ECB average would make them depend on the day.
STUB_FX_RATE = Decimal("0.9")

REAL_PDF_ENGINE = rendering.plutoprint


@pytest.fixture(autouse=True, scope="session")
def session_data_dir(tmp_path_factory):
    """The data directory of session-scoped fixtures, which are set up before
    ``isolated_data_dir`` and would otherwise write into ~/.tuttle-dev."""
    data_dir = tmp_path_factory.mktemp("tuttle-data")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TUTTLE_DATA_DIR", str(data_dir))
        yield data_dir


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    """Keep tests out of the real ~/.tuttle — they must not read the
    developer's settings or write fx rate caches into production app.db."""
    monkeypatch.setenv("TUTTLE_DATA_DIR", str(tmp_path / "tuttle-data"))


@pytest.fixture(autouse=True)
def offline_fx(monkeypatch):
    """Cut the two paths in ``currency`` that reach the network.

    The suite must not depend on frankfurter.dev being up, and a rate cached
    against one test's app.db must not leak into the next, so the caches are
    cleared before each test — while the real functions are still in place.
    """
    currency.clear_cache()
    monkeypatch.setattr(currency, "supported_currencies", lambda: currency.SUPPORTED_CURRENCIES)
    monkeypatch.setattr(
        currency,
        "_fetch_monthly_average",
        lambda base, quote, month: STUB_FX_RATE,
    )


class BlankPdfBook:
    """Stands in for ``plutoprint.Book`` and writes a blank A4 page."""

    def __init__(self, page_size):
        pass

    def load_url(self, url):
        pass

    def write_to_pdf(self, path):
        writer = PdfWriter()
        writer.add_blank_page(width=595, height=842)
        writer.write(path)


@pytest.fixture(autouse=True, scope="session")
def blank_pdfs():
    """Replace the PDF engine, which takes ~0.1 s per document: installing the
    demo data renders 140 of them. Templates still render to HTML, and the blank
    page is a valid PDF that e-invoice XML can be embedded into.

    Session-scoped so it also covers fixtures set up before a test, such as ``rpc_env``.
    Tests that check the PDFs themselves are marked ``real_pdf_engine``.
    """
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(rendering, "plutoprint", SimpleNamespace(Book=BlankPdfBook, PAGE_SIZE_A4=None))
        yield


@pytest.fixture(autouse=True)
def real_pdf_engine(request, monkeypatch):
    if request.node.get_closest_marker("real_pdf_engine"):
        monkeypatch.setattr(rendering, "plutoprint", REAL_PDF_ENGINE)


@pytest.fixture
def demo_contact():
    return Contact(
        fist_name="Sam",
        last_name="Lowry",
        email="info@centralservices.com",
        address=Address(
            street="Main Street",
            number="9999",
            postal_code="55555",
            city="Sao Paolo",
            country="Brazil",
        ),
    )


@pytest.fixture
def demo_user():
    user = User(
        first_name="Harry",
        last_name="Tuttle",
        subtitle="Heating Engineer",
        website="https://tuttle-dev.github.io/tuttle/",
        email="mail@tuttle.com",
        phone_number="+55555555555",
        VAT_number="27B-6",
        address=Address(
            name="Harry Tuttle",
            street="Main Street",
            number="450",
            city="Sao Paolo",
            postal_code="555555",
            country="Brazil",
        ),
        bank_accounts=[
            BankAccount(
                name="Harry Tuttle",
                IBAN="BZ99830994950003161565",
                BIC="BANKINFO101",
            ),
        ],
    )
    return user


@pytest.fixture
def demo_clients():
    central_services = Client(
        name="Central Services",
        address=Address(
            street="Main Street",
            number="42",
            postal_code="55555",
            city="Sao Paolo",
            country="Brazil",
        ),
    )

    sam_lowry = Client(
        name="Sam Lowry",
        invoicing_contact=Contact(
            first_name="Sam",
            last_name="Lowry",
            email="info@centralservices.com",
            address=Address(
                street="Main Street",
                number="9999",
                postal_code="55555",
                city="Sao Paolo",
                country="Brazil",
            ),
        ),
    )

    clients = [
        central_services,
        sam_lowry,
    ]

    return clients


@pytest.fixture
def demo_contracts(demo_clients):
    heating_engineering_contract = Contract(
        title="Heating Engineering Contract",
        client=demo_clients[0],
        rate=100.00,
        currency="EUR",
        VAT_rate=Decimal("0.19"),
        unit=TimeUnit.hour,
        units_per_workday=8,
        term_of_payment=14,
        billing_cycle=Cycle.monthly,
    )

    heating_repair_contract = Contract(
        title="Heating Repair Contract",
        client=demo_clients[1],
        rate=0,
        currency="EUR",
        VAT_rate=Decimal("0.19"),
        unit=TimeUnit.hour,
        units_per_workday=8,
        term_of_payment=14,
        billing_cycle=Cycle.monthly,
    )

    contracts = [
        heating_engineering_contract,
        heating_repair_contract,
    ]
    return contracts


@pytest.fixture
def demo_projects(demo_contracts):
    heating_engineering = Project(
        title="Heating Engineering",
        tag="#HeatingEngineering",
        contract=demo_contracts[0],
        start_date=datetime.date(2022, 1, 1),
        end_date=datetime.date(2022, 3, 31),
    )

    heating_repair = Project(
        title="Heating Repair",
        tag="#HeatingRepair",
        contract=demo_contracts[1],
        start_date=datetime.date(2022, 1, 1),
        end_date=datetime.date(2022, 3, 31),
    )
    projects = [heating_engineering, heating_repair]
    return projects


@pytest.fixture
def demo_calendar_timetracking():
    timetracking_calendar_path = Path("tuttle_tests/data/TuttleDemo-TimeTracking.ics")
    cal = ICSCalendar(path=timetracking_calendar_path, name="TimeTracking")
    return cal


@pytest.fixture(scope="module")
def harry_tuttle_db(tmp_path_factory):
    """Harry Tuttle's demo data in a fresh data directory, as the active user. Yields his database's path."""
    tmp = tmp_path_factory.mktemp("harry_tuttle")
    orig_app_init = app_db_mod.AppDatabase.__init__

    def _patched_init(self, app_dir=None):
        orig_app_init(self, app_dir=tmp)

    previous_db = abstractions._active_db_path
    app_db_mod.AppDatabase.__init__ = _patched_init
    abstractions._active_db_path = tmp / "tuttle.db"
    try:
        assert dispatch("db.ensure", {})["ok"]
        assert dispatch("users.ensure_demo", {})["ok"]
        assert dispatch("users.switch", {"db_file": "harry-tuttle.db"})["ok"]
        yield abstractions.get_active_db()
    finally:
        app_db_mod.AppDatabase.__init__ = orig_app_init
        abstractions._active_db_path = previous_db
        reset_all()
        _intents.clear()
