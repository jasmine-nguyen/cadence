"""A stand-in for boto3's SSM (Parameter Store) client, put in `sys.modules` so `backend.secrets` gets it.

Loaded as a pytest plugin (tests/conftest.py): every test starts in local mode with an empty
secrets cache, so a secret read in one test never shows up in another."""

import sys

import pytest

from backend import secrets

PREFIX = "/cadence/prod/"
PARAMETER_ENV = (secrets.PARAMETER_PREFIX_ENV, secrets.PARAMETER_KEYS_ENV)


def install_parameters(monkeypatch, values=None, error=None, keys=None, prefix=PREFIX):
    """One Parameter Store SecureString per key, `<prefix><KEY>`, read with `get_parameters`.

    `values` maps bare key names to values (or is a list of such dicts, one per call). `keys` is the
    Lambda's key list (default: the keys of `values`, or the Turso keys when there are none); a listed
    name with no value comes back in `InvalidParameters`, as AWS does. Parameters come back in reverse order: AWS promises none.
    Returns the `(tuple(Names), WithDecryption)` pairs read, one per call."""
    calls = []
    per_call = values if isinstance(values, list) else None
    if keys is None:
        keys = list((per_call[0] if per_call else values) or {}) or ["TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN"]
    values = {} if values is None else values

    class FakeClient:
        def get_parameters(self, Names, WithDecryption=False):
            calls.append((tuple(Names), WithDecryption))
            if error is not None:
                raise error
            stored = per_call[min(len(calls), len(per_call)) - 1] if per_call is not None else values
            found, missing = [], []
            for name in Names:
                key = name[len(prefix):] if name.startswith(prefix) else None
                if key is not None and key in stored:
                    found.append({"Name": name, "Type": "SecureString", "Value": stored[key], "Version": 1})
                else:
                    missing.append(name)
            return {"Parameters": list(reversed(found)), "InvalidParameters": missing}

    def client(service, *args, **kwargs):
        assert service == "ssm"
        return FakeClient()

    fake_boto3 = type(sys)("boto3")
    fake_boto3.client = client
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)
    monkeypatch.setenv(secrets.PARAMETER_PREFIX_ENV, prefix)
    monkeypatch.setenv(secrets.PARAMETER_KEYS_ENV, ",".join(keys))
    return calls


@pytest.fixture(autouse=True)
def fresh_secrets_cache(monkeypatch):
    for name in PARAMETER_ENV:
        monkeypatch.delenv(name, raising=False)
    secrets.clear_cache()
    yield
    secrets.clear_cache()
