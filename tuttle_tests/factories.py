"""Random heating-repair records for tests."""

import datetime
import random
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

import faker
import numpy
from loguru import logger

from tuttle.demo.calendar import HEATING_TASKS
from tuttle.documents.invoice import render_invoice
from tuttle.documents.timesheet import render_timesheet
from tuttle.invoicing import generation
from tuttle.model import (
    Address,
    Client,
    Contact,
    Contract,
    Cycle,
    Invoice,
    InvoiceItem,
    Project,
    Timesheet,
    TimeTrackingItem,
    TimeUnit,
    User,
)
from tuttle.storage.data_dir import get_data_dir

_HEATING_INVOICE_ITEMS = [
    ("Labor: boiler service", "hours"),
    ("Replacement valve DN20", "hours"),
    ("Thermostat head Danfoss RA-N", "hours"),
    ("Circulation pump Grundfos UPS", "hours"),
    ("Pipe insulation material", "hours"),
    ("Flue gas measurement", "hours"),
    ("Emergency callout surcharge", "hours"),
    ("Travel to site", "hours"),
]


def create_fake_user(
    fake: faker.Faker,
) -> User:
    """Create a fake user."""
    user = User(
        name=fake.name(),
        email=fake.email(),
        subtitle=fake.job(),
        VAT_number=fake.ean8(),
    )
    return user


def create_fake_contact(
    fake: faker.Faker,
) -> Contact:
    """Create a fake contact with an address."""
    split_address_lines = fake.address().splitlines()
    street_line = split_address_lines[0]
    city_line = split_address_lines[1]
    try:
        street = street_line.split(" ", 1)[0]
        number = street_line.split(" ", 1)[1]
        city = city_line.split(" ")[1]
        postal_code = city_line.split(" ")[0]
    except IndexError:
        street = street_line
        number = ""
        city = city_line
        postal_code = ""
    a = Address(
        street=street,
        number=number,
        city=city,
        postal_code=postal_code,
        country=fake.country(),
    )
    first_name, last_name = fake.name().split(" ", 1)
    contact = Contact(
        first_name=first_name,
        last_name=last_name,
        email=fake.email(),
        company=fake.company(),
        address_id=a.id,
        address=a,
    )
    return contact


def create_fake_address(fake: faker.Faker) -> Address:
    """Create a fake postal address."""
    street_line = fake.street_address()
    city_line = fake.city()
    try:
        street = street_line.rsplit(" ", 1)[0]
        number = street_line.rsplit(" ", 1)[1]
    except IndexError:
        street = street_line
        number = ""
    return Address(
        street=street,
        number=number,
        city=city_line,
        postal_code=fake.postcode(),
        country=fake.country(),
    )


def create_fake_client(
    fake: faker.Faker,
    invoicing_contact: Optional[Contact] = None,
    with_contact: bool = True,
) -> Client:
    """Create a fake client, with an invoicing contact or with an address of its own."""
    vat_number = f"DE{fake.unique.random_number(digits=9, fix_len=True)}"
    if with_contact:
        if invoicing_contact is None:
            invoicing_contact = create_fake_contact(fake)
        return Client(
            name=fake.company(),
            vat_number=vat_number,
            invoicing_contact=invoicing_contact,
        )
    return Client(
        name=fake.company(),
        vat_number=vat_number,
        address=create_fake_address(fake),
    )


def create_fake_contract(
    fake: faker.Faker,
    client: Optional[Client] = None,
) -> Contract:
    """Create a fake contract for the given client."""
    if client is None:
        client = create_fake_client(fake)
    unit = random.choice(list(TimeUnit))
    if unit == TimeUnit.day:
        rate = fake.random_int(200, 1000)
    elif unit == TimeUnit.hour:
        rate = fake.random_int(10, 100)
    else:
        rate = fake.random_int(1, 1000)
    return Contract(
        title=f"{client.name} service contract",
        client=client,
        signature_date=fake.date_this_year(before_today=True),
        start_date=fake.date_this_year(after_today=True),
        rate=rate,
        currency="EUR",
        VAT_rate=Decimal(round(random.uniform(0.05, 0.2), 2)),
        unit=unit,
        units_per_workday=random.randint(1, 12),
        volume=fake.random_int(1, 1000),
        term_of_payment=fake.random_int(1, 31),
        billing_cycle=random.choice([Cycle.weekly, Cycle.monthly, Cycle.quarterly]),
    )


def create_fake_project(
    fake: faker.Faker,
    contract: Optional[Contract] = None,
) -> Project:
    """Create a fake project under the given contract."""
    if contract is None:
        contract = create_fake_contract(fake)

    project_title = fake.bs().replace("/", "-")
    project_tag = f"#{'-'.join(project_title.split(' ')[:2]).lower()}"

    project = Project(
        title=project_title,
        tag=project_tag,
        description=fake.paragraph(nb_sentences=2),
        is_completed=fake.pybool(),
        start_date=datetime.date.today(),
        end_date=datetime.date.today() + datetime.timedelta(days=80),
        contract=contract,
    )
    return project


def invoice_number_counting():
    """Count up from 1, for invoice numbers that never repeat."""
    count = 0
    while True:
        count += 1
        yield count


invoice_number_counter = invoice_number_counting()


