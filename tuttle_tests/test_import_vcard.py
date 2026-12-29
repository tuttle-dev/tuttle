"""Contacts are read from vCard files of every version, for review before they are saved."""

import base64

import pytest

from tuttle.app.core.dispatch import dispatch
from tuttle.contacts.vcard import read_vcard

NO_ADDRESS = {"street": "", "number": "", "city": "", "postal_code": "", "country": ""}


def vcard(*lines: str, version: str = "3.0") -> bytes:
    """Return the content of a file with one vCard."""
    return "\r\n".join(["BEGIN:VCARD", f"VERSION:{version}", *lines, "END:VCARD", ""]).encode()


def contacts_in(content: bytes) -> list[dict]:
    """Return the contacts in a file, all of whose lines must be readable."""
    contacts, is_complete = read_vcard(content)
    assert is_complete
    return contacts


def parse(content: bytes) -> dict:
    """Send a file to the RPC method the contacts view calls."""
    return dispatch("contacts.parse_vcard", {"content": base64.b64encode(content).decode(), "name": "people.vcf"})


def saved_contacts() -> dict:
    """Return the contacts in the database by id."""
    return {contact["id"]: contact for contact in dispatch("contacts.get_all", {})["data"]}


def test_every_field_of_a_contact():
    """The street line stays whole, and its lines end up in one."""
    [contact] = contacts_in(
        vcard(
            "N:Layton;Jill;;Ms.;",
            "FN:Ms. Jill Layton",
            "ORG:Central Services;Transport",
            "EMAIL;type=INTERNET:jill@example.com",
            "ADR;type=WORK:;;12 Duct Lane\\nFloor 3;London;;N1 7AA;United Kingdom",
        )
    )

    assert contact == {
        "first_name": "Jill",
        "last_name": "Layton",
        "company": "Central Services",
        "email": "jill@example.com",
        "address": {
            "street": "12 Duct Lane, Floor 3",
            "number": "",
            "city": "London",
            "postal_code": "N1 7AA",
            "country": "United Kingdom",
        },
    }


@pytest.mark.parametrize(
    "version, first, preferred",
    [
        ("2.1", "HOME", "WORK;PREF"),
        ("3.0", "type=HOME", "type=WORK;type=pref"),
        ("4.0", "PREF=2", "PREF=1"),
    ],
)
def test_the_preferred_email_and_address_win(version, first, preferred):
    """Each version marks the preferred entry in its own way."""
    [contact] = contacts_in(
        vcard(
            "N:Lowry;Sam",
            f"EMAIL;{first}:first@example.com",
            f"EMAIL;{preferred}:preferred@example.com",
            f"ADR;{first}:;;First Street;;;;",
            f"ADR;{preferred}:;;Preferred Street;;;;",
            version=version,
        )
    )

    assert contact["email"] == "preferred@example.com"
    assert contact["address"]["street"] == "Preferred Street"


def test_without_a_preference_the_first_entry_with_content_wins():
    """An empty line, which some programs write, does not hide the real one."""
    [contact] = contacts_in(
        vcard(
            "N:Lowry;Sam",
            *("ORG:;Transport", "ORG:Central Services", "ORG:Information Retrieval"),
            *("EMAIL:", "EMAIL:a@example.com", "EMAIL:b@example.com"),
            *("ADR:;;;;;;", "ADR:;;;Bath;;;"),
        )
    )

    assert contact["company"] == "Central Services"
    assert contact["email"] == "a@example.com"
    assert contact["address"] == {**NO_ADDRESS, "city": "Bath"}


@pytest.mark.parametrize(
    "city, region, stored",
    [("Springfield", "IL", "Springfield, IL"), ("Berlin", "Berlin", "Berlin"), ("", "Kent", "Kent"), ("Bath", "", "Bath")],
)
def test_the_region_goes_into_the_city(city, region, stored):
    """An address has no field of its own for the state, which must not get lost."""
    [contact] = contacts_in(vcard("N:Lowry;Sam", f"ADR:;;;{city};{region};;"))

    assert contact["address"]["city"] == stored


def test_names_without_first_and_last_name():
    """The full name is not split, and a company's card gives no person."""
    [person] = contacts_in(vcard("FN:Harvey Lime", version="4.0"))
    [company] = contacts_in(vcard("N:;;;;", "FN:Central Services", "ORG:Central Services;"))

    assert (person["first_name"], person["last_name"], person["company"]) == ("Harvey Lime", "", "")
    assert (company["first_name"], company["last_name"], company["company"]) == ("", "", "Central Services")
    assert company["address"] == NO_ADDRESS


