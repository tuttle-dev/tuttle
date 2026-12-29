"""Harry Tuttle, the demo user, and his business: clients, contracts, projects, expenses, taxes and goals.

A fixed cast, small enough to walk through in a demo, where each record is
there to show a feature; the comments say which. Dates are relative to the
day of installation, so the demo always looks current.
"""

import base64
import datetime
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Optional

from loguru import logger
from sqlmodel import Session, select

from tuttle.demo.calendar import month_start
from tuttle.documents.images import normalize_signature
from tuttle.model import (
    Address,
    BankAccount,
    ChargeBasis,
    Client,
    ClientContact,
    Contact,
    Contract,
    ContractCharge,
    ContractType,
    Cycle,
    FinancialGoal,
    PaymentMilestone,
    Project,
    RecurringExpense,
    SalaryTarget,
    TaskRule,
    TaskRuleNotice,
    TaxCategory,
    TaxPrepayment,
    TimeUnit,
    User,
)


def _load_demo_signature() -> Optional[str]:
    """Load the demo signature image and process it into a data URI."""
    sig_path = Path(__file__).parent / "assets" / "harry_tuttle_signature.png"
    if not sig_path.exists():
        logger.warning(f"Demo signature not found: {sig_path}")
        return None
    raw = sig_path.read_bytes()
    data_uri = "data:image/png;base64," + base64.b64encode(raw).decode()
    try:
        return normalize_signature(data_uri)
    except Exception as ex:
        logger.warning(f"Could not process demo signature: {ex}")
        return None


def create_demo_user() -> User:
    user = User(
        name="Harry Tuttle",
        subtitle="Heating Engineer",
        website="https://tuttle-dev.github.io/tuttle/",
        email="mail@tuttle.com",
        phone_number="+55555555555",
        # Taxed in Germany: the tax model behind Tax & Reserves and Salary,
        # and the 19% VAT on his contracts.
        operating_country="Germany",
        VAT_number="DE027000006",
        tax_number="27B/6-1985",
        signature=_load_demo_signature(),
        address=Address(
            street="Main Street",
            number="450",
            city="Somewhere",
            postal_code="555555",
            country="Brazil",
        ),
        bank_accounts=[
            BankAccount(
                name="Harry Tuttle",
                IBAN="BZ99830994950003161565",
                BIC="BANKINFO101",
                is_default=True,
            ),
            BankAccount(
                name="Harry Tuttle",
                IBAN="US88589600002547441617",
                BIC="TRWIBEB1",
                is_default=False,
            ),
        ],
    )
    return user


