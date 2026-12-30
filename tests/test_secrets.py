"""One way to get credentials (`backend/secrets.py`): Parameter Store (one SecureString per key) in Lambda, `.env` on the Mac.
Errors and tracebacks never show a secret value."""

import os
import sys
import traceback

import pytest

from backend import secrets
from tests.support import fake_parameter_store

CREDS = {
    "COROS_EMAIL": "jas@example.com",
    "COROS_PASSWORD": "hunter2-coros",
    "COROS_REGION": "us",
    "CLAUDE_API_KEY": "sk-ant-test-key",
    "TURSO_DATABASE_URL": "libsql://cadence-test.turso.io",
    "TURSO_AUTH_TOKEN": "turso-token-xyz",
}
PASSWORD = "hunter2-coros-qa"
API_KEY = "sk-ant-qa-key"


class _NoBoto3:
    def __getattr__(self, name):
        raise AssertionError("boto3 must not be used in local mode")


def _formatted(err: BaseException) -> str:
    return "".join(traceback.format_exception(type(err), err, err.__traceback__))


def test_local_mode_returns_env_file_credentials_without_aws(tmp_path, monkeypatch, capsys):
    env = tmp_path / ".env"
    env.write_text("".join(f"{k}={v}\n" for k, v in CREDS.items()), encoding="utf-8")
    os.chmod(env, 0o600)
    monkeypatch.setitem(sys.modules, "boto3", _NoBoto3())

    assert secrets.get_secrets(env) == CREDS

    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


