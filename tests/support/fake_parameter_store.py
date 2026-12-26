"""A stand-in for boto3's SSM (Parameter Store) client, put in `sys.modules` so `backend.secrets` gets it.

Loaded as a pytest plugin (tests/conftest.py): every test starts in local mode with an empty
secrets cache, so a secret read in one test never shows up in another."""

import json
import sys

import pytest

from backend import secrets

NAME = "/cadence/prod"


def reply(value):
    """A `get_parameter` reply holding `value`: a dict is sent as JSON, a str as it is."""
    return {"Parameter": {"Value": json.dumps(value) if isinstance(value, dict) else value}}


def install(monkeypatch, response=None, error=None, name=NAME):
    """`response` is a reply dict, or a list of them returned one per call.

    Returns the `(Name, WithDecryption)` pairs read, one per call."""
    calls = []
    responses = response if isinstance(response, list) else None

    class FakeClient:
        def get_parameter(self, Name, WithDecryption=False):
            calls.append((Name, WithDecryption))
            if error is not None:
                raise error
            if responses is not None:
                return responses[min(len(calls), len(responses)) - 1]
            return response

    def client(service, *args, **kwargs):
        assert service == "ssm"
        return FakeClient()

    fake_boto3 = type(sys)("boto3")
    fake_boto3.client = client
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)
    monkeypatch.setenv("CADENCE_AWS_SECRET_ID", name)
    return calls


@pytest.fixture(autouse=True)
def fresh_secrets_cache(monkeypatch):
    monkeypatch.delenv("CADENCE_AWS_SECRET_ID", raising=False)
    secrets.clear_cache()
    yield
    secrets.clear_cache()
