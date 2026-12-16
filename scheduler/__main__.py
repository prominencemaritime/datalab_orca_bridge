"""
python -m scheduler          Show the schedule from .env and the next 5 run times, without running anything.
python -m scheduler health   Docker health check: exit 0 if the heartbeat is recent (or USE_SCHEDULER=False).
"""
from __future__ import annotations

import sys

from . import _env
from .runner import build_trigger, health, next_run_times
from .settings import ScheduleConfigError, dst_conflicts, load


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["health"]:
        return health()
    if argv:
        print(__doc__)
        return 2
    try:
        current = load()
        if not current.enabled and not (current.frequency_hours or current.cron or _env.get("SCHEDULE_TIMES")):
            print("USE_SCHEDULER=False and no schedule set: python -m main runs once and exits.")
            return 0
        s = load(require_schedule=True)
    except ScheduleConfigError as exc:
        print(f"Error: {exc}")
        return exc.exit_code
    print(f"USE_SCHEDULER={s.enabled}: python -m main "
          + ("runs on this schedule:" if s.enabled else "runs once and exits. When switched on, the schedule is:"))
    print(f"  {s.describe()}")
    if s.run_at_start:
        print("  plus one run right after starting (SCHEDULE_RUN_AT_START=True)")
    print(f"  late runs start up to {s.misfire_grace_minutes:g} min late, otherwise they are skipped")
    for warning in dst_conflicts(s):
        print(f"  Warning: {warning}")
    print("Next runs:")
    for fire in next_run_times(build_trigger(s), s.timezone, 5):
        print(f"  {fire:%a %Y-%m-%d %H:%M %Z}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
