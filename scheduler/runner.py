# scheduler/runner.py
"""
start(job): run a function once, or on the schedule set in .env (USE_SCHEDULER, SCHEDULE_*).

The job is any function without arguments. In scheduled mode:
- one run at a time: a run due while the previous one is still running is skipped (and logged)
- a run may start up to SCHEDULE_MISFIRE_GRACE_MINUTES late; several missed runs become one
- an exception in a run is logged, and the next run still happens
- SIGTERM (docker stop) or Ctrl+C stops the schedule and waits for a running job to finish
- a status file (heartbeat every 60 s, last run) feeds the Docker health check: python -m scheduler health
"""
from __future__ import annotations

import json
import logging
import os
import signal
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.base import BaseTrigger
from apscheduler.triggers.combining import OrTrigger
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from . import settings as schedule_settings
from .settings import ScheduleConfigError, ScheduleSettings

log = logging.getLogger("scheduler")

HEARTBEAT_SECONDS = 60
HEALTHY_WITHIN_SECONDS = 180


def start(job: Callable[[], object], *, name: str | None = None) -> int:
    """
    Run `job` once (USE_SCHEDULER=False) or on the schedule (USE_SCHEDULER=True).
    Returns the exit code for sys.exit(): 0 success, 1 failed run, 2 setup problem.

    main.py:
        if __name__ == "__main__":
            setup_logging()
            sys.exit(start(run))
    """
    name = name or getattr(job, "__name__", "job")
    try:
        s = schedule_settings.load()
    except ScheduleConfigError as exc:
        log.error("%s", exc)
        return exc.exit_code
    if not s.enabled:
        # A single run keeps Python's default SIGTERM handling: the process ends at once (exit code 143),
        # and the database rolls back an open transaction when the connection drops.
        try:
            return run_once(job, name)
        except KeyboardInterrupt:
            log.warning("%s: interrupted (Ctrl+C)", name)
            return 130
    return _run_scheduled(job, name, s)


def run_once(job: Callable[[], object], name: str, status: StatusFile | None = None) -> int:
    """Run `job`, log how it went, and return an exit code. Exceptions are logged, not raised."""
    log.info("%s: run started", name)
    started_at = datetime.now(timezone.utc)
    started = time.monotonic()
    try:
        job()
        code = 0
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        if code:
            log.error("%s: exited with code %d", name, code)
    except Exception as exc:  # noqa: BLE001 - a failed run must not stop the scheduler
        code = getattr(exc, "exit_code", 1)
        if code == 2:
            log.error("%s: %s", name, exc)  # setup problem: the message says what to fix
        else:
            log.exception("%s: run failed", name)
    seconds = time.monotonic() - started
    if code == 0:
        log.info("%s: run finished in %.1f s", name, seconds)
    else:
        log.error("%s: run failed after %.1f s (exit code %d)", name, seconds, code)
    if status is not None:
        status.record_run(started_at, seconds, code)
    return code


def build_trigger(s: ScheduleSettings) -> BaseTrigger:
    """The APScheduler trigger for the schedule in `s`."""
    if s.frequency_hours:
        start_date = None
        if s.start_at:
            # An anchor in the past: the first run is the next time on the grid anchor + k * interval.
            yesterday = datetime.now(s.timezone).date() - timedelta(days=1)
            start_date = datetime.combine(yesterday, s.start_at, tzinfo=s.timezone)
        return IntervalTrigger(hours=s.frequency_hours, start_date=start_date, timezone=s.timezone)
    if s.times:
        triggers = [
            CronTrigger(day_of_week=s.days or "*", hour=t.hour, minute=t.minute, timezone=s.timezone)
            for t in s.times
        ]
        return triggers[0] if len(triggers) == 1 else OrTrigger(triggers)
    return CronTrigger.from_crontab(s.cron, timezone=s.timezone)


def next_run_times(trigger: BaseTrigger, tz, count: int = 5, now: datetime | None = None) -> list[datetime]:
    """The next `count` times `trigger` fires after `now`."""
    current = now or datetime.now(tz)
    times: list[datetime] = []
    previous = None
    for _ in range(count):
        fire = trigger.get_next_fire_time(previous, current)
        if fire is None:
            break
        times.append(fire)
        previous = fire
        current = fire + timedelta(microseconds=1)
    return times


