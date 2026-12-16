import json
import logging
import os
import signal
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from scheduler import runner, settings

ATHENS = ZoneInfo("Europe/Athens")


def schedule(env, **values):
    env(USE_SCHEDULER="True", **values)
    s = settings.load()
    return s, runner.build_trigger(s)


def test_times_on_weekdays_skip_the_weekend(env):
    s, trigger = schedule(env, SCHEDULE_TIMES="06:30,18:30", SCHEDULE_DAYS="mon-fri")
    friday_noon = datetime(2026, 12, 4, 12, 0, tzinfo=ATHENS)
    times = runner.next_run_times(trigger, s.timezone, 3, now=friday_noon)
    assert [f"{t:%a %H:%M}" for t in times] == ["Fri 18:30", "Mon 06:30", "Mon 18:30"]


def test_frequency_with_start_at_follows_the_grid(env):
    s, trigger = schedule(env, SCHEDULE_FREQUENCY_HOURS="6", SCHEDULE_START_AT="00:15")
    times = runner.next_run_times(trigger, s.timezone, 4)
    assert all(t.minute == 15 and t.astimezone(ATHENS).hour in (0, 6, 12, 18) for t in times)
    assert all(b - a == timedelta(hours=6) for a, b in zip(times, times[1:], strict=False))
    assert times[0] > datetime.now(ATHENS)


def test_cron_with_day_names(env):
    s, trigger = schedule(env, SCHEDULE_CRON="0 7 * * sun")
    times = runner.next_run_times(trigger, s.timezone, 2, now=datetime(2026, 12, 1, tzinfo=ATHENS))
    assert [f"{t:%a %Y-%m-%d %H:%M}" for t in times] == ["Sun 2026-12-06 07:00", "Sun 2026-12-13 07:00"]


class SetupProblem(Exception):
    exit_code = 2


@pytest.mark.parametrize("job, code", [
    (lambda: None, 0),
    (lambda: 1 / 0, 1),
    (lambda: (_ for _ in ()).throw(SetupProblem("fix .env")), 2),
    (lambda: (_ for _ in ()).throw(SystemExit(3)), 3),
])
def test_run_once_exit_codes(job, code):
    assert runner.run_once(job, "job") == code


def test_setup_problems_are_logged_without_traceback(caplog):
    def job():
        raise SetupProblem("DATALAB_WRITE=True, but table x does not exist")

    with caplog.at_level(logging.ERROR, logger="scheduler"):
        runner.run_once(job, "job")
    record = next(r for r in caplog.records if "does not exist" in r.getMessage())
    assert record.exc_info is None


def test_start_runs_once_without_scheduler():
    calls = []
    assert runner.start(lambda: calls.append(1)) == 0
    assert calls == [1]


def test_start_does_not_run_with_invalid_schedule(env):
    env(USE_SCHEDULER="True")
    assert runner.start(lambda: pytest.fail("must not run")) == 2


@pytest.fixture
def restore_sigterm():
    previous = signal.getsignal(signal.SIGTERM)
    yield
    signal.signal(signal.SIGTERM, previous)


def test_scheduled_mode_runs_and_stops_on_sigterm(env, tmp_path, restore_sigterm):
    status_file = tmp_path / "status.json"
    env(USE_SCHEDULER="True", SCHEDULE_FREQUENCY_HOURS="1", SCHEDULE_RUN_AT_START="True",
        SCHEDULE_STATUS_FILE=status_file)
    calls = []

    def job():
        calls.append(datetime.now(timezone.utc))
        os.kill(os.getpid(), signal.SIGTERM)  # like docker stop, during the run

    assert runner.start(job) == 0
    assert len(calls) == 1
    data = json.loads(status_file.read_text())
    assert data["last_run"]["exit_code"] == 0 and "heartbeat" in data


def test_health(env, tmp_path, capsys):
    status_file = tmp_path / "status.json"
    assert runner.health() == 0                                    # scheduler off: always healthy
    env(USE_SCHEDULER="True", SCHEDULE_FREQUENCY_HOURS="1", SCHEDULE_STATUS_FILE=status_file)
    assert runner.health() == 1                                    # no heartbeat yet
    status = runner.StatusFile(status_file, "job")
    status.heartbeat()
    assert runner.health() == 0
    stale = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    status_file.write_text(json.dumps({"heartbeat": stale}))
    assert runner.health() == 1
    assert "unhealthy" in capsys.readouterr().out