def create_demo_business(user: User, today: date) -> tuple[Dict[str, Project], List[ClientContact]]:
    """Harry's clients, contacts, contracts and projects, the projects keyed by tag.

    Each stage of the project board has a project, and each kind of contract
    an example: hourly with a budget of hours, a retainer, a day rate with
    extra charges, fixed prices with payment schedules, and one in US dollars.
    """

    def somewhere(street: str, number: str) -> Address:
        return Address(street=street, number=number, postal_code="55555", city="Somewhere", country="Brazil")

    def contract(**terms) -> Contract:
        defaults = dict(
            currency="EUR",
            VAT_rate=Decimal("0.19"),
            unit=TimeUnit.hour,
            units_per_workday=8,
            term_of_payment=14,
            billing_cycle=Cycle.monthly,
        )
        return Contract(**(defaults | terms))

    # -- clients and their contacts ---------------------------------------------

    sam_lowry_contact = Contact(
        first_name="Sam",
        last_name="Lowry",
        email="lowry@centralservices.com",
        address=somewhere("Main Street", "9999"),
    )
    jill_layton = Contact(
        first_name="Jill",
        last_name="Layton",
        email="layton@centralservices.com",
        company="Central Services",
        address=somewhere("Main Street", "42"),
    )
    # Archibald Buttle — wrongly arrested instead of Tuttle
    archibald_buttle = Contact(
        first_name="Archibald",
        last_name="Buttle",
        email="buttle@centralservices.com",
        address=somewhere("Shangri-La Towers", "412"),
    )
    veronica_buttle = Contact(
        first_name="Veronica",
        last_name="Buttle",
        email="buttle@shangrilatowers.com",
        company="Shangri-La Towers",
        address=somewhere("Shangri-La Towers", "412"),
    )
    # Sam's friend at Information Retrieval
    jack_lint = Contact(
        first_name="Jack",
        last_name="Lint",
        email="lint@ministryofinformation.gov",
        company="Ministry of Information",
        address=somewhere("Ministry of Information", "1"),
    )
    harvey_lime = Contact(
        first_name="Harvey",
        last_name="Lime",
        email="lime@ductworksecurity.com",
        company="Ductwork Security Inc.",
        address=Address(
            street="Market Street",
            number="1200",
            postal_code="94103",
            city="San Francisco",
            country="United States",
        ),
    )

    # Invoices go to the accountant, the invoicing contact chosen for Central Services.
    central_services = Client(
        name="Central Services",
        vat_number="BR12345678901",
        address=somewhere("Main Street", "42"),
        invoicing_contact=jill_layton,
    )
    sam_lowry = Client(name="Sam Lowry", invoicing_contact=sam_lowry_contact)
    # The tower block where the Buttles live, and where nothing works.
    shangri_la = Client(
        name="Shangri-La Towers",
        vat_number="BR23456789012",
        address=somewhere("Shangri-La Towers", "1"),
        invoicing_contact=veronica_buttle,
    )
    ministry = Client(
        name="Ministry of Information",
        vat_number="BR34567890123",
        buyer_reference="27B/6",
        invoicing_contact=jack_lint,
    )
    ductwork_security = Client(name="Ductwork Security Inc.", invoicing_contact=harvey_lime)

    # A contact can work for several clients, in a role at each.
    client_contacts = [
        ClientContact(client=central_services, contact=sam_lowry_contact, role="project lead"),
        ClientContact(client=central_services, contact=jill_layton, role="accountant"),
        ClientContact(client=central_services, contact=archibald_buttle, role="shoe repair"),
        ClientContact(client=sam_lowry, contact=sam_lowry_contact, role="invoicing"),
        ClientContact(client=shangri_la, contact=veronica_buttle, role="tenants' representative"),
        ClientContact(client=ministry, contact=jack_lint, role="Information Retrieval"),
        ClientContact(client=ductwork_security, contact=harvey_lime, role="invoicing"),
    ]

    projects: List[Project] = []

    # -- Central Services ----------------------------------------------------------

    # Hourly maintenance with a budget of hours, billed by the quarter: five
    # complete quarters so far.
    maintenance_start = month_start(today, 15 + (today.month - 1) % 3)
    projects.append(
        Project(
            title="Heating Engineering",
            tag="#heatingengineering",
            description="Central heating system maintenance and engineering",
            start_date=maintenance_start,
            end_date=today + timedelta(days=180),
            contract=contract(
                title="Annual heating maintenance – Central Services",
                client=central_services,
                signature_date=maintenance_start - timedelta(days=14),
                start_date=maintenance_start,
                rate=Decimal("85"),
                volume=600,
                billing_cycle=Cycle.quarterly,
            ),
        )
    )

    # A fixed price paid in three instalments: the first invoiced as a
    # deposit, two still open.
    modernisation_start = today - timedelta(days=100)
    modernisation = contract(
        title="Heating System Modernisation – Central Services",
        client=central_services,
        signature_date=modernisation_start - timedelta(days=20),
        start_date=modernisation_start,
        type=ContractType.fixed_price,
        fixed_price=Decimal("24000"),
        volume=320,
    )
    for position, (title, percentage) in enumerate(
        (("On signing", 40), ("Plant room commissioned", 40), ("Handover and balancing report", 20))
    ):
        PaymentMilestone(contract=modernisation, title=title, percentage=Decimal(percentage), position=position)
    projects.append(
        Project(
            title="Heating Modernisation",
            tag="#modernisation",
            description="Replace the plant room and rebalance the risers, billed in three instalments",
            start_date=modernisation_start,
            end_date=today + timedelta(days=120),
            contract=modernisation,
        )
    )

    # Finished and paid. Its invoice was written outside Tuttle and has no
    # timesheet: its billing period and the completed mark keep its calendar
    # time out of Planned revenue.
    inspection_start = today - timedelta(days=85)
    inspection_end = today - timedelta(days=30)
    projects.append(
        Project(
            title="Duct Inspection",
            tag="#ductinspection",
            description="Inspection of the ductwork in the Ministry annex, billed in a single invoice",
            is_completed=True,
            stage="Completed",
            start_date=inspection_start,
            end_date=inspection_end,
            contract=contract(
                title="Duct Inspection – Central Services",
                client=central_services,
                signature_date=inspection_start - timedelta(days=10),
                start_date=inspection_start,
                end_date=inspection_end,
                rate=Decimal("80"),
                volume=20,
                is_completed=True,
            ),
        )
    )

    # -- Sam Lowry -------------------------------------------------------------------

    # A fixed price in two halves, deposit and final invoice. The repair is
    # done and the final invoice overdue; the project stays Active until Harry
    # marks it completed.
    repair_start = today - timedelta(days=80)
    repair = contract(
        title="Heating Repair – Sam Lowry",
        client=sam_lowry,
        signature_date=repair_start - timedelta(days=7),
        start_date=repair_start,
        type=ContractType.fixed_price,
        fixed_price=Decimal("5000"),
        volume=20,
    )
    for position, title in enumerate(("Half upfront on commissioning", "Half on delivery")):
        PaymentMilestone(contract=repair, title=title, percentage=Decimal("50"), position=position)
    projects.append(
        Project(
            title="Heating Repair",
            tag="#heatingrepair",
            description="Fix the heating in Sam's flat, which Central Services never got round to",
            start_date=repair_start,
            end_date=today - timedelta(days=24),
            contract=repair,
        )
    )

    # -- Shangri-La Towers ---------------------------------------------------

    # A retainer has no agreed total, only the hours Harry expects to put in
    # each week: its future revenue follows that pace.
    retainer_start = month_start(today, 9)
    projects.append(
        Project(
            title="Emergency Repairs",
            tag="#emergency",
            description="On-call repairs in a tower block where nothing works",
            start_date=retainer_start,
            end_date=today + timedelta(days=180),
            contract=contract(
                title="Emergency repair retainer – Shangri-La Towers",
                client=shangri_la,
                signature_date=retainer_start - timedelta(days=10),
                start_date=retainer_start,
                rate=Decimal("95"),
                expected_units_per_week=6,
            ),
        )
    )

    # Billed by the day, two days a week until the 60 agreed days are used up,
    # with a daily allowance and a one-off survey fee: charges that do not
    # come from tracked time.
    retrofit_start = month_start(today, 4)
    projects.append(
        Project(
            title="Boiler Retrofit",
            tag="#boilerretrofit",
            description="On-site boiler retrofit billed by the day, with a daily allowance",
            start_date=retrofit_start,
            end_date=today + timedelta(days=180),
            contract=contract(
                title="On-Site Boiler Retrofit – Shangri-La Towers",
                client=shangri_la,
                signature_date=retrofit_start - timedelta(days=14),
                start_date=retrofit_start,
                rate=Decimal("640"),
                unit=TimeUnit.day,
                volume=60,
                expected_units_per_week=2,
                charges=[
                    ContractCharge(
                        description="Daily allowance (travel and consumables)",
                        amount=Decimal("85"),
                        basis=ChargeBasis.per_unit,
                        position=0,
                    ),
                    ContractCharge(
                        description="Site survey and setup fee",
                        amount=Decimal("450"),
                        basis=ChargeBasis.once,
                        position=1,
                    ),
                ],
            ),
        )
    )

    # -- Ductwork Security -----------------------------------------------------------

    # Harry is taxed in Germany but bills this US client in dollars, into his
    # dollar account: the mixed-currency case. B2B to a non-EU recipient, so
    # the supply is outside the scope of German VAT (§ 3a Abs. 2 UStG).
    review_start = month_start(today, 2)
    projects.append(
        Project(
            title="Duct Control Review",
            tag="#ductcontrol",
            description="Review of the pneumatic duct control systems",
            start_date=review_start,
            end_date=today + timedelta(days=60),
            contract=contract(
                title="Duct Control Review – Ductwork Security Inc.",
                client=ductwork_security,
                signature_date=review_start - timedelta(days=10),
                start_date=review_start,
                rate=Decimal("1000"),
                currency="USD",
                VAT_rate=Decimal("0"),
                VAT_category=TaxCategory.outside_scope,
                unit=TimeUnit.day,
                volume=6,
                bank_account=next(a for a in user.bank_accounts if not a.is_default),
            ),
        )
    )

    # -- Ministry of Information: the pipeline --------------------------------------------

    # Signed and starting in three weeks. None of it is in the calendar yet,
    # so all of it is Contracted revenue.
    heat_pump_start = today + timedelta(days=21)
    heat_pump_end = heat_pump_start + timedelta(days=120)
    projects.append(
        Project(
            title="Heat Pump Conversion",
            tag="#heatpump",
            description="Replace the gas boiler in the Department of Records with an air-source heat pump",
            start_date=heat_pump_start,
            end_date=heat_pump_end,
            contract=contract(
                title="Heat Pump Conversion – Ministry of Information",
                client=ministry,
                signature_date=today - timedelta(days=5),
                start_date=heat_pump_start,
                end_date=heat_pump_end,
                rate=Decimal("85"),
                volume=160,
            ),
        )
    )

    # Quoted and not accepted yet: counts for nothing until it is.
    underfloor_start = today + timedelta(days=45)
    underfloor_end = underfloor_start + timedelta(days=60)
    projects.append(
        Project(
            title="Underfloor Heating",
            tag="#underfloor",
            description="Underfloor heating for Mr. Helpmann's office, quoted at a fixed price",
            stage="Offer",
            start_date=underfloor_start,
            end_date=underfloor_end,
            contract=contract(
                title="Underfloor Heating – Ministry of Information",
                client=ministry,
                start_date=underfloor_start,
                end_date=underfloor_end,
                type=ContractType.fixed_price,
                fixed_price=Decimal("9800"),
            ),
        )
    )

    # An enquiry, nothing quoted yet.
    radiator_start = today + timedelta(days=90)
    projects.append(
        Project(
            title="Radiator Upgrade",
            tag="#radiators",
            description="Panel radiators for the Information Retrieval wing",
            stage="Lead",
            start_date=radiator_start,
            contract=contract(
                title="Radiator Upgrade – Ministry of Information",
                client=ministry,
                start_date=radiator_start,
                rate=Decimal("85"),
            ),
        )
    )

    return {project.tag: project for project in projects}, client_contacts


