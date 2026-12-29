"""The small macOS app through which Tuttle reads calendars and contacts.

On macOS 14+, command-line processes (Python, scripts) cannot trigger a
permission prompt because they lack usage descriptions such as
``NSCalendarsFullAccessUsageDescription`` in an Info.plist.  This module works
around that with a small Swift binary, wrapped in a proper ``.app`` bundle.
The helper appears in System Settings → Privacy as "Tuttle".

The helper is built with the release and shipped inside Tuttle.app, because
compiling it needs Apple's developer tools, which users don't have.  Only
when Tuttle runs from source is it compiled on first use.
"""

from __future__ import annotations

import hashlib
import json
import platform
import plistlib
import subprocess
import sys
import tempfile
from pathlib import Path

from loguru import logger

from .storage.data_dir import get_data_dir

# What the helper reports when it may not read calendars or contacts.
NO_ACCESS = {"denied", "restricted", "not_determined", "write_only"}

TIMEOUT = "timeout"


class HelperError(RuntimeError):
    """The helper could not do its job; the details are in the log."""


class HelperTimeoutError(HelperError):
    """The helper took too long, most likely because macOS still asks the user for access."""


class DeveloperToolsMissingError(HelperError):
    """Tuttle runs from source on a Mac that can't compile the helper."""


# ---------------------------------------------------------------------------
# Swift helper source
# ---------------------------------------------------------------------------

