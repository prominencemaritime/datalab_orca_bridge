from datetime import datetime, timezone

import pytest

from pipeline import settings
from pipeline.errors import ConfigError


def test_defaults():
    s = settings.load()
    assert (s.dry_run, s.datalab_write, s.data_files, s.output_file) == (False, False, (), None)
    assert s.data_dir == settings.PROJECT_ROOT / "data"
    assert s.log_file is None                      # console only unless LOG_FILE is set
    assert s.log_level == "INFO"


def test_csv_files_are_taken_from_the_data_folder(env, tmp_path):
    env(DATA_FILENAME_CSV="a.csv, sub/b.csv,", DATA_DIR=tmp_path, LOG_FILE="main.log")
    s = settings.load()
    assert s.data_files == (tmp_path / "a.csv", tmp_path / "sub" / "b.csv")
    assert s.log_file == settings.LOGS_DIR / "main.log"


def test_output_path_placeholders(env, tmp_path):
    env(DATA_DIR=tmp_path)
    now = datetime(2026, 11, 30, 7, 5, 9, tzinfo=timezone.utc)
    assert settings.output_path("out/r_{date}.csv", now) == tmp_path / "out" / "r_2026-11-30.csv"
    assert settings.output_path("r_{datetime}.csv", now) == tmp_path / "r_20261130_070509.csv"
    assert settings.output_path("/abs/r.csv", now).as_posix() == "/abs/r.csv"


@pytest.mark.parametrize("values, message", [
    ({"DRY_RUN": "maybe"}, "DRY_RUN must be True or False"),
    ({"LOG_LEVEL": "LOUD"}, "LOG_LEVEL must be"),
])
def test_invalid_values(env, values, message):
    env(**values)
    with pytest.raises(ConfigError, match=message):
        settings.load()