@pytest.mark.parametrize(
    "name_line, encoding, name",
    [
        ("N:Müller;Jörg", "utf-8", "Jörg Müller"),
        ("N:Müller;Jörg", "utf-8-sig", "Jörg Müller"),
        ("N:Müller;Jörg", "utf-16", "Jörg Müller"),
        ("N:Müller;Jörg", "cp1252", "Jörg Müller"),
        ("N;CHARSET=windows-1250:Dvořák;Jiří", "cp1250", "Jiří Dvořák"),
        ("N;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:M=C3=BCller;J=C3=B6rg", "ascii", "Jörg Müller"),
        ("N;CHARSET=ISO-8859-1;ENCODING=QUOTED-PRINTABLE:M=FCller;J=F6rg", "ascii", "Jörg Müller"),
        ("N;ENCODING=QUOTED-PRINTABLE:M=FCller;J=F6rg", "ascii", "Jörg Müller"),
        ("N;quoted-printable;charset=utf-8:M=C3=BCller;J=C3=\r\n=B6rg", "ascii", "Jörg Müller"),
        ("N;CHARSET=X-UNKNOWN:Müller;Jörg", "utf-8", "Jörg Müller"),
        ("N;CHARSET=UTF-8:Müller;Jörg", "cp1252", "Jörg Müller"),
    ],
)
def test_names_that_are_not_ascii(name_line, encoding, name):
    """Old files are not Unicode; they declare a charset per line, none, or a wrong one."""
    [contact] = contacts_in(vcard(name_line, version="2.1").decode().encode(encoding))

    assert f"{contact['first_name']} {contact['last_name']}" == name


def test_each_line_has_its_own_encoding():
    """Neither a line in another charset nor one folded within a character spoils the others."""
    [contact] = contacts_in(
        vcard("N:Müller;J")
        .replace(b"M\xc3\xbc", b"M\xc3\r\n \xbc")
        .replace(b"END:", "ORG;CHARSET=windows-1250:Dvořák\r\n".encode("cp1250") + b"END:")
    )

    assert (contact["last_name"], contact["company"]) == ("Müller", "Dvořák")


def test_pictures_and_groups_are_left_out():
    """A picture is not needed, so a damaged one does no harm. A group is no contact."""
    contacts = contacts_in(
        vcard("N:Layton;Jill", "PHOTO;ENCODING=b;TYPE=JPEG:/9j/4AA", " Q=!", "item1.LOGO;BASE64:x")
        + vcard("N:Ducts", "FN:Ducts", "X-ADDRESSBOOKSERVER-KIND:group")
        + vcard("FN:Ducts", "KIND:Group", version="4.0")
    )

    assert [contact["last_name"] for contact in contacts] == ["Layton"]


def test_a_damaged_line_is_left_out_with_a_warning():
    """The rest is still read, but the user learns that something may be missing."""
    damaged = parse(vcard("N:Layton;Jill", "EMAIL jill@example.com"))
    intact = parse(vcard("N:Layton;Jill"))

    assert [contact["last_name"] for contact in damaged["data"]] == ["Layton"]
    assert "people.vcf is damaged in places" in damaged["warning"]
    assert not intact["warning"]


def test_contacts_are_read_for_review_and_saved_one_by_one(harry_tuttle_db):
    """Reading a file saves nothing; what it returns can be saved as it is."""
    before = saved_contacts()

    parsed = parse(vcard("N:Layton;Jill", "EMAIL:jill@example.com") + vcard("N:Lowry;Ida", "ADR:;;;London;;;"))
    assert parsed["ok"], parsed["error"]
    assert [c["first_name"] for c in parsed["data"]] == ["Jill", "Ida"]
    assert saved_contacts() == before

    ids = [dispatch("contacts.save", {"contact": contact})["data"]["id"] for contact in parsed["data"]]
    jill, ida = [saved_contacts()[contact_id] for contact_id in ids]
    assert (jill["email"], jill.get("address")) == ("jill@example.com", None)
    assert ida["address"]["city"] == "London"


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"just some text",
        b"%PDF-1.7\n\x00\xff\xfe",
        b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n",
        vcard("N:Layton;Jill") + b"BEGIN:VCARD\r\nVERSION:3.0\r\nN:Lowry;Sam\r\n",
    ],
    ids=["empty", "text", "pdf", "calendar", "cut off"],
)
def test_a_file_without_readable_contacts_says_what_to_do(content):
    """A file that is cut off is refused as a whole, so that no contact goes missing unnoticed."""
    result = parse(content)

    assert not result["ok"]
    assert "people.vcf" in result["error"]
    assert "Export them again" in result["error"]
