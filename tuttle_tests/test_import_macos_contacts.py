"""On a Mac, the contacts of a list in the Contacts app are read for review, like those of a file."""

import base64
import plistlib
from pathlib import Path

import pytest

from tuttle import macos_helper
from tuttle.app.core.dispatch import dispatch
from tuttle.contacts import macos

REPO = Path(__file__).resolve().parent.parent

LISTS = [{"id": "ducts", "title": "Duct people", "source": "iCloud"}]
JILL = b"BEGIN:VCARD\r\nVERSION:3.0\r\nN:Layton;Jill;;;\r\nEND:VCARD\r\n"
SAM = b"BEGIN:VCARD\r\nVERSION:3.0\r\nN:Lowry;Sam;;;\r\nEND:VCARD\r\n"
EXPORTS = {("ducts",): JILL, ("empty",): b"", (): JILL + SAM}


@pytest.fixture
def mac(monkeypatch):
    """A Mac whose helper gives made-up answers; its access can be changed."""
    state = {"auth_status": "full_access"}

    def run(command, *args):
        """Answer like the helper."""
        if state["auth_status"] != "full_access":
            return dict(state)
        if command == "list-contact-lists":
            return {"lists": LISTS, **state}
        assert command == "export-contacts"
        return {"vcard": base64.b64encode(EXPORTS[args]).decode(), **state} if args in EXPORTS else {"error": "gone"}

    monkeypatch.setattr(macos.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(macos_helper, "_run_helper", run)
    return state


def read(**params) -> list[str]:
    """Return the last names of the contacts that are read from a list."""
    result = dispatch("contacts.read_system_list", params)
    assert result["ok"], result["error"]
    return [contact["last_name"] for contact in result["data"]]


def test_a_list_is_chosen_and_read_for_review(mac, harry_tuttle_db):
    """Reading saves nothing. Without a list, all contacts are read."""
    before = dispatch("contacts.get_all", {})["data"]

    assert dispatch("contacts.list_system_lists", {})["data"] == {"lists": LISTS, "auth_status": "full_access"}
    assert read(list_id="ducts") == ["Layton"]
    assert read() == ["Layton", "Lowry"]

    assert dispatch("contacts.get_all", {})["data"] == before


def test_an_empty_list_says_so(mac):
    """It is not mistaken for a failure to read."""
    assert "no contacts" in dispatch("contacts.read_system_list", {"list_id": "empty"})["error"]


def test_an_empty_contacts_app_does_not_offer_another_list(mac, monkeypatch):
    """There may be no other list to choose."""
    monkeypatch.setitem(EXPORTS, (), b"")

    error = dispatch("contacts.read_system_list", {})["error"]

    assert "Contacts app has no contacts" in error
    assert "Choose another" not in error


def test_a_prompt_that_stays_open_is_explained(mac, monkeypatch):
    """macOS waits for the user's answer, and Tuttle stops waiting before that."""
    monkeypatch.setattr(macos_helper, "_run_helper", lambda *args: {"error": macos_helper.TIMEOUT})

    for method in ("list_system_lists", "read_system_list"):
        assert "allow it, then try again" in dispatch(f"contacts.{method}", {})["error"]


def test_without_access_the_user_is_sent_to_the_settings(mac):
    """Asking for the lists succeeds with the status, so that the view can offer the settings."""
    mac["auth_status"] = "denied"

    assert dispatch("contacts.list_system_lists", {})["data"] == {"lists": [], "auth_status": "denied"}
    assert "System Settings" in dispatch("contacts.read_system_list", {"list_id": "ducts"})["error"]


def test_a_failure_offers_the_file_import(mac):
    """A list may be gone since the lists were shown."""
    result = dispatch("contacts.read_system_list", {"list_id": "deleted"})

    assert not result["ok"]
    assert ".vcf" in result["error"]


def test_without_developer_tools_the_error_says_what_to_install(mac, monkeypatch):
    """This only concerns running from source."""

    def run(*args):
        """Fail like a Mac that can't compile the helper."""
        raise macos_helper.DeveloperToolsMissingError

    monkeypatch.setattr(macos_helper, "_run_helper", run)

    for method in ("list_system_lists", "read_system_list"):
        assert "xcode-select --install" in dispatch(f"contacts.{method}", {})["error"]


def test_other_systems_have_no_contacts_app(monkeypatch):
    """The view does not offer it there; the method answers all the same."""
    monkeypatch.setattr(macos.platform, "system", lambda: "Linux")

    assert dispatch("contacts.list_system_lists", {})["data"] == {"lists": [], "auth_status": "not_available"}


def test_the_app_may_ask_for_access():
    """Without the reason macOS ends the helper, and without the entitlement it refuses a signed one."""
    assert macos_helper._INFO_PLIST["NSContactsUsageDescription"]
    entitlements = plistlib.loads((REPO / "ui" / "build" / "entitlements.mac.plist").read_bytes())
    assert entitlements["com.apple.security.personal-information.addressbook"]