_SWIFT_SOURCE = r"""
import Contacts
import EventKit
import Foundation

// -- calendars --
let store = EKEventStore()

func authStatus() -> String {
    let s = EKEventStore.authorizationStatus(for: .event)
    switch s {
    case .notDetermined: return "not_determined"
    case .restricted:    return "restricted"
    case .denied:        return "denied"
    case .fullAccess:    return "full_access"
    case .writeOnly:     return "write_only"
    @unknown default:    return "unknown"
    }
}

func requestAccess() -> Bool {
    let sem = DispatchSemaphore(value: 0)
    var ok = false
    if #available(macOS 14.0, *) {
        store.requestFullAccessToEvents { granted, _ in
            ok = granted; sem.signal()
        }
    } else {
        store.requestAccess(to: .event) { granted, _ in
            ok = granted; sem.signal()
        }
    }
    sem.wait()
    return ok
}

func listCalendars() -> [[String: String]] {
    store.calendars(for: .event).map { cal in
        ["id": cal.calendarIdentifier,
         "title": cal.title,
         "source": cal.source.title]
    }
}

func fetchEvents(calendarId: String, from: String, to: String) -> [[String: Any]] {
    let df = ISO8601DateFormatter()
    df.formatOptions = [.withFullDate]
    guard let start = df.date(from: from),
          let end = Calendar.current.date(byAdding: .day, value: 1, to: df.date(from: to) ?? Date())
    else { return [] }

    guard let cal = store.calendars(for: .event).first(where: { $0.calendarIdentifier == calendarId })
    else { return [] }

    let pred = store.predicateForEvents(withStart: start, end: end, calendars: [cal])
    let events = store.events(matching: pred)

    return events.map { ev in
        let begin = ev.startDate ?? Date()
        let finish = ev.endDate ?? begin
        let dur = finish.timeIntervalSince(begin) / 3600.0
        let row: [String: Any] = [
            "begin": ISO8601DateFormatter().string(from: begin),
            "end": ISO8601DateFormatter().string(from: finish),
            "title": ev.title ?? "",
            "description": ev.notes ?? "",
            "all_day": ev.isAllDay,
            "duration_hours": (dur * 100).rounded() / 100,
        ]
        return row
    }
}

// -- contacts --
let contactStore = CNContactStore()

func contactsAuthStatus() -> String {
    switch CNContactStore.authorizationStatus(for: .contacts) {
    case .notDetermined: return "not_determined"
    case .restricted:    return "restricted"
    case .denied:        return "denied"
    case .authorized:    return "full_access"
    @unknown default:    return "unknown"
    }
}

func requestContactsAccess() -> Bool {
    let sem = DispatchSemaphore(value: 0)
    var ok = false
    contactStore.requestAccess(for: .contacts) { granted, _ in
        ok = granted; sem.signal()
    }
    sem.wait()
    return ok
}

func listContactLists() throws -> [[String: String]] {
    try contactStore.containers(matching: nil).flatMap { container in
        let inContainer = CNGroup.predicateForGroupsInContainer(withIdentifier: container.identifier)
        return try contactStore.groups(matching: inContainer).map { list in
            ["id": list.identifier, "title": list.name, "source": container.name]
        }
    }
}

// The contacts of a list as vCard, or of all lists without an id.
func exportContacts(listId: String?) throws -> Data {
    let keys = [CNContactVCardSerialization.descriptorForRequiredKeys()]
    var found: [CNContact] = []
    if let listId = listId {
        let inList = CNContact.predicateForContactsInGroup(withIdentifier: listId)
        found = try contactStore.unifiedContacts(matching: inList, keysToFetch: keys)
    } else {
        try contactStore.enumerateContacts(with: CNContactFetchRequest(keysToFetch: keys)) { contact, _ in
            found.append(contact)
        }
    }
    return try CNContactVCardSerialization.data(with: found)
}

func writeOutput(_ obj: Any, to path: String?) {
    let data = try! JSONSerialization.data(withJSONObject: obj, options: [])
    let json = String(data: data, encoding: .utf8)!
    if let path = path {
        // Fails if Tuttle has stopped waiting; then nobody needs the answer.
        try? json.write(toFile: path, atomically: true, encoding: .utf8)
    } else {
        print(json)
    }
}

// -- main --
var args = Array(CommandLine.arguments.dropFirst())

// Extract --output <path> if present
var outputPath: String? = nil
if let idx = args.firstIndex(of: "--output"), idx + 1 < args.count {
    outputPath = args[idx + 1]
    args.removeSubrange(idx...idx+1)
}

guard let cmd = args.first else {
    writeOutput(["error": "usage: TuttleCalendar <command> [--output <path>]"], to: outputPath)
    exit(1)
}

switch cmd {
case "status":
    writeOutput(["auth_status": authStatus()], to: outputPath)
case "request-access":
    let ok = requestAccess()
    writeOutput(["granted": ok, "auth_status": authStatus()], to: outputPath)
case "list-calendars":
    if !requestAccess() {
        writeOutput(["calendars": [] as [Any], "auth_status": authStatus()], to: outputPath)
    } else {
        writeOutput(["calendars": listCalendars(), "auth_status": authStatus()], to: outputPath)
    }
case "fetch-events":
    guard args.count >= 4 else {
        writeOutput(["error": "usage: fetch-events <cal_id> <from> <to>"], to: outputPath)
        exit(1)
    }
    if !requestAccess() {
        writeOutput(["events": [] as [Any], "auth_status": authStatus()], to: outputPath)
    } else {
        let evts = fetchEvents(calendarId: args[1], from: args[2], to: args[3])
        writeOutput(["events": evts, "auth_status": authStatus()], to: outputPath)
    }
case "contacts-status":
    writeOutput(["auth_status": contactsAuthStatus()], to: outputPath)
case "list-contact-lists", "export-contacts":
    guard requestContactsAccess() else {
        writeOutput(["auth_status": contactsAuthStatus()], to: outputPath)
        break
    }
    do {
        var answer: [String: Any] = ["auth_status": contactsAuthStatus()]
        if cmd == "list-contact-lists" {
            answer["lists"] = try listContactLists()
        } else {
            answer["vcard"] = try exportContacts(listId: args.count > 1 ? args[1] : nil).base64EncodedString()
        }
        writeOutput(answer, to: outputPath)
    } catch {
        writeOutput(["error": "\(error)"], to: outputPath)
        exit(1)
    }
default:
    writeOutput(["error": "unknown command: \(cmd)"], to: outputPath)
    exit(1)
}
"""

_INFO_PLIST = {
    # macOS asks for access in this name.
    "CFBundleName": "Tuttle",
    "CFBundleDisplayName": "Tuttle",
    # Not the id of the helpers that Tuttle up to 5.6 compiled on each Mac: macOS
    # ties a permission to the signature, and this one is signed differently.
    "CFBundleIdentifier": "dev.tuttle.app.calendar-helper",
    "CFBundleVersion": "1.0",
    "CFBundleShortVersionString": "1.0",
    "CFBundlePackageType": "APPL",
    "CFBundleExecutable": "TuttleCalendar",
    "LSUIElement": False,
    "NSCalendarsFullAccessUsageDescription": "Tuttle needs access to your calendars to import events for time tracking.",
    "NSContactsUsageDescription": "Tuttle needs access to your contacts to import the ones you choose.",
    # Tells a helper compiled from an older source apart.
    "TuttleSourceHash": hashlib.sha256(_SWIFT_SOURCE.encode()).hexdigest(),
}