def create_demo_expenses(today: date) -> List[RecurringExpense]:
    """What Harry's business costs him: fixed and income-dependent, tax-deductible and not.

    One has ended and one starts next month.
    """
    this_month = today.replace(day=1)
    next_month = (this_month + timedelta(days=32)).replace(day=1)
    return [
        # A share of income charged between a floor and a ceiling, like German
        # statutory health insurance for the self-employed.
        RecurringExpense(
            title="Health and care insurance",
            category="health",
            amount=Decimal("0"),
            rate=Decimal("20.5"),
            min_base=Decimal("1318.33"),
            max_base=Decimal("5812.50"),
            period=Cycle.monthly,
            tax_deductible=True,
        ),
        RecurringExpense(
            title="Private pension plan",
            category="pension",
            amount=Decimal("400"),
            period=Cycle.monthly,
        ),
        RecurringExpense(
            title="Liability insurance for heating work",
            category="insurance",
            amount=Decimal("480"),
            period=Cycle.yearly,
            tax_deductible=True,
        ),
        RecurringExpense(
            title="Service van running costs",
            category="operating",
            amount=Decimal("420"),
            period=Cycle.monthly,
            tax_deductible=True,
        ),
        RecurringExpense(
            title="Accountant for the 27B/6 forms",
            category="professional",
            amount=Decimal("350"),
            period=Cycle.quarterly,
            tax_deductible=True,
        ),
        # Billed in dollars, converted at the month's exchange rate.
        RecurringExpense(
            title="Boiler diagnostics software",
            category="operating",
            amount=Decimal("39"),
            currency="USD",
            period=Cycle.monthly,
            tax_deductible=True,
        ),
        RecurringExpense(
            title="Storage unit for spare ducts",
            category="operating",
            amount=Decimal("90"),
            period=Cycle.monthly,
            tax_deductible=True,
            start_date=this_month.replace(year=this_month.year - 2),
            end_date=this_month - timedelta(days=1),
        ),
        RecurringExpense(
            title="Legal insurance against Central Services",
            category="insurance",
            amount=Decimal("300"),
            period=Cycle.yearly,
            tax_deductible=True,
            start_date=next_month,
        ),
    ]


