"""
Shared fixtures. Every test starts without settings: environment variables that configure the modules
are removed, and the modules read a .env that does not exist, so the developer's .env never leaks in.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

import db._env
import db.engine
import db.settings
import pipeline._env
import pipeline.settings
import scheduler._env

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_CSV = PROJECT_ROOT / "data" / "sample" / "boiler_report_inputs.csv"

SETTING_PREFIXES = (
    "DB_", "SSH_", "USE_SSH_TUNNEL", "USE_SCHEDULER", "SCHEDULE_", "DRY_RUN", "DATALAB_WRITE",
    "DATA_FILENAME_CSV", "OUTPUT_FILENAME_CSV", "DATA_DIR", "LOG_",
)


def _reset() -> None:
    db.engine.close_all()
    db.settings.reset()
    pipeline.settings.reset()
    scheduler._env.clear_cache()


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch, tmp_path):
    for key in list(os.environ):
        if key.startswith(SETTING_PREFIXES):
            monkeypatch.delenv(key)
    for module in (db._env, pipeline._env, scheduler._env):
        monkeypatch.setattr(module, "ENV_FILE", tmp_path / "no.env")
    _reset()
    yield
    _reset()


@pytest.fixture
def env(monkeypatch):
    """Set settings for one test: env(DB_HOST_PROMINENCE="h", DRY_RUN=True)."""

    def set_env(**values) -> None:
        for key, value in values.items():
            monkeypatch.setenv(key, str(value))
        _reset()

    return set_env


@pytest.fixture
def cert_bundle(tmp_path) -> Path:
    """A stand-in certificate bundle file (its content is never read in unit tests)."""
    path = tmp_path / "bundle.pem"
    path.write_text("-----BEGIN CERTIFICATE-----\n-----END CERTIFICATE-----\n")
    return path


@pytest.fixture
def prominence_env(env, cert_bundle):
    """A complete password-login configuration for 'prominence'."""
    env(
        DB_HOST_PROMINENCE="prominence.example.com",
        DB_NAME_PROMINENCE="core_prominence",
        DB_USER_PROMINENCE="company_prominence",
        DB_PASS_PROMINENCE="p@ss:w/rd%#1",
        DB_SSLROOTCERT_PROMINENCE=cert_bundle,
    )


@pytest.fixture
def datalab_env(env, cert_bundle):
    """A complete IAM-login configuration for 'datalab'."""
    env(
        DB_HOST_DATALAB="datalab.example.com",
        DB_NAME_DATALAB="datalab",
        DB_USER_DATALAB="datalab_user",
        DB_AUTH_DATALAB="iam",
        DB_REGION_DATALAB="eu-west-1",
        DB_SCHEMA_DATALAB="analytics",
        DB_SSLROOTCERT_DATALAB=cert_bundle,
    )


@pytest.fixture
def data_dir(env, tmp_path) -> Path:
    """DATA_DIR in a temporary folder, with the sample CSV copied to sample/."""
    folder = tmp_path / "data"
    (folder / "sample").mkdir(parents=True)
    (folder / "sample" / SAMPLE_CSV.name).write_bytes(SAMPLE_CSV.read_bytes())
    env(DATA_DIR=folder)
    return folder
