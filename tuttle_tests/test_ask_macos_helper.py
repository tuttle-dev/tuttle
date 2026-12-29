"""Every request to the macOS helper gets the helper's answer.

The helper is started through macOS' ``open``, which handed a request to a
helper that was still quitting, and reported an error when the helper was done
too fast. ``open`` is replaced by a stub here; no test starts the helper.
"""

import subprocess
from pathlib import Path

import pytest

import tuttle.macos_helper as macos_helper

ANSWER = '{"auth_status": "full_access"}'
TOO_FAST = "Unable to block on applications (initial call to kevent() failed: No such process)"


@pytest.fixture
def start(monkeypatch):
    """Return a function that sets what ``open`` does, and gives the commands it got."""
    commands = []

    def set_outcome(answer="", exit_code=0, message=""):
        """Let the helper write ``answer``, and ``open`` end with ``exit_code`` and ``message``."""

        def run(command, **_):
            """Stand in for ``open``."""
            commands.append(command)
            with open(command[command.index("--output") + 1], "w") as output:
                output.write(answer)
            return subprocess.CompletedProcess(command, exit_code, stdout="", stderr=message)

        monkeypatch.setattr(macos_helper.subprocess, "run", run)
        return commands

    monkeypatch.setattr(macos_helper, "helper_app", lambda: Path("Helper.app"))
    return set_outcome


def test_a_request_never_goes_to_a_helper_that_is_still_quitting(start):
    """Each request starts a helper of its own."""
    commands = start(ANSWER)

    macos_helper._run_helper("status")

    assert "--new" in commands[0][: commands[0].index("--args")]


def test_an_answer_counts_when_the_helper_was_done_too_fast(start):
    """``open`` fails if the helper ends before it can wait for it; the answer is there."""
    start(ANSWER, exit_code=1, message=TOO_FAST)

    assert macos_helper._run_helper("status") == {"auth_status": "full_access"}


@pytest.mark.parametrize(
    "exit_code, message, error",
    [(1, "The application cannot be opened.", "The application cannot be opened."), (0, "", "helper produced no output")],
)
def test_a_helper_without_an_answer_is_an_error(start, exit_code, message, error):
    """Without an answer, the message of ``open`` says why, if it has one."""
    start(exit_code=exit_code, message=message)

    assert macos_helper._run_helper("status") == {"error": error}


def test_an_answer_after_the_timeout_leaves_nothing_behind(monkeypatch):
    """It may hold contacts, so it must not stay in the temporary folder."""
    outputs = []

    def run(command, timeout, **_):
        """Stand in for ``open`` while macOS waits for the user."""
        outputs.append(Path(command[command.index("--output") + 1]))
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(macos_helper, "helper_app", lambda: Path("Helper.app"))
    monkeypatch.setattr(macos_helper.subprocess, "run", run)

    assert macos_helper._run_helper("export-contacts") == {"error": macos_helper.TIMEOUT}
    with pytest.raises(FileNotFoundError):
        outputs[0].write_text("late")
