"""The application log, which users copy into bug reports, holds no business data."""

import base64

import pytest
from loguru import logger

from tuttle.app.core.dispatch import dispatch

CALENDAR = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Tuttle//Test//EN\r\nEND:VCALENDAR\r\n"


@pytest.fixture
def log():
    """Collect the log messages of a test, down to the level the app records."""
    messages = []
    handler = logger.add(lambda message: messages.append(message.record["message"]), level="DEBUG")
    yield messages
    logger.remove(handler)


def test_what_was_entered_is_not_logged(harry_tuttle_db, log):
    """The log names the call and its arguments, not what was typed in."""
    assert dispatch("timetracking.start_timer", {"tag": "#ducts", "title": "Confidential survey"})["ok"]

    assert "Intent: TimeTrackingIntent:start_timer called with: tag, title" in log
    assert not [message for message in log if "#ducts" in message or "Confidential survey" in message]


def test_an_imported_file_is_not_logged(harry_tuttle_db, log):
    """The content of a calendar file stays out of the log."""
    content = base64.b64encode(CALENDAR).decode()
    assert dispatch("timetracking.import_ics", {"content": content, "name": "work.ics"})["ok"]

    assert "Intent: TimeTrackingIntent:import_ics called with: content, name" in log
    assert not [message for message in log if content in message]


def test_ids_stay_in_the_log(harry_tuttle_db, log):
    """An id helps to trace an error and says nothing about the business."""
    dispatch("contacts.get_clients_for_contact", {"contact_id": 1})

    assert "Intent: ContactsIntent:get_clients_for_contact called with: contact_id=1" in log
