import pytest
from sqlalchemy import create_engine as real_create_engine

from db import engine as db_engine
from db import settings


@pytest.fixture
def captured(monkeypatch):
    """Record the arguments of create_engine (the engine is still built, but never connects)."""
    calls = []

    def fake_create_engine(url, **kwargs):
        calls.append((url, kwargs))
        return real_create_engine(url, **kwargs)

    monkeypatch.setattr(db_engine, "create_engine", fake_create_engine)
    return calls


def test_direct_connection_url_and_arguments(prominence_env, captured, cert_bundle):
    engine = db_engine.get_engine("prominence")
    url, kwargs = captured[-1]
    assert (url.host, url.port, url.database, url.username) == (
        "prominence.example.com", 5432, "core_prominence", "company_prominence")
    assert url.password == "p@ss:w/rd%#1"                  # special characters kept intact
    assert "p@ss" not in str(engine.url)                    # and hidden when printed
    args = kwargs["connect_args"]
    assert (args["sslmode"], args["sslrootcert"], args["connect_timeout"]) == ("verify-full", str(cert_bundle), 10)
    assert "hostaddr" not in args
    assert kwargs["pool_pre_ping"] is True


def test_session_options(prominence_env, datalab_env, env):
    env(DB_STATEMENT_TIMEOUT_PROMINENCE="300")
    core = db_engine.session_options(settings.load("prominence"))
    assert core == "-c TimeZone=UTC -c statement_timeout=300000 -c default_transaction_read_only=on"
    datalab = db_engine.session_options(settings.load("datalab"))
    assert datalab == "-c TimeZone=UTC -c search_path=analytics"


def test_tunnel_connects_locally_but_keeps_the_host_name(prominence_env, captured):
    s = settings.load("prominence")
    db_engine.build_engine(s, local_port=40123)
    url, kwargs = captured[-1]
    assert (url.host, url.port) == ("prominence.example.com", 40123)
    assert kwargs["connect_args"]["hostaddr"] == "127.0.0.1"


class FakeTunnel:
    instances = []

    def __init__(self, name, settings_, remote_host, remote_port, connect_timeout):
        self.remote = (remote_host, remote_port)
        self.running = False
        self.port = 40000
        self.stopped = False
        FakeTunnel.instances.append(self)

    def ensure_running(self):
        if self.running:
            return False
        self.running = True
        self.port += 1
        return True

    @property
    def local_port(self):
        return self.port

    def stop(self):
        self.stopped = True


def test_engine_is_cached_and_rebuilt_when_the_tunnel_restarts(prominence_env, env, captured, monkeypatch):
    env(USE_SSH_TUNNEL="True", SSH_HOST="h", SSH_USER="u", SSH_KEY_PATH="/k")
    FakeTunnel.instances.clear()
    monkeypatch.setattr(db_engine, "Tunnel", FakeTunnel)

    first = db_engine.get_engine("prominence")
    assert db_engine.get_engine("prominence") is first and len(captured) == 1
    tunnel = FakeTunnel.instances[0]
    assert tunnel.remote == ("prominence.example.com", 5432)

    tunnel.running = False                                   # the tunnel drops
    second = db_engine.get_engine("prominence")
    assert second is not first and second.url.port == 40002

    db_engine.close_all()
    assert tunnel.stopped and db_engine._engines == {}


def test_iam_token_is_added_to_each_new_connection(datalab_env, monkeypatch):
    requests = []

    class FakeClient:
        def generate_db_auth_token(self, **kwargs):
            requests.append(kwargs)
            return f"token-{len(requests)}"

    class FakeSession:
        def __init__(self, profile_name=None, region_name=None):
            self.profile_name, self.region_name = profile_name, region_name

        def client(self, service):
            assert service == "rds"
            return FakeClient()

    import boto3
    monkeypatch.setattr(boto3, "Session", FakeSession)
    engine = db_engine.get_engine("datalab")
    assert engine.url.password is None
    for _ in range(2):
        params = {}
        for listener in engine.dialect.dispatch.do_connect:
            listener(engine.dialect, None, [], params)
        assert params["password"] == f"token-{len(requests)}"
    assert requests[0] == {"DBHostname": "datalab.example.com", "Port": 5432, "DBUsername": "datalab_user",
                           "Region": "eu-west-1"}