def create_demo_prepayments(today: date) -> List[TaxPrepayment]:
    """Harry's income tax prepayments for this year, raised by a new notice in summer.

    There is no notice for next year yet, so Tuttle carries the last amount on.
    """
    amounts = {3: "2400", 6: "2400", 9: "3000", 12: "3000"}
    return [
        TaxPrepayment(tax_year=today.year, due_date=date(today.year, month, 10), amount=Decimal(amount), currency="EUR")
        for month, amount in amounts.items()
    ]


def create_demo_salary() -> SalaryTarget:
    """What Harry pays himself each month, somewhat less than his income covers."""
    return SalaryTarget(amount=Decimal("2800"), currency="EUR")


def create_demo_goals(today: date) -> List[FinancialGoal]:
    """Revenue targets for this year: one on its way, one already reached."""
    return [
        FinancialGoal(
            title="Yearly revenue",
            target_amount=Decimal("120000.00"),
            target_date=today.replace(month=12, day=31),
        ),
        FinancialGoal(
            title="Workshop tool upgrade",
            target_amount=Decimal("8000.00"),
            target_date=today.replace(month=12, day=31),
        ),
    ]


def create_demo_task_rules(session: Session, today: datetime.date) -> None:
    """Harry's own task rules, besides the two every user starts with.

    One of each kind: repeating and one-off dates, a status change that has
    already produced a task, one that is only watching, a rule for one client,
    and a paused one.
    """

    def made(days_ago: int) -> datetime.datetime:
        return datetime.datetime.combine(today - timedelta(days=days_ago), datetime.time(9))

    first_of_month = today.replace(day=1)
    renewal = date(today.year if today.month < 12 else today.year + 1, 12, 1)
    rules = [
        TaskRule(
            title="Send invoices for {period}",
            kind="date",
            start_date=first_of_month,
            unit="month",
            created_at=made((today - first_of_month).days + 1),
        ),
        TaskRule(
            title="File the VAT return for {period}",
            note="Due by the 10th of the month after the quarter.",
            kind="date",
            start_date=date(today.year, 1, 10),
            unit="month",
            every=3,
            created_at=made((today - date(today.year, 1, 1)).days),
        ),
        TaskRule(
            title="Renew the professional liability insurance",
            note="The policy runs out at the end of the year.",
            kind="date",
            start_date=renewal,
            created_at=made(20),
        ),
        TaskRule(
            title="Follow up on the offer for {project}",
            kind="event",
            event="project=Offer",
            offset=1,
            offset_unit="week",
            created_at=made(30),
        ),
        TaskRule(
            title="Ask {client} for feedback on {project}",
            kind="event",
            event="project=Completed",
            created_at=made(30),
        ),
        TaskRule(
            title="Invoice {contract} for the period ending {date}",
            kind="event",
            event="contract.period_end",
            paused=True,
            created_at=made(30),
        ),
    ]
    central_services = session.exec(select(Client).where(Client.name == "Central Services")).first()
    if central_services:
        rules[4].client_id = central_services.id
    for rule in rules:
        session.add(rule)
    session.flush()

    # The offer went out nine days ago, so its follow-up is due. Projects
    # already completed when the feedback rule was made get no task.
    for project in session.exec(select(Project)).all():
        stage = project.board_stage(today)
        if stage == "Offer":
            session.add(TaskRuleNotice(rule_id=rules[3].id, subject_id=project.id, noticed_on=today - timedelta(days=9)))
        if stage == "Completed" and (not central_services or project.client and project.client.id == central_services.id):
            session.add(TaskRuleNotice(rule_id=rules[4].id, subject_id=project.id, noticed_on=today, already=True))
