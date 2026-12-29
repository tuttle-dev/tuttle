"""Reading the macOS calendar needs no developer tools: the helper is shipped with the app."""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import tuttle.app.timetracking.intent as timetracking_intent
from tuttle import macos_helper
from tuttle.app.core.dispatch import dispatch
from tuttle.calendar import macos

REPO = Path(__file__).resolve().parent.parent


def test_the_installed_app_uses_the_helper_it_ships(monkeypatch):
    """Nothing is compiled, and the path is the one electron-builder copies the helper to."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "/Applications/Tuttle.app/Contents/Resources/tuttle-rpc/tuttle-rpc")
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail(f"ran {args}"))

    helper = macos_helper.helper_app()

    assert helper == Path("/Applications/Tuttle.app/Contents/Resources/TuttleCalendar.app")
    build = json.loads((REPO / "ui" / "package.json").read_text())["build"]
    assert {"from": "../dist/TuttleCalendar.app", "to": helper.name} in build["mac"]["extraResources"]
    assert {"from": "../dist/tuttle-rpc", "to": "tuttle-rpc"} in build["extraResources"]


@pytest.mark.parametrize(
    "method, params",
    [
        ("timetracking.list_system_calendars", {}),
        ("timetracking.import_system_calendar", {"calendar_id": "work"}),
    ],
)
def test_from_source_without_developer_tools_the_error_says_what_to_install(harry_tuttle_db, monkeypatch, method, params):
    """The compiler is not even called: on such a Mac that opens a dialog of the system."""
    commands = []

    def run(command, **kwargs):
        """Answer like a Mac without developer tools."""
        commands.append(command[0])
        return SimpleNamespace(returncode=2)

    monkeypatch.setattr(macos, "_IS_DARWIN", True)
    monkeypatch.setattr(timetracking_intent, "is_available", lambda: True)
    monkeypatch.setattr(subprocess, "run", run)

    result = dispatch(method, params)

    assert not result["ok"]
    assert "xcode-select --install" in result["error"]
    assert commands == ["xcode-select"]


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("swiftc"), reason="needs macOS and swiftc")
def test_the_helper_compiles_and_answers(tmp_path, monkeypatch):
    """Asking for the status needs no permission and shows no prompt. After an update it is compiled again."""
    app = tmp_path / macos_helper.HELPER_NAME
    macos_helper.build_helper(app)

    for command in ("status", "contacts-status"):
        answer = subprocess.run([app / "Contents" / "MacOS" / "TuttleCalendar", command], capture_output=True, text=True)
        assert "auth_status" in json.loads(answer.stdout)

    assert macos_helper._is_up_to_date(app)
    monkeypatch.setitem(macos_helper._INFO_PLIST, "TuttleSourceHash", "of a newer source")
    assert not macos_helper._is_up_to_date(app)
