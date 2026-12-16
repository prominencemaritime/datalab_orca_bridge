"""
SSH tunnel to a database (Mac: USE_SSH_TUNNEL=True). Opened on first use, restarted if it has dropped.

The tunnel listens on 127.0.0.1 at a free port and forwards to the database host through the SSH host.
db/engine.py then connects to 127.0.0.1 but keeps the database host name for the TLS certificate check.
"""
from __future__ import annotations

import logging
import socket
import warnings

with warnings.catch_warnings():
    # sshtunnel 0.5.1 triggers a SyntaxWarning on Python 3.14 when it is compiled; it is harmless.
    warnings.simplefilter("ignore", SyntaxWarning)
    import sshtunnel

from .errors import DatabaseConfigError, TunnelError
from .settings import TunnelSettings

log = logging.getLogger(__name__)


class Tunnel:
    def __init__(self, name: str, settings: TunnelSettings, remote_host: str, remote_port: int,
                 connect_timeout: int) -> None:
        self.name = name
        self.settings = settings
        self.remote_host = remote_host
        self.remote_port = remote_port
        self.connect_timeout = connect_timeout
        self._forwarder: sshtunnel.SSHTunnelForwarder | None = None

    @property
    def is_active(self) -> bool:
        return self._forwarder is not None and self._forwarder.is_active

    @property
    def local_port(self) -> int:
        if self._forwarder is None:
            raise TunnelError(f"SSH tunnel for '{self.name}' is not running")
        return self._forwarder.local_bind_port

    def ensure_running(self) -> bool:
        """Start the tunnel if it is not running. Returns True if it was started or restarted."""
        if self.is_active:
            return False
        if self._forwarder is not None:
            log.warning("SSH tunnel for '%s' has dropped; restarting it", self.name)
            self.stop()
        self._start()
        return True

    def stop(self) -> None:
        if self._forwarder is None:
            return
        try:
            self._forwarder.stop()
        except Exception:  # noqa: BLE001 - closing a broken tunnel must not hide the original error
            log.debug("Error while stopping the SSH tunnel for '%s'", self.name, exc_info=True)
        self._forwarder = None

    def _start(self) -> None:
        s = self.settings
        if s.key_path.is_dir():
            raise DatabaseConfigError(
                f"SSH key path is a directory, not a file: {s.key_path}. In Docker this happens when the "
                f"mounted host file does not exist: Docker creates a directory in its place."
            )
        if not s.key_path.is_file():
            raise DatabaseConfigError(f"SSH key not found: {s.key_path} (SSH_KEY_PATH)")

        # paramiko has no connect timeout of its own: probe the SSH port first, so an unreachable host
        # fails within connect_timeout seconds instead of the operating system's TCP timeout.
        try:
            socket.create_connection((s.host, s.port), timeout=self.connect_timeout).close()
        except OSError as exc:
            raise TunnelError(
                f"Cannot reach SSH host {s.host}:{s.port} within {self.connect_timeout} s "
                f"(tunnel for '{self.name}'): {exc}"
            ) from exc

        forwarder = sshtunnel.SSHTunnelForwarder(
            (s.host, s.port),
            ssh_username=s.user,
            ssh_pkey=str(s.key_path),
            remote_bind_address=(self.remote_host, self.remote_port),
            local_bind_address=("127.0.0.1", 0),
            allow_agent=False,
            ssh_config_file=None,
            set_keepalive=30.0,
        )
        # Daemon threads: a tunnel that was not stopped cannot keep the process alive at exit.
        forwarder.daemon_forward_servers = True
        forwarder.daemon_transport = True
        try:
            forwarder.start()
        except sshtunnel.BaseSSHTunnelForwarderError as exc:
            raise TunnelError(
                f"SSH tunnel for '{self.name}' via {s.user}@{s.host}:{s.port} failed: {exc}"
            ) from exc
        self._forwarder = forwarder
        log.info(
            "SSH tunnel for '%s': 127.0.0.1:%d -> %s@%s -> %s:%d",
            self.name, forwarder.local_bind_port, s.user, s.host, self.remote_host, self.remote_port,
        )
