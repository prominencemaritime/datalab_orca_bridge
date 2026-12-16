"""
Run a function once, or on a schedule set in .env. Independent of db/ and pipeline/.

    from scheduler import start

    def run():
        ...                             # anything: a query, a report, an email

    if __name__ == "__main__":
        sys.exit(start(run))

.env (reference: scheduler/settings.py):
    USE_SCHEDULER=False                 run once and exit
    USE_SCHEDULER=True                  run on the schedule, which is exactly one of:
    SCHEDULE_FREQUENCY_HOURS=6          every 6 hours (optional SCHEDULE_START_AT=00:15)
    SCHEDULE_TIMES=06:30,18:30          at these times (optional SCHEDULE_DAYS=mon-fri)
    SCHEDULE_CRON=0 7 1 * *             cron expression, day of week by name

Command line:
    python -m scheduler                 show the schedule and the next 5 run times
    python -m scheduler health          Docker health check: is the heartbeat recent?

To use it in another project, copy this folder, the SCHEDULE block of .env.example, and the
APScheduler and tzdata lines of requirements.txt.
"""
__version__ = "1.0.0"

from .runner import build_trigger, health, next_run_times, run_once, start
from .settings import ScheduleConfigError, ScheduleSettings, load

__all__ = [
    "__version__",
    "start",
    "run_once",
    "build_trigger",
    "next_run_times",
    "health",
    "load",
    "ScheduleSettings",
    "ScheduleConfigError",
]
