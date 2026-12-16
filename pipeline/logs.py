"""Logging to the console and to a rotating file under logs/ (LOG_LEVEL, LOG_FILE in .env)."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from . import settings as run_settings

FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"

# Libraries that log too much at INFO.
QUIET_LOGGERS = ("sshtunnel", "paramiko", "botocore", "boto3", "urllib3", "apscheduler")


def setup_logging() -> logging.Logger:
    """Configure the root logger once: console (stdout) and LOG_FILE. Returns the root logger."""
    root = logging.getLogger()
    if getattr(root, "_template_configured", False):
        return root
    s = run_settings.load()
    root.setLevel(s.log_level)
    formatter = logging.Formatter(FORMAT)

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    root.addHandler(console)

    if s.log_file is not None:
        s.log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(s.log_file, maxBytes=s.log_max_bytes, backupCount=s.log_backup_count,
                                           encoding="utf-8")
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)

    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(max(logging.WARNING, root.level))
    root._template_configured = True
    return root
