"""A contact or client that is created with an address keeps it."""

import pytest

from tuttle.app.core.dispatch import dispatch

ADDRESS = {"street": "Duct Lane", "number": "12", "city": "London", "postal_code": "N1 7AA", "country": "United Kingdom"}


@pytest.mark.parametrize(
    "domain, key, data",
    [
        ("contacts", "contact", {"first_name": "Eugene", "last_name": "Helpmann"}),
        ("clients", "client", {"name": "Information Retrieval"}),
    ],
)
def test_a_new_entry_keeps_its_address(harry_tuttle_db, domain, key, data):
    """The address is stored with the entry, not only returned."""
    result = dispatch(f"{domain}.save", {key: {**data, "address": ADDRESS}})
    assert result["ok"], result["error"]

    [saved] = [entry for entry in dispatch(f"{domain}.get_all", {})["data"] if entry["id"] == result["data"]["id"]]
    assert {field: saved["address"][field] for field in ADDRESS} == ADDRESS
