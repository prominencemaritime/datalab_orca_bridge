"""Errors of pipeline/. exit_code 2 = setup problem; scheduler.start() logs it without a traceback."""


class ConfigError(Exception):
    """A setting in .env or main.py stops the run; the message says what to fix."""

    exit_code = 2


class NoInputError(ConfigError):
    """Every source was skipped: no database configured and no CSV file given."""
