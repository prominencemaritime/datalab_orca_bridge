"""Checks on the repository's own files."""
from pathlib import Path

import pytest

import pipeline._env
import pipeline.settings
import scheduler._env
import scheduler.settings

ROOT = Path(__file__).resolve().parent.parent


def test_certificate_bundle_is_present():
    bundle = ROOT / "certs" / "global-bundle.pem"
    assert bundle.is_file(), (
        "certs/global-bundle.pem is missing: copy AWS's RDS certificate bundle there "
        "(the risk engine's secrets/global-bundle.pem); see README section 1"
    )
    assert "BEGIN CERTIFICATE" in bundle.read_text()


def test_env_example_has_no_comments_after_values():
    for number, line in enumerate((ROOT / ".env.example").read_text().splitlines(), 1):
        if line.strip() and not line.lstrip().startswith("#"):
            assert " #" not in line, f".env.example line {number}: comment after a value: {line!r}"


def test_env_example_works_as_env(monkeypatch):
    for module in (pipeline._env, scheduler._env):
        monkeypatch.setattr(module, "ENV_FILE", ROOT / ".env.example")
    pipeline.settings.reset()
    scheduler._env.clear_cache()
    assert pipeline.settings.load().dry_run is False
    assert scheduler.settings.load().enabled is False


@pytest.mark.parametrize("module", ["db", "scheduler", "pipeline"])
def test_modules_have_a_version(module):
    assert "__version__" in (ROOT / module / "__init__.py").read_text()


def test_env_helpers_are_identical_copies():
    copies = {(ROOT / m / "_env.py").read_text() for m in ("db", "scheduler", "pipeline")}
    assert len(copies) == 1, "db/_env.py, scheduler/_env.py and pipeline/_env.py must stay identical"
