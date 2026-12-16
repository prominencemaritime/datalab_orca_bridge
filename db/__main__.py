# db/__main__.py
"""
python -m db                     Check every database configured in .env: host, route (direct or
                                 tunnel), login, TLS, read-only, and whether a connection works.
python -m db apply FILE.sql ...  Run DDL files, each on the database named by its folder:
                                 sql/ddl/datalab/example_boiler_monthly.sql runs on datalab.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from . import settings as db_settings
from .errors import DatabaseError
from .io import check_connection, execute_script


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    if not argv:
        return check_all()
    if argv[0] == "apply" and len(argv) > 1:
        return apply(argv[1:])
    print(__doc__)
    return 2


def check_all() -> int:
    try:
        configured = db_settings.configured_databases()
    except DatabaseError as exc:
        print(f"Error: {exc}")
        return exc.exit_code
    names = list(db_settings.KNOWN_DATABASES) + [n for n in configured if n not in db_settings.KNOWN_DATABASES]
    header = ("database", "route", "login", "tls", "read-only", "result")
    rows = []
    failed = False
    for name in names:
        status = check_connection(name)
        if not status.configured:
            rows.append((name, "-", "-", "-", "-", f"not configured (DB_HOST_{name.upper()} empty)"))
            continue
        if status.ok:
            result = f"OK  {status.user}@{status.host}  PostgreSQL {status.server_version}  {status.seconds:.1f} s"
            tls = f"{status.tls} ({status.sslmode})"
            read_only = "yes" if status.read_only else "no"
        else:
            failed = True
            result = f"FAILED  {status.error}"
            tls = f"({status.sslmode})" if status.sslmode else "-"
            read_only = "-"
        rows.append((name, status.via or "-", status.auth or "-", tls, read_only, result))
    widths = [max(len(str(r[i])) for r in [header, *rows]) for i in range(len(header) - 1)]
    for row in [header, *rows]:
        print("  ".join(str(v).ljust(w) for v, w in zip(row, widths, strict=False)) + "  " + str(row[-1]))
    return 1 if failed else 0


def apply(files: list[str]) -> int:
    for file in files:
        path = Path(file)
        name = path.parent.name
        try:
            execute_script(name, path)
        except (DatabaseError, OSError, ValueError) as exc:
            print(f"Error applying {path} on {name}: {exc}")
            return getattr(exc, "exit_code", 1)
        except Exception as exc:  # noqa: BLE001 - database errors: show the message, not a traceback
            message = str(getattr(exc, "orig", None) or exc).strip()
            print(f"Error applying {path} on {name}: {message}")
            return 1
        print(f"Applied {path} on {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
