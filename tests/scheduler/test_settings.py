from datetime import time

import pytest

from scheduler import settings
from scheduler.settings import ScheduleConfigError


def test_defaults_run_once():
    s = settings.load()
    assert not s.enabled
    assert s.timezone.key == "Europe/Athens"
    assert s.misfire_grace_minutes == 10
    assert s.status_file == settings.PROJECT_ROOT / "logs" / "scheduler_status.json"


def test_a_half_written_schedule_does_not_block_a_single_run(env):
    env(USE_SCHEDULER="False", SCHEDULE_TIMES="25:99")
    assert settings.load().enabled is False


@pytest.mark.parametrize("values", [
    {},
    {"SCHEDULE_FREQUENCY_HOURS": "6", "SCHEDULE_TIMES": "06:00"},
    {"SCHEDULE_TIMES": "06:00", "SCHEDULE_CRON": "0 7 * * *"},
])
def test_exactly_one_kind(env, values):
    env(USE_SCHEDULER="True", **values)
    with pytest.raises(ScheduleConfigError, match="exactly one"):
        settings.load()


def test_frequency(env):
    env(USE_SCHEDULER="True", SCHEDULE_FREQUENCY_HOURS="0.25", SCHEDULE_START_AT="00:15")
    s = settings.load()
    assert (s.kind, s.frequency_hours, s.start_at) == ("frequency", 0.25, time(0, 15))
    assert s.describe() == "every 0.25 h from 00:15 (Europe/Athens)"


def test_times_and_days(env):
    env(USE_SCHEDULER="True", SCHEDULE_TIMES="06:30, 18:30", SCHEDULE_DAYS="Mon-Fri")
    s = settings.load()
    assert (s.kind, s.times, s.days) == ("times", (time(6, 30), time(18, 30)), "mon-fri")
    assert s.describe() == "at 06:30, 18:30 on mon-fri (Europe/Athens)"


def test_cron(env):
    env(USE_SCHEDULER="True", SCHEDULE_CRON="0 7 1 * *", SCHEDULE_TIMEZONE="UTC")
    s = settings.load()
    assert (s.kind, s.cron, s.timezone.key) == ("cron", "0 7 1 * *", "UTC")


@pytest.mark.parametrize("values, message", [
    ({"SCHEDULE_CRON": "0 7 * * 1-5"}, "by name"),
    ({"SCHEDULE_CRON": "0 7 * *"}, "needs 5 fields"),
    ({"SCHEDULE_CRON": "0 25 * * *"}, "SCHEDULE_CRON"),
    ({"SCHEDULE_TIMES": "6:3"}, "HH:MM"),
    ({"SCHEDULE_TIMES": "24:00"}, "HH:MM"),
    ({"SCHEDULE_TIMES": "06:00", "SCHEDULE_DAYS": "weekdays"}, "not a day name"),
    ({"SCHEDULE_FREQUENCY_HOURS": "0"}, "greater than 0"),
    ({"SCHEDULE_FREQUENCY_HOURS": "six"}, "must be a number"),
    ({"SCHEDULE_FREQUENCY_HOURS": "2", "SCHEDULE_DAYS": "mon-fri"}, "only applies to SCHEDULE_TIMES"),
    ({"SCHEDULE_TIMES": "06:00", "SCHEDULE_START_AT": "00:15"}, "only applies to SCHEDULE_FREQUENCY_HOURS"),
    ({"SCHEDULE_TIMES": "06:00", "SCHEDULE_TIMEZONE": "Athens"}, "unknown time zone"),
])
def test_invalid_schedules(env, values, message):
    env(USE_SCHEDULER="True", **values)
    with pytest.raises(ScheduleConfigError, match=message):
        settings.load()


def test_invalid_switch(env):
    env(USE_SCHEDULER="sometimes")
    with pytest.raises(ScheduleConfigError, match="USE_SCHEDULER must be True or False"):
        settings.load()


def test_daylight_saving_warnings(env):
    env(USE_SCHEDULER="True", SCHEDULE_TIMES="03:30,06:00")
    warnings = settings.dst_conflicts(settings.load())
    assert len(warnings) == 1 and warnings[0].startswith("03:30")
    env(USE_SCHEDULER="True", SCHEDULE_TIMES="03:30", SCHEDULE_TIMEZONE="UTC")
    assert settings.dst_conflicts(settings.load()) == []