def create_fake_timesheet(
    fake: faker.Faker,
    project: Optional[Project] = None,
) -> Timesheet:
    """
    Create a fake timesheet object with random values.

    Args:
    project (Project): The project associated with the timesheet.
    fake (faker.Faker): An instance of the Faker class to generate random values.

    Returns:
    Timesheet: A fake timesheet object.
    """
    if project is None:
        project = create_fake_project(fake)
    timesheet = Timesheet(
        title=f"Timesheet – {project.title}",
        comment=f"Work log for {project.title}",
        date=datetime.date.today(),
        period_start=datetime.date.today() - datetime.timedelta(days=30),
        period_end=datetime.date.today(),
        project=project,
    )
    number_of_items = fake.random_int(min=2, max=5)
    for _ in range(number_of_items):
        task = random.choice(HEATING_TASKS)
        hours = fake.random_int(min=1, max=8)
        begin = fake.date_time_this_year(before_now=True, after_now=False)
        time_tracking_item = TimeTrackingItem(
            timesheet=timesheet,
            begin=begin,
            end=begin + datetime.timedelta(hours=hours),
            duration=datetime.timedelta(hours=hours),
            title=f"{task} {project.tag}",
            tag=project.tag,
            description=task,
        )
        timesheet.items.append(time_tracking_item)
    return timesheet


def create_fake_invoice(
    fake: faker.Faker,
    project: Optional[Project] = None,
    user: Optional[User] = None,
    render: bool = True,
    invoice_date: Optional[date] = None,
    paid: Optional[bool] = None,
    sent: Optional[bool] = None,
    cancelled: bool = False,
) -> Invoice:
    """
    Create a fake invoice object with random values.

    Args:
    project (Project): The project associated with the invoice.
    fake (faker.Faker): An instance of the Faker class to generate random values.
    invoice_date: The date for the invoice. Defaults to today.
    paid: Whether the invoice is paid. Random if None.
    sent: Whether the invoice was sent. Random if None.
    cancelled: Whether the invoice is cancelled.

    Returns:
    Invoice: A fake invoice object.
    """
    if project is None:
        project = create_fake_project(fake)

    if user is None:
        user = create_fake_user(fake)

    inv_date = invoice_date or datetime.date.today()
    invoice_number = f"{inv_date.strftime('%Y-%m-%d')}-{next(invoice_number_counter)}"
    invoice = Invoice(
        number=invoice_number,
        date=inv_date,
        sent=sent if sent is not None else fake.pybool(),
        paid=paid if paid is not None else fake.pybool(),
        cancelled=cancelled,
        contract=project.contract,
        project=project,
        rendered=render,
    )
    contract = project.contract
    item_end = inv_date - timedelta(days=random.randint(1, 10))
    item_start = item_end - timedelta(days=random.randint(5, 25))

    if contract.charges:
        # A contract with additional charges bills one work line at the
        # contractual rate plus a line per charge, the same shape
        # invoicing.generate_invoice produces from tracked time.
        days_worked = Decimal(fake.random_int(min=2, max=5))
        InvoiceItem(
            start_date=item_start,
            end_date=item_end,
            quantity=float(days_worked),
            unit=contract.unit.value,
            unit_price=Decimal(str(contract.rate)),
            description=project.title,
            VAT_rate=contract.VAT_rate,
            VAT_category=contract.VAT_category,
            invoice=invoice,
        )
        # Recurring charges only. A one-time charge belongs on a single
        # invoice, which is settled once the whole history exists — see
        # apply_one_time_charges.
        for charge_item in generation.build_charge_items(
            generation._applicable_charges(contract, None),
            contract=contract,
            billable_quantity=days_worked,
            start_date=item_start,
            end_date=item_end,
        ):
            charge_item.invoice = invoice
    else:
        number_of_items = fake.random_int(min=1, max=4)
        used_items = random.sample(
            _HEATING_INVOICE_ITEMS,
            k=min(number_of_items, len(_HEATING_INVOICE_ITEMS)),
        )
        for desc, unit in used_items:
            unit_price = abs(round(numpy.random.normal(75, 20), 2))
            item_end = inv_date - timedelta(days=random.randint(1, 10))
            item_start = item_end - timedelta(days=random.randint(5, 25))
            InvoiceItem(
                start_date=item_start,
                end_date=item_end,
                quantity=fake.random_int(min=1, max=8),
                unit=unit,
                unit_price=Decimal(unit_price),
                description=desc,
                # Follow the contract: a USD contract to a US client is outside the
                # scope of German VAT, so its items must not carry 19%.
                VAT_rate=contract.VAT_rate,
                VAT_category=contract.VAT_category,
                invoice=invoice,
            )

    # an invoice is created together with a timesheet. For the sake of simplicity, timesheet and invoice items are not linked.
    timesheet = create_fake_timesheet(fake, project)
    # attach timesheet to invoice
    timesheet.invoice = invoice
    assert len(invoice.timesheets) == 1

    if render:
        # render invoice
        try:
            render_invoice(
                user=user,
                invoice=invoice,
                out_dir=get_data_dir() / "Invoices",
                only_final=True,
            )
            logger.info(f"✅ rendered invoice for {project.title}")
        except Exception as ex:
            logger.error(f"❌ Error rendering invoice for {project.title}: {ex}")
            logger.exception(ex)
        # render timesheet
        try:
            render_timesheet(
                user=user,
                timesheet=timesheet,
                out_dir=get_data_dir() / "Timesheets",
                only_final=True,
            )
            logger.info(f"✅ rendered timesheet for {project.title}")
        except Exception as ex:
            logger.error(f"❌ Error rendering timesheet for {project.title}: {ex}")
            logger.exception(ex)

    return invoice
