"""
Scheduler settings, read from the environment and .env when start() runs.

USE_SCHEDULER                    False   False: run the job once and exit. True: run it on the schedule.

Set exactly one of these three (with USE_SCHEDULER=True):
SCHEDULE_FREQUENCY_HOURS                 every N hours; decimals allowed (0.25 = every 15 minutes)
SCHEDULE_TIMES                           times of day, HH:MM, comma-separated (06:30,18:30)
SCHEDULE_CRON                            cron expression, 5 fields; day of week by name (0 7 * * mon-fri)

Optional:
SCHEDULE_START_AT                        HH:MM to line SCHEDULE_FREQUENCY_HOURS up with the clock
                                         (00:15 with 6 hours -> 00:15, 06:15, 12:15, 18:15)
SCHEDULE_DAYS                            days for SCHEDULE_TIMES, by name: mon-fri | mon,wed,fri | sat,sun;
                                         empty = every day
SCHEDULE_TIMEZONE                Europe/Athens
SCHEDULE_RUN_AT_START            False   also run once right after starting
SCHEDULE_MISFIRE_GRACE_MINUTES   10      a run may start this late (busy or asleep machine); later runs are skipped
SCHEDULE_STATUS_FILE             logs/scheduler_status.json   heartbeat and last run, read by the Docker health check
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import _env

PROJECT_ROOT = _env.PROJECT_ROOT
DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_TIME_PATTERN = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


class ScheduleConfigError(ValueError):
    """A scheduler setting is missing or invalid. exit_code 2 = setup problem."""

    exit_code = 2


@dataclass(frozen=True)
class ScheduleSettings:
    enabled: bool
    frequency_hours: float | None
    start_at: time | None
    times: tuple[time, ...]
    days: str | None
    cron: str | None
    timezone: ZoneInfo
    run_at_start: bool
    misfire_grace_minutes: float
    status_file: Path

    @property
    def kind(self) -> str:
        if self.frequency_hours:
            return "frequency"
        if self.times:
            return "times"
        return "cron"

    def describe(self) -> str:
        """The schedule in words, e.g. 'at 06:30, 18:30 on mon-fri (Europe/Athens)'."""
        zone = f"({self.timezone.key})"
        if self.frequency_hours:
            hours = f"{self.frequency_hours:g} h"
            anchor = f" from {self.start_at:%H:%M}" if self.start_at else ""
            return f"every {hours}{anchor} {zone}"
        if self.times:
            days = f" on {self.days}" if self.days else " every day"
            return f"at {', '.join(f'{t:%H:%M}' for t in self.times)}{days} {zone}"
        return f"cron '{self.cron}' {zone}"


def load(require_schedule: bool = False) -> ScheduleSettings:
    """
    Read the settings. The schedule itself is validated when USE_SCHEDULER=True or require_schedule=True;
    with USE_SCHEDULER=False a half-written schedule does not stop a single run.
    """
    try:
        enabled = _env.get_bool("USE_SCHEDULER", False)
        validate = enabled or require_schedule
        timezone = _timezone(_env.get("SCHEDULE_TIMEZONE", "Europe/Athens"))
        frequency = _env.get_float("SCHEDULE_FREQUENCY_HOURS", None, minimum=0)
        times_raw = _env.get_list("SCHEDULE_TIMES")
        cron = _env.get("SCHEDULE_CRON")
        start_at_raw = _env.get("SCHEDULE_START_AT")
        days_raw = _env.get("SCHEDULE_DAYS")
        misfire = _env.get_float("SCHEDULE_MISFIRE_GRACE_MINUTES", 10.0, minimum=0)
        run_at_start = _env.get_bool("SCHEDULE_RUN_AT_START", False)
        status_file = Path(_env.get("SCHEDULE_STATUS_FILE", "logs/scheduler_status.json")).expanduser()
    except _env.SettingError as exc:
        raise ScheduleConfigError(str(exc)) from None

    times = tuple(_time(t, "SCHEDULE_TIMES") for t in times_raw) if validate else ()
    start_at = _time(start_at_raw, "SCHEDULE_START_AT") if (validate and start_at_raw) else None
    days = _days(days_raw) if (validate and days_raw) else None

    if validate:
        chosen = [key for key, value in (("SCHEDULE_FREQUENCY_HOURS", frequency), ("SCHEDULE_TIMES", times),
                                          ("SCHEDULE_CRON", cron)) if value]
        if len(chosen) != 1:
            found = ", ".join(chosen) if chosen else "none of them"
            raise ScheduleConfigError(
                "Set exactly one of SCHEDULE_FREQUENCY_HOURS, SCHEDULE_TIMES, SCHEDULE_CRON in .env "
                f"(found: {found})"
            )
        if start_at and not frequency:
            raise ScheduleConfigError("SCHEDULE_START_AT only applies to SCHEDULE_FREQUENCY_HOURS")
        if days and not times:
            raise ScheduleConfigError(
                "SCHEDULE_DAYS only applies to SCHEDULE_TIMES; for other days-based schedules use SCHEDULE_CRON, "
                "e.g. 0 */2 * * mon-fri for every 2 hours on weekdays"
            )
        if cron:
            _check_cron(cron)

    return ScheduleSettings(
        enabled=enabled,
        frequency_hours=frequency,
        start_at=start_at,
        times=times,
        days=days,
        cron=cron,
        timezone=timezone,
        run_at_start=run_at_start,
        misfire_grace_minutes=misfire,
        status_file=status_file if status_file.is_absolute() else PROJECT_ROOT / status_file,
    )


def dst_conflicts(s: ScheduleSettings, days: int = 366) -> list[str]:
    """
    Warnings for clock times that do not exist, or occur twice, on a daylight saving change day in the
    next `days` days (in Athens: 03:00-03:59 on the last Sunday of March and of October). Runs at such
    times can move by an hour or happen twice on those days.
    """
    clock_times = list(s.times) + ([s.start_at] if s.start_at else [])
    if not clock_times:
        return []
    today = datetime.now(s.timezone).date()
    warnings = []
    for clock_time in clock_times:
        for offset in range(days):
            day = today + timedelta(days=offset)
            local = datetime.combine(day, clock_time, tzinfo=s.timezone)
            # In a gap or an overlap, the two readings of the same clock time have different UTC offsets.
            if local.replace(fold=0).utcoffset() != local.replace(fold=1).utcoffset():
                warnings.append(
                    f"{clock_time:%H:%M} does not exist or occurs twice on {day} ({s.timezone.key} clock change): "
                    f"a run at that time can move by an hour or happen twice that day"
                )
                break
    return warnings


def _timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ScheduleConfigError(f"SCHEDULE_TIMEZONE: unknown time zone {name!r} (e.g. Europe/Athens, UTC)") from None


def _time(value: str, key: str) -> time:
    match = _TIME_PATTERN.match(value.strip())
    if not match:
        raise ScheduleConfigError(f"{key}: {value!r} is not a time in HH:MM format (00:00 to 23:59)")
    return time(int(match.group(1)), int(match.group(2)))


def _days(value: str) -> str:
    """Validate a day list (mon-fri, mon,wed,fri, *) and return it normalised for APScheduler."""
    text = value.replace(" ", "").lower()
    for token in text.split(","):
        parts = token.split("-")
        if token == "*" or (len(parts) in (1, 2) and all(p in DAY_NAMES for p in parts)):
            continue
        raise ScheduleConfigError(
            f"SCHEDULE_DAYS: {token!r} is not a day name or range; use {', '.join(DAY_NAMES)}, "
            f"ranges such as mon-fri, or lists such as mon,wed,fri"
        )
    return text


def _check_cron(expression: str) -> None:
    fields = expression.split()
    if len(fields) != 5:
        raise ScheduleConfigError(
            f"SCHEDULE_CRON needs 5 fields (minute hour day-of-month month day-of-week), got {expression!r}"
        )
    if re.search(r"\d", fields[4]):
        raise ScheduleConfigError(
            f"SCHEDULE_CRON: write the day of week by name (mon-fri, sun), not by number: APScheduler 3 counts "
            f"0 as Monday, standard cron counts 0 as Sunday. Got {fields[4]!r}"
        )
    from apscheduler.triggers.cron import CronTrigger

    try:
        CronTrigger.from_crontab(expression)
    except ValueError as exc:
        raise ScheduleConfigError(f"SCHEDULE_CRON {expression!r}: {exc}") from None
