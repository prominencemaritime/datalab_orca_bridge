# tests/test_main.py
"""
The sync job (risk_external.sync.run) and the main wiring. No database needed:
the db functions sync.run() uses are stubbed, so these are fast unit tests of the
control flow (pre-flight, DRY_RUN / DATALAB_WRITE guards, the execute_script call,
and close_all in the finally).
"""
import pytest

import db
import main
import risk_external.sync as sync


@pytest.fixture
def stub_db(monkeypatch):
    """
    Replace the db functions sync.run() imports (`from db import check_table,
    close_all, execute_script`), so no real database is touched. `from db import X`
    reads db.X at call time, so patching the attributes on the db package is enough.
    """
    calls = {"check_table": 0, "execute_script": [], "close_all": 0}

    def check_table(name, table, schema=None, *, columns=(), key=None):
        calls["check_table"] += 1
        return []                                  # no problems by default

    def execute_script(name, path):
        calls["execute_script"].append((name, str(path)))

    def close_all():
        calls["close_all"] += 1

    monkeypatch.setattr(db, "check_table", check_table)
    monkeypatch.setattr(db, "execute_script", execute_script)
    monkeypatch.setattr(db, "close_all", close_all)
    return calls


def test_writes_when_enabled(env, stub_db):
    env(DATALAB_WRITE="True")                       # DRY_RUN defaults False
    sync.run()
    assert len(stub_db["execute_script"]) == 1
    name, path = stub_db["execute_script"][0]
    assert name == "datalab" and path.endswith("external_data_sync.sql")
    assert stub_db["check_table"] >= 1              # both tables pre-flighted
    assert stub_db["close_all"] == 1


def test_dry_run_writes_nothing_but_checks(env, stub_db):
    env(DRY_RUN="True", DATALAB_WRITE="True")
    sync.run()
    assert stub_db["execute_script"] == []          # nothing written
    assert stub_db["check_table"] >= 1              # pre-flight still ran under DRY_RUN
    assert stub_db["close_all"] == 1


def test_datalab_write_off_writes_nothing(env, stub_db):
    env(DATALAB_WRITE="False")
    sync.run()
    assert stub_db["execute_script"] == []
    assert stub_db["close_all"] == 1


def test_preflight_failure_raises_and_skips_write(env, monkeypatch, stub_db):
    env(DATALAB_WRITE="True")
    monkeypatch.setattr(
        db, "check_table",
        lambda *a, **k: ["table external_data.fields does not exist in datalab"],
    )
    with pytest.raises(RuntimeError, match="pre-flight failed"):
        sync.run()
    assert stub_db["execute_script"] == []          # failed pre-flight blocks the write
    assert stub_db["close_all"] == 1                # finally still closed connections


def test_main_wires_start_to_sync_run():
    """main.py exposes the sync job as its run(), handed to scheduler.start()."""
    assert main.run is sync.run
