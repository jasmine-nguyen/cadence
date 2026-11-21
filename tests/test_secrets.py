"""One way to get credentials (`backend/secrets.py`): Secrets Manager in Lambda, `.env` on the Mac.
Errors and tracebacks never show a secret value."""

import json
import os
import sys
import traceback

import pytest

from backend import secrets
from tests.support import fake_secrets_manager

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


def test_lambda_mode_reads_secret_once_per_run_with_same_shape_and_clean_errors(monkeypatch, capsys):
    payload = {"SecretString": json.dumps(CREDS)}
    calls = fake_secrets_manager.install(monkeypatch, payload)

    # Same dict shape as local mode, from the named secret.
    first = secrets.get_secrets()
    assert first == CREDS
    assert calls == [fake_secrets_manager.ARN]

    # Read once per run: a second call doesn't hit Secrets Manager, and caller edits don't leak back.
    first["COROS_PASSWORD"] = "tampered"
    assert secrets.get_secrets() == CREDS
    assert len(calls) == 1

    # A new run (clear_cache) reads again.
    secrets.clear_cache()
    assert secrets.get_secrets() == CREDS
    assert len(calls) == 2

    # A malformed secret raises SecretsError whose message carries none of the values.
    secrets.clear_cache()
    payload["SecretString"] = '{"COROS_PASSWORD": "hunter2-coros", "CLAUDE_API_KEY": "sk-ant-test-key"'
    with pytest.raises(secrets.SecretsError) as err:
        secrets.get_secrets()
    for value in ("hunter2-coros", "sk-ant-test-key"):
        assert value not in str(err.value)
        assert value not in repr(err.value)

    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


# Local mode with no .env file gives {} and never touches boto3.
def test_local_mode_missing_env_file_gives_empty_dict(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "boto3", _NoBoto3())
    assert secrets.get_secrets(tmp_path / "nope.env") == {}


# An empty CADENCE_AWS_SECRET_ID counts as unset: local mode, no AWS call.
def test_empty_secret_id_falls_back_to_local(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("COROS_EMAIL=local@example.com\n", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "boto3", _NoBoto3())
    monkeypatch.setenv("CADENCE_AWS_SECRET_ID", "")
    assert secrets.get_secrets(env) == {"COROS_EMAIL": "local@example.com"}


# AWS mode wins over a .env file sitting next to it.
def test_aws_mode_ignores_local_env_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("COROS_EMAIL=local@example.com\n", encoding="utf-8")
    fake_secrets_manager.install(monkeypatch, {"SecretString": json.dumps({"COROS_EMAIL": "aws@example.com"})})
    assert secrets.get_secrets(env) == {"COROS_EMAIL": "aws@example.com"}


# A failed read isn't cached: the next call (same run) tries again and succeeds.
def test_failed_read_is_not_cached(monkeypatch):
    calls = fake_secrets_manager.install(
        monkeypatch,
        [{"SecretString": "not json"}, {"SecretString": json.dumps({"COROS_EMAIL": "a@b.c"})}],
    )
    with pytest.raises(secrets.SecretsError):
        secrets.get_secrets()
    assert secrets.get_secrets() == {"COROS_EMAIL": "a@b.c"}
    assert len(calls) == 2


# A response with no SecretString (e.g. a binary secret) raises SecretsError.
def test_missing_secret_string_raises_secrets_error(monkeypatch):
    fake_secrets_manager.install(monkeypatch, {"SecretBinary": PASSWORD.encode()})
    with pytest.raises(secrets.SecretsError) as err:
        secrets.get_secrets()
    assert PASSWORD not in _formatted(err.value)


# The full printed traceback of a bad-JSON / non-object secret holds no secret values.
@pytest.mark.parametrize(
    "secret_string",
    [
        '{"COROS_PASSWORD": "%s", "CLAUDE_API_KEY": "%s"' % (PASSWORD, API_KEY),
        json.dumps([PASSWORD, API_KEY]),
        json.dumps(PASSWORD),
    ],
)
def test_error_tracebacks_never_show_values(monkeypatch, secret_string):
    fake_secrets_manager.install(monkeypatch, {"SecretString": secret_string})
    with pytest.raises(secrets.SecretsError) as err:
        secrets.get_secrets()
    text = _formatted(err.value)
    assert PASSWORD not in text and API_KEY not in text


# The client error is chained (keeps the AWS error code for debugging).
def test_client_error_keeps_cause(monkeypatch):
    boom = RuntimeError("ResourceNotFoundException")
    fake_secrets_manager.install(monkeypatch, error=boom)
    with pytest.raises(secrets.SecretsError) as err:
        secrets.get_secrets()
    assert err.value.__cause__ is boom
    assert str(err.value) == "could not read secret"


# Local mode doesn't serve a cached AWS secret once CADENCE_AWS_SECRET_ID is gone.
def test_local_mode_does_not_return_aws_cache(tmp_path, monkeypatch):
    fake_secrets_manager.install(monkeypatch, {"SecretString": json.dumps({"COROS_EMAIL": "aws@example.com"})})
    assert secrets.get_secrets() == {"COROS_EMAIL": "aws@example.com"}
    monkeypatch.delenv("CADENCE_AWS_SECRET_ID")
    env = tmp_path / ".env"
    env.write_text("COROS_EMAIL=local@example.com\n", encoding="utf-8")
    assert secrets.get_secrets(env) == {"COROS_EMAIL": "local@example.com"}


# get_secrets never writes to os.environ in either mode.
def test_os_environ_untouched(tmp_path, monkeypatch):
    before = dict(os.environ)
    env = tmp_path / ".env"
    env.write_text(f"QA_ONLY_KEY_LOCAL={PASSWORD}\n", encoding="utf-8")
    secrets.get_secrets(env)
    fake_secrets_manager.install(monkeypatch, {"SecretString": json.dumps({"QA_ONLY_KEY_AWS": API_KEY})})
    secrets.get_secrets()
    after = dict(os.environ)
    after.pop("CADENCE_AWS_SECRET_ID", None)
    before.pop("CADENCE_AWS_SECRET_ID", None)
    assert after == before


# Every key and value is a str in AWS mode (same shape as .env).
def test_aws_values_are_all_strings(monkeypatch):
    fake_secrets_manager.install(
        monkeypatch,
        {"SecretString": json.dumps({"A": 1, "B": 1.5, "C": None, "D": "x", "E": ""})},
    )
    result = secrets.get_secrets()
    assert result == {"A": "1", "B": "1.5", "C": "", "D": "x", "E": ""}
    assert all(isinstance(k, str) and isinstance(v, str) for k, v in result.items())


# An empty JSON object is a valid (empty) secret, not an error.
def test_empty_json_object_gives_empty_dict(monkeypatch):
    fake_secrets_manager.install(monkeypatch, {"SecretString": "{}"})
    assert secrets.get_secrets() == {}


def test_local_mode_rereads_the_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text("COROS_EMAIL=first@example.com\n", encoding="utf-8")
    assert secrets.get_secrets(env) == {"COROS_EMAIL": "first@example.com"}
    env.write_text("COROS_EMAIL=second@example.com\n", encoding="utf-8")
    assert secrets.get_secrets(env) == {"COROS_EMAIL": "second@example.com"}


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
