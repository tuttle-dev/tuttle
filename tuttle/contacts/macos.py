"""Reading the lists of the Contacts app of a Mac, through the helper app in ``macos_helper``."""

import base64
import platform
import subprocess
from typing import Any, Dict, Optional

from ..macos_helper import NO_ACCESS, query_helper


def list_contact_lists() -> Dict[str, Any]:
    """Return the lists and auth_status together; asks for access on first use."""
    if platform.system() != "Darwin":
        return {"lists": [], "auth_status": "not_available"}
    answer = query_helper("list-contact-lists")
    return {"lists": answer.get("lists", []), "auth_status": answer["auth_status"]}


def export_contacts(list_id: Optional[str] = None) -> bytes:
    """Return the contacts of a list as vCard, or all contacts without a list."""
    answer = query_helper("export-contacts", *([list_id] if list_id else []))
    if answer["auth_status"] in NO_ACCESS:
        raise PermissionError("no access to the contacts")
    return base64.b64decode(answer["vcard"])


def open_contacts_privacy_settings() -> None:
    """Open System Settings → Privacy & Security → Contacts."""
    subprocess.Popen(["open", "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Privacy_Contacts"])
