"""macOS EventKit bridge via a native helper app.

On macOS 14+, command-line processes (Python, scripts) cannot trigger the
calendar permission prompt because they lack ``NSCalendarsFullAccessUsageDescription``
in an Info.plist.  This module works around that with a small Swift helper
binary, wrapped in a proper ``.app`` bundle, and runs all EventKit operations
through it.  The helper appears in System Settings → Privacy → Calendars as
"Tuttle Calendar".

The helper is built with the release and shipped inside Tuttle.app, because
compiling it needs Apple's developer tools, which users don't have.  Only
when Tuttle runs from source is it compiled on first use.

On non-macOS platforms every public function degrades gracefully:
``is_available()`` returns False, listing/fetching return empty results.
On macOS, listing and fetching raise a ``CalendarError`` when the helper
fails or has no access, so a failure never looks like an empty calendar.
"""

from __future__ import annotations

import datetime
import json
import platform
import plistlib
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict

import pandas
from loguru import logger

from .calendar import extract_hashtag
from .data_dir import get_data_dir

_IS_DARWIN = platform.system() == "Darwin"

# What the helper reports when it may not read events.
_NO_ACCESS = {"denied", "restricted", "not_determined", "write_only"}


class CalendarError(RuntimeError):
    """The system calendar could not be read; the details are in the log."""


class CalendarAccessError(CalendarError):
    """Tuttle has no permission to read the user's calendars."""


class CalendarNotFoundError(CalendarError):
    """The calendar is no longer on this Mac."""


class DeveloperToolsMissingError(CalendarError):
    """Tuttle runs from source on a Mac that can't compile the helper."""


# ---------------------------------------------------------------------------
# Swift helper source
# ---------------------------------------------------------------------------

_SWIFT_SOURCE = r"""
import EventKit
import Foundation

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

func writeOutput(_ obj: Any, to path: String?) {
    let data = try! JSONSerialization.data(withJSONObject: obj, options: [])
    let json = String(data: data, encoding: .utf8)!
    if let path = path {
        try! json.write(toFile: path, atomically: true, encoding: .utf8)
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
default:
    writeOutput(["error": "unknown command: \(cmd)"], to: outputPath)
    exit(1)
}
"""

