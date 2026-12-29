"""The time Harry Tuttle plans and tracks."""

import datetime
import random
from datetime import date, timedelta
from typing import List, NamedTuple, Optional
from zoneinfo import ZoneInfo

import ics

from tuttle.model import Project, TimeTrackingItem

# Seeds the demo calendar: installing twice on one day gives the same hours.
DEMO_SEED = 276


# What Harry does on a project without a routine of its own.
HEATING_TASKS = [
    "Thermostat calibration",
    "Radiator bleeding",
    "Boiler diagnostics",
    "Pump pressure test",
    "Flue gas analysis",
    "Pipe insulation check",
    "Expansion vessel service",
    "Control panel firmware update",
    "Heat exchanger cleaning",
    "Safety valve inspection",
]


_CET = ZoneInfo("CET")


def month_start(day: date, months_back: int = 0) -> date:
    """First day of the month *months_back* months before the month of *day*, or after it if negative."""
    index = day.year * 12 + day.month - 1 - months_back
    return date(index // 12, index % 12 + 1, 1)


def add_workdays(day: date, n: int) -> date:
    """The weekday *n* weekdays after *day*, or before it if *n* is negative."""
    step = 1 if n > 0 else -1
    while n:
        day += timedelta(days=step)
        if day.weekday() < 5:
            n -= step
    return day


class _Routine(NamedTuple):
    """How Harry's weeks go on one project."""

    weekdays: tuple  # Monday is 0
    start_hour: int
    hours: tuple  # an entry's length is drawn from these; none for a whole day on site
    chance: float  # of an entry on one of the weekdays
    tasks: tuple
    planned_ahead: bool = True  # emergencies can't be


# Arranged so that no two entries on one day overlap.
_DEMO_ROUTINES = {
    "#heatingengineering": _Routine(
        (1, 3),
        8,
        (3, 3, 4),
        0.9,
        ("Boiler diagnostics", "Flue gas analysis", "Pump pressure test", "Safety valve inspection"),
    ),
    "#modernisation": _Routine((4,), 8, (4, 5), 0.9, ("Plant room installation", "Riser balancing", "Pipework")),
    "#ductinspection": _Routine((4,), 14, (2, 3), 0.9, ("Duct inspection",)),
    "#heatingrepair": _Routine((1,), 13, (2, 3), 0.9, ("Repair at Sam's flat",)),
    "#emergency": _Routine(
        (0, 1, 2, 3, 4),
        17,
        (1, 2, 2, 3),
        0.6,
        ("Callout: burst pipe", "Callout: no hot water", "Callout: radiator leak", "Callout: boiler lockout"),
        planned_ahead=False,
    ),
    "#boilerretrofit": _Routine((0, 2), 8, (), 0.95, ("On site",)),
    "#ductcontrol": _Routine((3,), 13, (4,), 0.8, ("Control valve testing", "Pneumatic line survey", "Review report")),
}


_DEFAULT_ROUTINE = _Routine((0, 1, 2, 3, 4), 9, (1, 2, 3), 0.3, tuple(HEATING_TASKS))


def _calendar_entry(project: Project, routine: _Routine, day: date, rng: random.Random) -> ics.Event:
    """One day's work on *project*: a few hours, or the whole day on site."""
    task = rng.choice(routine.tasks)
    event = ics.Event(name=f"{task} {project.tag}", description=f"{task} for {project.title}")
    if routine.hours:
        begin = datetime.datetime.combine(day, datetime.time(routine.start_hour), tzinfo=_CET)
        event.begin = begin
        event.end = begin + timedelta(hours=rng.choice(routine.hours))
    else:
        event.begin = day
        event.make_all_day()
    return event


def create_fake_calendar(project_list: List[Project], today: Optional[date] = None) -> ics.Calendar:
    """Harry's work calendar: everything he has worked so far, and the next two weeks.

    Each project follows its routine in ``_DEMO_ROUTINES`` between its start
    and end date. Emergencies are only in the calendar once they happened, and
    leads and offers not at all. One appointment carries no project tag, as in
    any real calendar, so Time Tracking asks about it.
    """
    rng = random.Random(DEMO_SEED)
    calendar = ics.Calendar()
    today = today or date.today()
    horizon = today + timedelta(days=14)
    for project in sorted(project_list, key=lambda p: p.tag):
        if project.stage in ("Lead", "Offer"):
            continue
        routine = _DEMO_ROUTINES.get(project.tag, _DEFAULT_ROUTINE)
        day = max(project.start_date, month_start(today, 18))
        last = min(horizon if routine.planned_ahead else today, project.end_date or horizon)
        while day <= last:
            if day.weekday() in routine.weekdays and rng.random() < routine.chance:
                calendar.events.add(_calendar_entry(project, routine, day, rng))
            day += timedelta(days=1)

    meeting = datetime.datetime.combine(add_workdays(today, -4), datetime.time(12), tzinfo=_CET)
    calendar.events.add(
        ics.Event(name="Bloody paperwork with the accountant", begin=meeting, end=meeting + timedelta(hours=1))
    )
    return calendar


def create_demo_manual_entries(today: date) -> List[TimeTrackingItem]:
    """Time logged in Tuttle rather than in the calendar: a time slot, and an amount of time on a day."""
    # Stored as wall-clock time in CET, like entries made in the app.
    slot = datetime.datetime.combine(add_workdays(today, -1), datetime.time(12, 15))
    day = datetime.datetime.combine(add_workdays(today, -2), datetime.time(0))
    return [
        TimeTrackingItem(
            begin=slot,
            end=slot + timedelta(minutes=30),
            duration=timedelta(minutes=30),
            title="Phone triage: no hot water",
            tag="#emergency",
            description="",
        ),
        TimeTrackingItem(
            begin=day,
            end=day + timedelta(minutes=90),
            duration=timedelta(minutes=90),
            title="Ordering spare parts",
            tag="#heatingengineering",
            description="",
            duration_only=True,
        ),
    ]