# ---------------------------------------------------------------------------
# Helper app lifecycle
# ---------------------------------------------------------------------------


HELPER_NAME = "TuttleCalendar.app"

# The oldest macOS that Electron runs on. Without it, swiftc targets the build machine's.
_MIN_MACOS = "12.0"


def build_helper(app: Path) -> None:
    """Compile the Swift helper into the bundle *app*, for the architecture of this Mac."""
    macos_dir = app / "Contents" / "MacOS"
    macos_dir.mkdir(parents=True, exist_ok=True)
    with open(app / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump(_INFO_PLIST, f)

    logger.info(f"Compiling {HELPER_NAME}…")
    result = subprocess.run(
        [
            "swiftc",
            "-O",
            "-target",
            f"{platform.machine()}-apple-macos{_MIN_MACOS}",
            "-o",
            str(macos_dir / _INFO_PLIST["CFBundleExecutable"]),
            "-",
        ],
        input=_SWIFT_SOURCE,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        logger.error(f"swiftc failed: {result.stderr}")
        raise RuntimeError(f"Failed to compile the helper: {result.stderr}")

    subprocess.run(["codesign", "--force", "--sign", "-", str(app)], capture_output=True, check=True)


def _is_up_to_date(app: Path) -> bool:
    """Tell whether *app* was compiled from the current source."""
    if not (app / "Contents" / "MacOS" / _INFO_PLIST["CFBundleExecutable"]).exists():
        return False
    with open(app / "Contents" / "Info.plist", "rb") as f:
        return plistlib.load(f) == _INFO_PLIST


def helper_app() -> Path:
    """Return the helper app: the one inside Tuttle.app, or from source one compiled on first use."""
    if getattr(sys, "frozen", False):
        # Tuttle.app/Contents/Resources holds tuttle-rpc/tuttle-rpc and the helper.
        return Path(sys.executable).parents[1] / HELPER_NAME

    app = get_data_dir() / HELPER_NAME
    if not _is_up_to_date(app):
        if subprocess.run(["xcode-select", "-p"], capture_output=True).returncode != 0:
            raise DeveloperToolsMissingError("no developer tools to compile the helper")
        build_helper(app)
    return app


def _run_helper(*args: str) -> dict:
    """Run the helper via ``open`` so macOS treats it as its own app process
    (required for TCC to check the helper's bundle, not the parent's)."""
    app_path = helper_app()

    try:
        # In a folder of its own: an answer that comes after the timeout has no place to go,
        # so no contacts or calendar entries are left behind.
        with tempfile.TemporaryDirectory() as folder:
            out_path = Path(folder) / "answer.json"
            result = subprocess.run(
                [
                    "open",
                    "--new",  # else a helper that is still quitting would get the request, and drop it
                    "--wait-apps",
                    str(app_path),
                    "--args",
                    *args,
                    "--output",
                    str(out_path),
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            # Not the exit code: open also fails when the helper is done before it starts to wait.
            answer = out_path.read_text() if out_path.exists() else ""
        if not answer:
            logger.error(f"Helper launch failed: {result.stderr}")
            return {"error": result.stderr or "helper produced no output"}

        return json.loads(answer)
    except json.JSONDecodeError:
        logger.error("Helper returned invalid JSON")
        return {"error": "invalid helper output"}
    except subprocess.TimeoutExpired:
        logger.error("Helper timed out")
        return {"error": TIMEOUT}


def query_helper(*args: str) -> dict:
    """Run the helper and return its answer, or raise ``HelperError``."""
    try:
        data = _run_helper(*args)
    except DeveloperToolsMissingError:
        raise
    except Exception as ex:
        logger.exception(f"Helper failed on {args[0]}: {ex}")
        raise HelperError(str(ex)) from ex
    if not isinstance(data, dict) or "error" in data:
        detail = data.get("error") if isinstance(data, dict) else data
        logger.error(f"Helper failed on {args[0]}: {detail}")
        raise HelperTimeoutError(TIMEOUT) if detail == TIMEOUT else HelperError(str(detail))
    return data
