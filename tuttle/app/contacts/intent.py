import base64
from typing import Optional

from loguru import logger

from ...contacts.macos import export_contacts, list_contact_lists, open_contacts_privacy_settings
from ...contacts.vcard import read_vcard
from ...macos_helper import DeveloperToolsMissingError, HelperTimeoutError
from ...model import Address, ClientContact, Contact
from ..core.abstractions import CrudIntent
from ..core.intent_result import IntentResult, fails_with

_NO_CONTACTS_IN_VCARD = (
    "No contacts could be read from {name}. Export them again from your address book as a vCard (.vcf) file and import that."
)
_DAMAGED_VCARD = "{name} is damaged in places. Compare the contacts with your address book before you accept them."
_NO_CONTACTS_ACCESS = "Tuttle has no access to your contacts. Allow it in System Settings, then try again."
_CONTACTS_UNREADABLE = "Your contacts could not be read. Try again, or export them as a vCard (.vcf) file and import that."
_NO_DEVELOPER_TOOLS = (
    "Running from source, Tuttle needs Apple's developer tools to read your contacts. "
    'Run "xcode-select --install" in the Terminal, then try again.'
)
_NO_ANSWER = "macOS did not answer in time. If it asks whether Tuttle may access your contacts, allow it, then try again."
_EMPTY_LIST = "This list has no contacts. Choose another one."
_EMPTY_CONTACTS_APP = (
    "The Contacts app has no contacts. If yours are kept elsewhere, export them as a vCard (.vcf) file and import that."
)


def _system_contacts_error(ex: Exception) -> IntentResult:
    """Say what to do when the Contacts app of the Mac can't be read."""
    if isinstance(ex, PermissionError):
        message = _NO_CONTACTS_ACCESS
    elif isinstance(ex, DeveloperToolsMissingError):
        message = _NO_DEVELOPER_TOOLS
    elif isinstance(ex, HelperTimeoutError):
        message = _NO_ANSWER
    else:
        logger.exception(ex)
        message = _CONTACTS_UNREADABLE
    return IntentResult(was_intent_successful=False, error_msg=message)


class ContactsIntent(CrudIntent):
    """Contact CRUD with validation and referential integrity."""

    entity_type = Contact
    entity_name = "contact"
    deletion_guards = [
        ("invoicing_contact_of", "clients", lambda c: c.name),
    ]
    __save_nested__ = {"address": Address}
    __save_skip__ = {"invoicing_contact_of", "client_contacts"}

    def get_all_clients_as_map(self) -> dict:
        """Return all clients as {id: {id, name}} for the association picker."""
        from ...model import Client

        try:
            clients = self.query(Client)
            return {c.id: {"id": c.id, "name": c.name} for c in clients}
        except Exception:
            return {}

    @fails_with("Failed to load clients for this contact", append_exception=True)
    def get_clients_for_contact(self, contact_id: int) -> IntentResult:
        """Return ClientContact associations enriched with client_name."""
        assocs = self.query_where(ClientContact, "contact_id", contact_id)
        result = []
        for a in assocs:
            d = a.model_dump()
            if a.client:
                d["client_name"] = a.client.name
            result.append(d)
        return IntentResult(was_intent_successful=True, data=result)

    @fails_with("Failed to add client to contact", append_exception=True)
    def add_client_to_contact(self, contact_id: int, client_id: int, role: str | None = None) -> IntentResult:
        """Create a ClientContact association from the contact side."""
        assoc = ClientContact(client_id=client_id, contact_id=contact_id, role=role)
        self.store(assoc)
        return IntentResult(was_intent_successful=True, data=assoc)

    @fails_with("Failed to remove client from contact", append_exception=True)
    def remove_client_contact(self, association_id: int) -> IntentResult:
        """Delete a ClientContact association by its id."""
        self.delete_by_id(ClientContact, association_id)
        return IntentResult(was_intent_successful=True)

    @fails_with("Failed to update contact role", append_exception=True)
    def update_client_contact_role(self, association_id: int, role: str | None) -> IntentResult:
        """Update the role on a ClientContact association."""
        assoc = self.query_by_id(ClientContact, association_id)
        if assoc is None:
            return IntentResult(
                was_intent_successful=False,
                error_msg="Association not found.",
            )
        assoc.role = role
        self.store(assoc)
        return IntentResult(was_intent_successful=True, data=assoc)

    def parse_vcard(self, content: str, name: str) -> IntentResult:
        """Return the contacts in a base64-encoded .vcf file for review. Nothing is saved."""
        try:
            contacts, is_complete = read_vcard(base64.b64decode(content))
        except Exception as ex:
            logger.exception(ex)
            contacts, is_complete = [], False
        if not contacts:
            return IntentResult(was_intent_successful=False, error_msg=_NO_CONTACTS_IN_VCARD.format(name=name))
        return IntentResult(
            was_intent_successful=True, data=contacts, warning="" if is_complete else _DAMAGED_VCARD.format(name=name)
        )

    def list_system_lists(self) -> IntentResult:
        """Return the lists of the Contacts app on a Mac, and whether Tuttle may read them."""
        try:
            return IntentResult(was_intent_successful=True, data=list_contact_lists())
        except Exception as ex:
            return _system_contacts_error(ex)

    def read_system_list(self, list_id: Optional[str] = None) -> IntentResult:
        """Return the contacts in a list of the Contacts app, or all of them, for review. Nothing is saved."""
        try:
            contacts = read_vcard(export_contacts(list_id)).contacts
        except Exception as ex:
            return _system_contacts_error(ex)
        if not contacts:
            return IntentResult(was_intent_successful=False, error_msg=_EMPTY_LIST if list_id else _EMPTY_CONTACTS_APP)
        return IntentResult(was_intent_successful=True, data=contacts)

    def open_system_settings(self) -> IntentResult:
        """Open the page of System Settings where access to the contacts is allowed."""
        open_contacts_privacy_settings()
        return IntentResult(was_intent_successful=True)

    def _validated_save(self, contact: Contact) -> IntentResult:
        if contact.address and contact.address.is_empty:
            contact.address = None
            contact.address_id = None
        return self.save(contact)
