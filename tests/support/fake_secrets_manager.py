"""A stand-in for boto3's Secrets Manager client, put in `sys.modules` so `backend.secrets` gets it.

Loaded as a pytest plugin (tests/conftest.py): every test starts in local mode with an empty
secrets cache, so a secret read in one test never shows up in another."""

import sys

import pytest

from backend import secrets

ARN = "arn:aws:secretsmanager:ap-southeast-2:123456789012:secret:cadence/prod-AbCdEf"


def install(monkeypatch, response=None, error=None, secret_id=ARN):
    """`response` is a dict, or a list of dicts returned one per call. Returns the SecretIds read."""
    calls = []
    responses = response if isinstance(response, list) else None

    class FakeClient:
        def get_secret_value(self, SecretId):
            calls.append(SecretId)
            if error is not None:
                raise error
            if responses is not None:
                return responses[min(len(calls), len(responses)) - 1]
            return response

    def client(service, *args, **kwargs):
        assert service == "secretsmanager"
        return FakeClient()

    fake_boto3 = type(sys)("boto3")
    fake_boto3.client = client
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)
    monkeypatch.setenv("CADENCE_AWS_SECRET_ID", secret_id)
    return calls


@pytest.fixture(autouse=True)
def fresh_secrets_cache(monkeypatch):
    monkeypatch.delenv("CADENCE_AWS_SECRET_ID", raising=False)
    secrets.clear_cache()
    yield
    secrets.clear_cache()