def health(max_age_seconds: int = HEALTHY_WITHIN_SECONDS) -> int:
    """Exit code for the Docker health check: 0 if the heartbeat is recent, or the scheduler is off."""
    try:
        s = schedule_settings.load()
    except ScheduleConfigError as exc:
        print(f"unhealthy: {exc}")
        return 1
    if not s.enabled:
        print("ok: USE_SCHEDULER=False (single run)")
        return 0
    try:
        data = json.loads(s.status_file.read_text(encoding="utf-8"))
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(data["heartbeat"])).total_seconds()
    except (OSError, ValueError, KeyError) as exc:
        print(f"unhealthy: no readable heartbeat in {s.status_file}: {exc}")
        return 1
    if age > max_age_seconds:
        print(f"unhealthy: last heartbeat {age:.0f} s ago")
        return 1
    print(f"ok: heartbeat {age:.0f} s ago")
    return 0


class StatusFile:
    """JSON file with the scheduler's heartbeat, next run and last run. Written atomically."""

    def __init__(self, path: Path, job_name: str) -> None:
        self.path = path
        self.data: dict = {"job": job_name, "pid": os.getpid()}
        self._lock = threading.Lock()

    def heartbeat(self, next_run: datetime | None = None) -> None:
        with self._lock:
            self.data["heartbeat"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self.data["next_run"] = next_run.isoformat(timespec="seconds") if next_run else None
            self._write()

    def record_run(self, started_at: datetime, seconds: float, exit_code: int) -> None:
        with self._lock:
            self.data["last_run"] = {
                "started": started_at.isoformat(timespec="seconds"),
                "seconds": round(seconds, 1),
                "exit_code": exit_code,
            }
            self._write()

    def _write(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(self.path.suffix + ".tmp")
            temporary.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
            temporary.replace(self.path)
        except OSError:
            log.warning("Cannot write the scheduler status file %s", self.path, exc_info=True)


def _run_scheduled(job: Callable[[], object], name: str, s: ScheduleSettings) -> int:
    logging.getLogger("apscheduler").setLevel(logging.WARNING)  # our own lines cover start and end
    trigger = build_trigger(s)
    status = StatusFile(s.status_file, name)
    scheduler = BackgroundScheduler(
        timezone=s.timezone,
        executors={"default": ThreadPoolExecutor(max_workers=2)},  # the job and the heartbeat
        job_defaults={
            "coalesce": True,
            "max_instances": 1,
            "misfire_grace_time": max(1, int(s.misfire_grace_minutes * 60)),
        },
    )
    extra = {"next_run_time": datetime.now(s.timezone)} if s.run_at_start else {}
    scheduler.add_job(run_once, trigger, args=[job, name, status], id=name, name=name, **extra)

    def beat() -> None:
        # Next run from the trigger itself: scheduler methods such as get_job() wait for a lock that
        # shutdown() holds while it waits for running jobs, so calling them here could deadlock.
        upcoming = next_run_times(trigger, s.timezone, 1)
        status.heartbeat(upcoming[0] if upcoming else None)

    scheduler.add_job(beat, IntervalTrigger(seconds=HEARTBEAT_SECONDS, timezone=s.timezone), id="_heartbeat",
                      name="heartbeat", next_run_time=datetime.now(s.timezone))

    upcoming = next_run_times(trigger, s.timezone, 5)
    log.info("Scheduler started: %s runs %s", name, s.describe())
    for warning in schedule_settings.dst_conflicts(s):
        log.warning("Schedule: %s", warning)
    log.info("Next runs: %s%s", ", ".join(f"{t:%a %Y-%m-%d %H:%M %Z}" for t in upcoming),
             " (plus one now: SCHEDULE_RUN_AT_START=True)" if s.run_at_start else "")
    # The scheduler runs in its own thread; this thread only waits. The SIGTERM handler sets a flag and
    # nothing else, because raising an exception from a signal handler can interrupt the scheduler in
    # the middle of an operation and leave it unable to shut down.
    stop = _StopFlag()
    scheduler.start()
    try:
        while not stop.requested:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    log.info("Scheduler stopping: waiting for a running job to finish")
    scheduler.shutdown(wait=True)
    log.info("Scheduler stopped")
    return 0


class _StopFlag:
    """Set by SIGTERM (docker stop). Only the main thread can install signal handlers."""

    def __init__(self) -> None:
        self.requested = False
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, self._handler)

    def _handler(self, signum, frame) -> None:  # noqa: ARG002 - signature fixed by the signal module
        self.requested = True
