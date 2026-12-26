"""Every field a form can save is stored, both for a new entry and for an edited one.

The demo data can't show this: it is built from the models directly, not saved
through the RPC methods the forms call.
"""

import pytest

from tuttle.app.core.dispatch import dispatch
from tuttle.model import Address, Client, Contact, Contract, Project

ADDRESS = {"street": "Duct Lane", "number": "12", "city": "London", "postal_code": "N1 7AA", "country": "United Kingdom"}
OTHER_ADDRESS = {"street": "Rue du Tuyau", "number": "7 bis", "city": "Lyon", "postal_code": "69001", "country": "France"}

TIME_BASED = {
    "title": "Duct inspection",
    "signature_date": "2026-01-10",
    "start_date": "2026-02-01",
    "end_date": "2026-12-31",
    "type": "time_based",
    "rate": 95.5,
    "fixed_price": None,
    "is_completed": False,
    "currency": "GBP",
    "VAT_rate": 0.2,
    "VAT_category": "S",
    "unit": "hour",
    "units_per_workday": 7,
    "volume": 300,
    "expected_units_per_week": 12.5,
    "term_of_payment": 21,
    "billing_cycle": "monthly",
}
FIXED_PRICE = {
    "title": "Duct replacement",
    "signature_date": "2026-03-10",
    "start_date": "2026-04-01",
    "end_date": None,
    "type": "fixed_price",
    "rate": None,
    "fixed_price": 12000.0,
    "is_completed": True,
    "currency": "EUR",
    "VAT_rate": 0.0,
    "VAT_category": "O",
    "unit": "day",
    "units_per_workday": 8,
    "volume": 40,
    "expected_units_per_week": None,  # a fixed price has no pace
    "term_of_payment": 0,
    "billing_cycle": "quarterly",
}

# Domain: model, the fields of a new entry, and the same fields after an edit.
ENTRIES = {
    "contacts": (
        Contact,
        {
            "first_name": "Eugene",
            "last_name": "Helpmann",
            "company": "Central Services",
            "email": "eugene@example.com",
            "address": ADDRESS,
        },
        {
            "first_name": "Gene",
            "last_name": "Helpman",
            "company": "Information Retrieval",
            "email": "gene@example.com",
            "address": OTHER_ADDRESS,
        },
    ),
    "clients": (
        Client,
        {
            "name": "Information Retrieval",
            "vat_number": "GB123456789",
            "buyer_reference": "27B/6",
            "language": "en",
            "address": ADDRESS,
        },
        {
            "name": "Information Adjustments",
            "vat_number": "FR12345678901",
            "buyer_reference": "04011000-12345-34",
            "language": "de",
            "address": OTHER_ADDRESS,
        },
    ),
    "contracts": (Contract, TIME_BASED, FIXED_PRICE),
    "projects": (
        Project,
        {
            "title": "Inspect the ducts",
            "description": "All of them",
            "tag": "#inspect",
            "start_date": "2026-02-01",
            "end_date": "2026-06-30",
            "is_completed": False,
            "stage": "Offer",
        },
        {
            "title": "Replace the ducts",
            "description": "Some of them",
            "tag": "#replace",
            "start_date": "2026-03-01",
            "end_date": None,
            "is_completed": True,
            "stage": "Completed",
        },
    ),
}


def ids(domain: str) -> list[int]:
    """Return the ids of the demo entries of a domain."""
    return [entry["id"] for entry in dispatch(f"{domain}.get_all", {})["data"]]


def links(domain: str, position: int) -> dict:
    """Return the entries an entry of the domain refers to; another position gives other ones."""
    if domain == "clients":
        return {"invoicing_contact_id": ids("contacts")[position]}
    if domain == "projects":
        return {"contract_id": ids("contracts")[position]}
    if domain == "contracts":
        accounts = dispatch("users.get_active", {})["data"]["profile"]["bank_accounts"]
        return {"client_id": ids("clients")[position], "bank_account_id": accounts[0]["id"] if position == 0 else None}
    return {}


def save(domain: str, fields: dict) -> dict:
    """Save an entry as its form does and return it as the views load it."""
    result = dispatch(f"{domain}.save", {domain.removesuffix("s"): fields})
    assert result["ok"], result["error"]
    [stored] = [entry for entry in dispatch(f"{domain}.get_all", {})["data"] if entry["id"] == result["data"]["id"]]
    if "address" in fields:
        stored["address"] = {field: stored.get("address", {}).get(field) for field in ADDRESS}
    return stored


@pytest.mark.parametrize("domain", ENTRIES)
def test_every_field_is_stored(harry_tuttle_db, domain):
    """All fields come back as they were sent, first on creating, then on editing."""
    _, new, edited = ENTRIES[domain]
    new, edited = new | links(domain, 0), edited | links(domain, 1)

    stored = save(domain, new)
    assert {field: stored[field] for field in new} == new

    stored = save(domain, edited | {"id": stored["id"]})
    assert {field: stored[field] for field in edited} == edited


@pytest.mark.parametrize("domain, linked", [("contacts", {}), ("clients", {"invoicing_contact": None})])
def test_what_is_removed_from_an_entry_is_gone(harry_tuttle_db, domain, linked):
    """The forms send null for an address or a contact that was taken out."""
    _, new, _ = ENTRIES[domain]
    stored = save(domain, new | links(domain, 0))

    stored = save(domain, {"id": stored["id"], "address": None, **linked})

    assert stored["address"] == dict.fromkeys(ADDRESS)
    assert stored.get("invoicing_contact_id") is None


@pytest.mark.parametrize("nameless", [{}, {"first_name": " ", "last_name": None, "company": " "}])
def test_a_contact_needs_a_name(harry_tuttle_db, nameless):
    """Without a person or a company it would be an empty row in the list, new or edited."""
    contacts = ids("contacts")
    refusal = "Enter a first name, a last name or a company."

    new = dispatch("contacts.save", {"contact": {"email": "nobody@example.com", **nameless}})
    emptied = {"first_name": "", "last_name": "", "company": None, **nameless}
    edited = dispatch("contacts.save", {"contact": {"id": contacts[0], **emptied}})

    assert (new["ok"], new["error"]) == (edited["ok"], edited["error"]) == (False, refusal)
    assert ids("contacts") == contacts
    assert all(contact["first_name"] for contact in dispatch("contacts.get_all", {})["data"])


@pytest.mark.parametrize("name", [{"first_name": "Sam"}, {"last_name": "Lowry"}, {"company": "Central Services"}])
def test_one_name_is_enough_for_a_contact(harry_tuttle_db, name):
    """A company's address has no person, and some people go by one name."""
    assert save("contacts", name)["id"]


@pytest.mark.parametrize("domain", ENTRIES)
def test_the_entries_above_cover_the_model(harry_tuttle_db, domain):
    """A field added to a model has to be added to its entries here."""
    model, new, edited = ENTRIES[domain]
    fields = {"address" if field == "address_id" else field for field in model.model_fields} - {"id"}

    assert new.keys() | links(domain, 0).keys() == fields
    assert edited.keys() | links(domain, 1).keys() == fields
    assert ADDRESS.keys() == OTHER_ADDRESS.keys() == Address.model_fields.keys() - {"id"}