PARAMETER_KEYS = ["TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "CLAUDE_API_KEY"]


def test_lambda_mode_reads_its_listed_keys_in_one_get_parameters_call(monkeypatch, capsys):
    values = {key: CREDS[key] for key in PARAMETER_KEYS}
    calls = fake_parameter_store.install_parameters(monkeypatch, values, keys=PARAMETER_KEYS)

    # One call naming every listed parameter, decrypted, mapped back to bare key names.
    assert secrets.get_secrets() == values
    assert calls == [(
        ("/cadence/prod/TURSO_DATABASE_URL", "/cadence/prod/TURSO_AUTH_TOKEN", "/cadence/prod/CLAUDE_API_KEY"),
        True,
    )]

    # Read once per run; clear_cache starts a new run.
    assert secrets.get_secrets() == values
    assert len(calls) == 1
    secrets.clear_cache()
    assert secrets.get_secrets() == values
    assert len(calls) == 2

    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


def test_missing_parameter_key_stops_with_its_name_and_no_values(monkeypatch):
    present = {"TURSO_DATABASE_URL": CREDS["TURSO_DATABASE_URL"], "TURSO_AUTH_TOKEN": CREDS["TURSO_AUTH_TOKEN"]}
    fake_parameter_store.install_parameters(monkeypatch, present, keys=PARAMETER_KEYS)

    with pytest.raises(secrets.SecretsError) as err:
        secrets.get_secrets()
    assert str(err.value) == "secret key missing: CLAUDE_API_KEY"
    text = _formatted(err.value)
    for value in present.values():
        assert value not in text


# Local mode with no .env file gives {} and never touches boto3.
def test_local_mode_missing_env_file_gives_empty_dict(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "boto3", _NoBoto3())
    assert secrets.get_secrets(tmp_path / "nope.env") == {}


# An empty key list counts as unset: local mode, no AWS call.
def test_empty_key_list_falls_back_to_local(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("COROS_EMAIL=local@example.com\n", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "boto3", _NoBoto3())
    monkeypatch.setenv("CADENCE_AWS_PARAMETER_PREFIX", "/cadence/prod/")
    monkeypatch.setenv("CADENCE_AWS_PARAMETER_KEYS", "")
    assert secrets.get_secrets(env) == {"COROS_EMAIL": "local@example.com"}


# AWS mode wins over a .env file sitting next to it.
def test_aws_mode_ignores_local_env_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("COROS_EMAIL=local@example.com\n", encoding="utf-8")
    fake_parameter_store.install_parameters(monkeypatch, {"COROS_EMAIL": "aws@example.com"})
    assert secrets.get_secrets(env) == {"COROS_EMAIL": "aws@example.com"}


# A failed read isn't cached: the next call (same run) tries again and succeeds.
def test_failed_read_is_not_cached(monkeypatch):
    calls = fake_parameter_store.install_parameters(
        monkeypatch, [{}, {"COROS_EMAIL": "a@b.c"}], keys=["COROS_EMAIL"]
    )
    with pytest.raises(secrets.SecretsError):
        secrets.get_secrets()
    assert secrets.get_secrets() == {"COROS_EMAIL": "a@b.c"}
    assert len(calls) == 2


# More names than one GetParameters call takes stops before any AWS call.
def test_more_than_ten_keys_stops_before_reading(monkeypatch):
    calls = fake_parameter_store.install_parameters(monkeypatch, {}, keys=[f"KEY_{n}" for n in range(11)])
    with pytest.raises(secrets.SecretsError, match="^too many secret keys$"):
        secrets.get_secrets()
    assert calls == []


# [A1] Exactly 10 keys (the most one GetParameters call takes) still reads, in that one call.
def test_ten_keys_are_read_in_one_call(monkeypatch):
    values = {f"KEY_{n}": f"value-{n}" for n in range(10)}
    calls = fake_parameter_store.install_parameters(monkeypatch, values)
    assert secrets.get_secrets() == values
    assert len(calls) == 1 and len(calls[0][0]) == 10


# [A2] A hand-edited list with spaces and a trailing comma reads the same names, and every missing key is named.
def test_key_list_is_trimmed_and_every_missing_key_is_named(monkeypatch):
    fake_parameter_store.install_parameters(monkeypatch, {"TURSO_AUTH_TOKEN": "turso-token-xyz"})
    monkeypatch.setenv("CADENCE_AWS_PARAMETER_KEYS", " TURSO_DATABASE_URL , TURSO_AUTH_TOKEN, CLAUDE_API_KEY ,")
    with pytest.raises(secrets.SecretsError) as err:
        secrets.get_secrets()
    assert str(err.value) == "secret key missing: TURSO_DATABASE_URL, CLAUDE_API_KEY"
    assert "turso-token-xyz" not in _formatted(err.value)


# The client error is chained (keeps the AWS error code for debugging), and its text never shows.
def test_client_error_keeps_cause(monkeypatch):
    boom = RuntimeError("ResourceNotFoundException")
    fake_parameter_store.install_parameters(monkeypatch, error=boom)
    with pytest.raises(secrets.SecretsError) as err:
        secrets.get_secrets()
    assert err.value.__cause__ is boom
    assert str(err.value) == "could not read secret"


# Local mode doesn't serve a cached AWS secret once the key list is gone.
def test_local_mode_does_not_return_aws_cache(tmp_path, monkeypatch):
    fake_parameter_store.install_parameters(monkeypatch, {"COROS_EMAIL": "aws@example.com"})
    assert secrets.get_secrets() == {"COROS_EMAIL": "aws@example.com"}
    monkeypatch.delenv("CADENCE_AWS_PARAMETER_KEYS")
    env = tmp_path / ".env"
    env.write_text("COROS_EMAIL=local@example.com\n", encoding="utf-8")
    assert secrets.get_secrets(env) == {"COROS_EMAIL": "local@example.com"}


# get_secrets never writes to os.environ in either mode.
def test_os_environ_untouched(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(f"QA_ONLY_KEY_LOCAL={PASSWORD}\n", encoding="utf-8")
    fake_parameter_store.install_parameters(monkeypatch, {"QA_ONLY_KEY_AWS": API_KEY})
    before = dict(os.environ)
    secrets.get_secrets()
    monkeypatch.delenv("CADENCE_AWS_PARAMETER_KEYS")
    secrets.get_secrets(env)
    monkeypatch.setenv("CADENCE_AWS_PARAMETER_KEYS", "QA_ONLY_KEY_AWS")
    assert dict(os.environ) == before


def test_load_local_env_parses_keys_comments_and_quotes(tmp_path, monkeypatch):
    monkeypatch.delenv("COROS_EMAIL", raising=False)
    env = tmp_path / ".env"
    env.write_text('# comment\n\nCOROS_EMAIL="jas@example.com"\nCOROS_REGION=us\nCLAUDE_API_KEY=\'sk-x=y\'\n')

    assert secrets.load_local_env(env) == {"COROS_EMAIL": "jas@example.com", "COROS_REGION": "us", "CLAUDE_API_KEY": "sk-x=y"}
    assert "COROS_EMAIL" not in os.environ
    assert secrets.load_local_env(tmp_path / "missing") == {}


def test_load_local_env_edges(tmp_path):
    # export prefix, mismatched quotes kept, no '=' skipped, spaces trimmed, '=' in values
    env = tmp_path / ".env"
    env.write_text(
        "export COROS_EMAIL=jas@example.com\n"
        "COROS_PASSWORD=\"pa=ss\n"
        "JUST_A_WORD\n"
        "  COROS_REGION = us  \n"
        "CLAUDE_API_KEY=\n"
        "=orphan\n"
    )
    before = dict(os.environ)
    assert secrets.load_local_env(env) == {
        "COROS_EMAIL": "jas@example.com",
        "COROS_PASSWORD": "\"pa=ss",
        "COROS_REGION": "us",
        "CLAUDE_API_KEY": "",
    }
    assert dict(os.environ) == before


# .env.example lists every key named in the plan's secret shape.
def test_env_example_lists_all_keys():
    text = open(".env.example", encoding="utf-8").read()
    for key in (
        "COROS_EMAIL", "COROS_PASSWORD", "COROS_REGION", "CLAUDE_API_KEY",
        "TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN",
        "SPEEDIANCE_EMAIL", "SPEEDIANCE_PASSWORD", "SPEEDIANCE_REGION", "SPEEDIANCE_DEVICE_TYPE",
    ):
        assert f"{key}=" in text
    assert "chmod 600 .env" in text


def test_fill_from_env_fills_only_empty_keys_that_the_environment_sets(monkeypatch):
    monkeypatch.setenv("CLAUDE_API_KEY", "sk-from-env")
    monkeypatch.setenv("COROS_EMAIL", "env@example.com")
    monkeypatch.delenv("COROS_REGION", raising=False)
    creds = {"CLAUDE_API_KEY": "", "COROS_EMAIL": "file@example.com"}

    assert secrets.fill_from_env(creds, ("CLAUDE_API_KEY", "COROS_EMAIL", "COROS_REGION")) == {
        "CLAUDE_API_KEY": "sk-from-env",  # empty in creds, set in the environment
        "COROS_EMAIL": "file@example.com",  # already set: kept
    }  # COROS_REGION is in neither: left out
