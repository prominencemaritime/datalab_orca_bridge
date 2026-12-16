from pathlib import Path

import pytest

from db import settings
from db.errors import DatabaseConfigError, SettingError


def test_unconfigured_database_names_the_missing_setting():
    assert not settings.is_configured("triton")
    with pytest.raises(DatabaseConfigError, match="set DB_HOST_TRITON"):
        settings.load("triton")


def test_password_database_defaults(prominence_env, cert_bundle):
    s = settings.load("Prominence")
    assert (s.name, s.host, s.port, s.dbname, s.user) == (
        "prominence", "prominence.example.com", 5432, "core_prominence", "company_prominence")
    assert s.password == "p@ss:w/rd%#1"
    assert (s.auth, s.sslmode, s.sslrootcert) == ("password", "verify-full", cert_bundle)
    assert (s.connect_timeout, s.statement_timeout, s.timezone, s.schema) == (10, None, "UTC", None)
    assert s.tunnel is None
    assert not s.writable
    assert "p@ss" not in repr(s)


def test_missing_settings_are_listed_together(env):
    env(DB_HOST_TRITON="t.example.com", DB_SSLMODE_TRITON="require")
    with pytest.raises(DatabaseConfigError) as info:
        settings.load("triton")
    assert all(k in str(info.value) for k in ("DB_NAME_TRITON", "DB_USER_TRITON", "DB_PASS_TRITON"))


def test_iam_login_needs_region_not_password(datalab_env, env):
    s = settings.load("datalab")
    assert (s.auth, s.region, s.password, s.schema) == ("iam", "eu-west-1", None, "analytics")
    assert s.writable
    env(DB_REGION_DATALAB="")
    with pytest.raises(DatabaseConfigError, match="DB_REGION_DATALAB"):
        settings.load("datalab")


@pytest.mark.parametrize("key, value, message", [
    ("DB_SSLMODE_PROMINENCE", "strict", "DB_SSLMODE_PROMINENCE must be one of"),
    ("DB_AUTH_PROMINENCE", "kerberos", "DB_AUTH_PROMINENCE must be one of"),
    ("DB_SCHEMA_PROMINENCE", "a b", "must not contain spaces"),
])
def test_invalid_values(prominence_env, env, key, value, message):
    env(**{key: value})
    with pytest.raises(DatabaseConfigError, match=message):
        settings.load("prominence")


def test_invalid_number(prominence_env, env):
    env(DB_PORT_PROMINENCE="54x")
    with pytest.raises(SettingError, match="DB_PORT_PROMINENCE must be a whole number"):
        settings.load("prominence")


def test_missing_certificate_bundle_says_what_to_do(prominence_env, env, tmp_path):
    env(DB_SSLROOTCERT_PROMINENCE=tmp_path / "missing.pem")
    with pytest.raises(DatabaseConfigError, match="Copy AWS's global-bundle.pem into certs/"):
        settings.load("prominence")


def test_require_mode_needs_no_bundle(prominence_env, env, tmp_path):
    env(DB_SSLMODE_PROMINENCE="require", DB_SSLROOTCERT_PROMINENCE=tmp_path / "missing.pem")
    assert settings.load("prominence").sslrootcert is None


def test_shared_tunnel_settings_with_per_database_override(prominence_env, datalab_env, env):
    env(USE_SSH_TUNNEL="True", SSH_HOST="t3a.example.com", SSH_USER="ubuntu", SSH_KEY_PATH="~/.ssh/key.pem",
        USE_SSH_TUNNEL_DATALAB="False", SSH_HOST_PROMINENCE="jump.example.com")
    tunnel = settings.load("prominence").tunnel
    assert (tunnel.host, tunnel.port, tunnel.user) == ("jump.example.com", 22, "ubuntu")
    assert tunnel.key_path == Path("~/.ssh/key.pem").expanduser()
    assert settings.load("datalab").tunnel is None


def test_tunnel_missing_settings(prominence_env, env):
    env(USE_SSH_TUNNEL="True", SSH_HOST="t3a.example.com")
    with pytest.raises(DatabaseConfigError) as info:
        settings.load("prominence")
    assert "SSH_USER" in str(info.value) and "SSH_KEY_PATH" in str(info.value)


def test_relative_key_path_is_taken_from_project_root(prominence_env, env):
    env(USE_SSH_TUNNEL="yes", SSH_HOST="h", SSH_USER="u", SSH_KEY_PATH="secrets/key.pem")
    assert settings.load("prominence").tunnel.key_path == settings.PROJECT_ROOT / "secrets" / "key.pem"


def test_configured_databases_known_names_first(env):
    env(DB_HOST_ZETA="z", DB_HOST_DATALAB="d", DB_HOST_PROMINENCE="p", DB_HOST_TRITON="")
    assert settings.configured_databases() == ["prominence", "datalab", "zeta"]


def test_env_file_is_read_and_environment_wins(monkeypatch, tmp_path, env):
    env_file = tmp_path / ".env"
    env_file.write_text("DB_HOST_X=from-file\nDB_PORT_X='6543'\nDB_NAME_X=n\nDB_USER_X=u\n"
                        "DB_PASS_X='p@ss$w#rd'\nDB_SSLMODE_X=require\n")
    monkeypatch.setattr(settings._env, "ENV_FILE", env_file)
    settings.reset()
    s = settings.load("x")
    assert (s.host, s.port, s.password) == ("from-file", 6543, "p@ss$w#rd")
    env(DB_HOST_X="from-environment")
    assert settings.load("x").host == "from-environment"


def test_only_datalab_is_writable():
    assert settings.WRITABLE_DATABASES == {"datalab"}


@pytest.mark.parametrize("name", ["1db", "my-db", "", "a b"])
def test_invalid_database_name(name):
    with pytest.raises(DatabaseConfigError, match="Invalid database name"):
        settings.normalise_name(name)
