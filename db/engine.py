"""
One SQLAlchemy engine per database per process, built on first use and reused until close_all().

Every connection gets:
- TLS per DB_SSLMODE_<NAME> (default verify-full against certs/global-bundle.pem)
- a connect timeout (DB_CONNECT_TIMEOUT_<NAME>, default 10 s)
- session settings: TimeZone (default UTC), search_path (DB_SCHEMA_<NAME>), statement_timeout,
  and default_transaction_read_only=on for every database other than datalab
- through an SSH tunnel: hostaddr=127.0.0.1 and the tunnel's port, while the host name stays the
  database's, so verify-full still checks the certificate against the real host name
- with DB_AUTH_<NAME>=iam: a fresh RDS IAM token as password for each new physical connection
"""
from __future__ import annotations

import atexit
import logging
import threading

from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL, Engine

from . import settings as db_settings
from .errors import DatabaseConfigError
from .settings import DatabaseSettings
from .tunnel import Tunnel

log = logging.getLogger(__name__)

_engines: dict[str, Engine] = {}
_tunnels: dict[str, Tunnel] = {}
_lock = threading.RLock()


def get_engine(name: str) -> Engine:
    """The engine of database `name`; opens (or reopens) its SSH tunnel if the settings ask for one."""
    s = db_settings.load(name)
    with _lock:
        local_port = None
        if s.tunnel is not None:
            tunnel = _tunnels.get(s.name)
            if tunnel is None:
                tunnel = _tunnels[s.name] = Tunnel(s.name, s.tunnel, s.host, s.port, s.connect_timeout)
            if tunnel.ensure_running():
                # A new tunnel listens on a new port: connections of the old engine are dead.
                old = _engines.pop(s.name, None)
                if old is not None:
                    old.dispose()
            local_port = tunnel.local_port
        engine = _engines.get(s.name)
        if engine is None:
            engine = _engines[s.name] = build_engine(s, local_port)
        return engine


def close_all() -> None:
    """Close every engine and SSH tunnel. The next get_engine() call opens fresh ones."""
    with _lock:
        for engine in _engines.values():
            engine.dispose()
        _engines.clear()
        for tunnel in _tunnels.values():
            tunnel.stop()
        _tunnels.clear()


atexit.register(close_all)


def build_engine(s: DatabaseSettings, local_port: int | None = None) -> Engine:
    url = URL.create(
        "postgresql+psycopg2",
        username=s.user,
        password=s.password,  # None for IAM: the token is added per connection below
        host=s.host,
        port=local_port or s.port,
        database=s.dbname,
    )
    engine = create_engine(url, connect_args=connect_args(s, local_port), pool_pre_ping=True)
    if s.auth == "iam":
        _add_iam_token(engine, s)
    return engine


def connect_args(s: DatabaseSettings, local_port: int | None = None) -> dict:
    """libpq connection parameters passed to psycopg2."""
    args: dict = {
        "sslmode": s.sslmode,
        "connect_timeout": s.connect_timeout,
        "application_name": s.application_name,
        "keepalives": 1,
        "keepalives_idle": 60,
        "keepalives_interval": 10,
        "keepalives_count": 5,
    }
    if s.sslrootcert is not None:
        args["sslrootcert"] = str(s.sslrootcert)
    if local_port is not None:
        args["hostaddr"] = "127.0.0.1"
    options = session_options(s)
    if options:
        args["options"] = options
    return args


def session_options(s: DatabaseSettings) -> str:
    """The libpq 'options' string: server settings applied to every session."""
    options = []
    if s.timezone:
        options.append(f"-c TimeZone={s.timezone}")
    if s.schema:
        options.append(f"-c search_path={s.schema}")
    if s.statement_timeout:
        options.append(f"-c statement_timeout={s.statement_timeout * 1000}")
    if not s.writable:
        options.append("-c default_transaction_read_only=on")
    return " ".join(options)


def _add_iam_token(engine: Engine, s: DatabaseSettings) -> None:
    try:
        import boto3
        from botocore.exceptions import NoCredentialsError, ProfileNotFound
    except ImportError as exc:
        raise DatabaseConfigError(f"DB_AUTH_{s.name.upper()}=iam needs boto3: pip install boto3") from exc

    try:
        client = boto3.Session(profile_name=s.aws_profile, region_name=s.region).client("rds")
    except ProfileNotFound as exc:
        raise DatabaseConfigError(
            f"AWS profile {s.aws_profile!r} not found (DB_AWS_PROFILE_{s.name.upper()})"
        ) from exc

    @event.listens_for(engine, "do_connect")
    def provide_token(dialect, conn_rec, cargs, cparams):  # noqa: ARG001 - signature fixed by SQLAlchemy
        try:
            cparams["password"] = client.generate_db_auth_token(
                DBHostname=s.host, Port=s.port, DBUsername=s.user, Region=s.region,
            )
        except NoCredentialsError as exc:
            raise DatabaseConfigError(
                f"No AWS credentials for the IAM login to '{s.name}'. Servers: the instance role. "
                f"Mac: ~/.aws/credentials (and DB_AWS_PROFILE_{s.name.upper()} for a named profile)."
            ) from exc