_INFO_PLIST = {
    "CFBundleName": "Tuttle Calendar",
    "CFBundleDisplayName": "Tuttle Calendar",
    # Not the id of the helpers that Tuttle up to 5.6 compiled on each Mac: macOS
    # ties a permission to the signature, and this one is signed differently.
    "CFBundleIdentifier": "dev.tuttle.app.calendar-helper",
    "CFBundleVersion": "1.0",
    "CFBundleShortVersionString": "1.0",
    "CFBundlePackageType": "APPL",
    "CFBundleExecutable": "TuttleCalendar",
    "LSUIElement": False,
    "NSCalendarsFullAccessUsageDescription": ("Tuttle needs access to your calendars to import events for time tracking."),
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
        raise RuntimeError(f"Failed to compile calendar helper: {result.stderr}")

    subprocess.run(["codesign", "--force", "--sign", "-", str(app)], capture_output=True, check=True)


def _helper_app() -> Path:
    """Return the helper app: the one inside Tuttle.app, or from source one compiled on first use."""
    if getattr(sys, "frozen", False):
        # Tuttle.app/Contents/Resources holds tuttle-rpc/tuttle-rpc and the helper.
        return Path(sys.executable).parents[1] / HELPER_NAME

    app = get_data_dir() / HELPER_NAME
    if not (app / "Contents" / "MacOS" / _INFO_PLIST["CFBundleExecutable"]).exists():
        if subprocess.run(["xcode-select", "-p"], capture_output=True).returncode != 0:
            raise DeveloperToolsMissingError("no developer tools to compile the calendar helper")
        build_helper(app)
    return app


def _run_helper(*args: str) -> dict:
    """Run the helper via ``open`` so macOS treats it as its own app process
    (required for TCC to check the helper's bundle, not the parent's)."""
    import tempfile

    app_path = _helper_app()

    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
        out_path = tmp.name

    try:
        result = subprocess.run(
            [
                "open",
                "--new",  # else a helper that is still quitting would get the request, and drop it
                "--wait-apps",
                str(app_path),
                "--args",
                *args,
                "--output",
                out_path,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        # Not the exit code: open also fails when the helper is done before it starts to wait.
        answer = Path(out_path).read_text()
        if not answer:
            logger.error(f"Helper launch failed: {result.stderr}")
            return {"error": result.stderr or "helper produced no output"}

        return json.loads(answer)
    except json.JSONDecodeError:
        logger.error("Helper returned invalid JSON")
        return {"error": "invalid helper output"}
    except subprocess.TimeoutExpired:
        logger.error("Helper timed out")
        return {"error": "timeout"}
    finally:
        Path(out_path).unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def is_available() -> bool:
    return _IS_DARWIN


def open_calendar_privacy_settings():
    """Open macOS System Settings → Privacy & Security → Calendars."""
    subprocess.Popen(
        [
            "open",
            "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Privacy_Calendars",
        ]
    )


def _query_helper(*args: str) -> dict:
    """Run the helper and return its answer, or raise ``CalendarError``."""
    try:
        data = _run_helper(*args)
    except DeveloperToolsMissingError:
        raise
    except Exception as ex:
        logger.exception(f"Calendar helper failed on {args[0]}: {ex}")
        raise CalendarError(str(ex)) from ex
    if not isinstance(data, dict) or "error" in data:
        detail = data.get("error") if isinstance(data, dict) else data
        logger.error(f"Calendar helper failed on {args[0]}: {detail}")
        raise CalendarError(str(detail))
    return data


def list_calendars_with_status() -> Dict[str, Any]:
    """Return calendars and auth_status together."""
    if not _IS_DARWIN:
        return {"calendars": [], "auth_status": "not_available"}
    data = _query_helper("list-calendars")
    return {"calendars": data.get("calendars", []), "auth_status": data.get("auth_status", "unknown")}


def fetch_events(
    calendar_id: str,
    from_date: datetime.date,
    to_date: datetime.date,
) -> pandas.DataFrame:
    """Fetch events from a macOS system calendar and return a time-tracking DataFrame.

    An empty frame means the calendar has no events in the range; anything
    that keeps Tuttle from reading them raises a ``CalendarError``.
    """
    if not _IS_DARWIN:
        return _empty_df()

    data = _query_helper("fetch-events", calendar_id, from_date.isoformat(), to_date.isoformat())
    raw_events = data.get("events")
    if not isinstance(raw_events, list):
        logger.error(f"Calendar helper sent no event list: {data}")
        raise CalendarError("no event list in the helper output")
    if not raw_events:
        status = data.get("auth_status")
        if status in _NO_ACCESS:
            logger.warning(f"No access to calendars: {status}")
            raise CalendarAccessError(status)
        # The helper also answers an unknown calendar id with no events.
        calendars = _query_helper("list-calendars").get("calendars", [])
        if not any(cal.get("id") == calendar_id for cal in calendars):
            logger.warning(f"Calendar {calendar_id} is no longer on this Mac")
            raise CalendarNotFoundError(calendar_id)
        return _empty_df()

    rows = []
    for ev in raw_events:
        try:
            begin_dt = datetime.datetime.fromisoformat(ev["begin"])
            end_dt = datetime.datetime.fromisoformat(ev["end"])
        except KeyError, ValueError:
            continue

        title = ev.get("title", "")
        is_all_day = ev.get("all_day", False)
        tag = extract_hashtag(title)
        description = ev.get("description", "")

        def _ts(dt):
            return (
                pandas.Timestamp(dt).tz_convert("CET")
                if dt.tzinfo
                else pandas.Timestamp(dt).tz_localize("UTC").tz_convert("CET")
            )

        if is_all_day and (end_dt - begin_dt).days > 1:
            # Expand multi-day all-day events into one row per day
            day = begin_dt.date()
            end_date = end_dt.date()
            while day < end_date:
                day_start = datetime.datetime.combine(day, datetime.time.min, tzinfo=begin_dt.tzinfo)
                day_end = day_start + datetime.timedelta(days=1)
                rows.append(
                    {
                        "begin": _ts(day_start),
                        "title": title,
                        "description": description,
                        "end": _ts(day_end),
                        "all_day": True,
                        "duration": datetime.timedelta(days=1),
                        "tag": tag,
                    }
                )
                day += datetime.timedelta(days=1)
        else:
            rows.append(
                {
                    "begin": _ts(begin_dt),
                    "title": title,
                    "description": description,
                    "end": _ts(end_dt),
                    "all_day": is_all_day,
                    "duration": end_dt - begin_dt,
                    "tag": tag,
                }
            )

    if not rows:
        return _empty_df()

    df = pandas.DataFrame(rows)
    df = df.set_index("begin")
    return df


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _empty_df() -> pandas.DataFrame:
    df = pandas.DataFrame(columns=["title", "description", "end", "all_day", "duration", "tag"])
    df.index.name = "begin"
    return df
