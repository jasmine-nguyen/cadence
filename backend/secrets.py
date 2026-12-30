"""Secrets: one dict of credentials, from SSM Parameter Store (one SecureString per key) in Lambda or a local `.env`.

`get_secrets()` reads the keys listed in `CADENCE_AWS_PARAMETER_KEYS` (comma-separated), each the
parameter `<CADENCE_AWS_PARAMETER_PREFIX><KEY>`, in one `GetParameters` call when that list is set
(infra/main sets both on each Lambda, from its `parameter_keys` map) and `.env` otherwise. Both give
the same UPPER_SNAKE keys with string values. A listed key missing from AWS stops the read.

Never log or print the returned dict. Error messages carry no secret values.
Nothing here writes to `os.environ`.
"""

import os
from pathlib import Path

PARAMETER_PREFIX_ENV = "CADENCE_AWS_PARAMETER_PREFIX"
PARAMETER_KEYS_ENV = "CADENCE_AWS_PARAMETER_KEYS"
_MAX_KEYS = 10  # GetParameters takes at most 10 names a call

_cache: dict[str, str] | None = None


class SecretsError(Exception):
    """The secret couldn't be read, or a listed key is missing. Messages are fixed and never contain values."""


class MissingSecretKeyError(SecretsError):
    """A listed key isn't in Parameter Store. Its message names the keys only, so logs may show it."""


def load_local_env(path: Path = Path(".env")) -> dict[str, str]:
    """Read `KEY=value` lines from `path`. A missing file gives `{}`.

    Blank lines and `#` comments are skipped; matching surrounding quotes are stripped.
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}

    values = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def _load_from_aws(prefix: str, keys: list[str]) -> dict[str, str]:
    if len(keys) > _MAX_KEYS:
        raise SecretsError("too many secret keys")
    import boto3  # ships with the Lambda runtime; not needed locally

    try:
        response = boto3.client("ssm").get_parameters(Names=[prefix + key for key in keys], WithDecryption=True)
        values = {p["Name"][len(prefix):]: p["Value"] for p in response["Parameters"]}
    except Exception as error:  # the cause carries an error code, never the value
        raise SecretsError("could not read secret") from error
    missing = [key for key in keys if key not in values]  # AWS lists them in InvalidParameters
    if missing:
        raise MissingSecretKeyError(f"secret key missing: {', '.join(missing)}")  # key names only, never values
    return {key: values[key] for key in keys}


def get_secrets(env_path: Path = Path(".env")) -> dict[str, str]:
    """Return the credentials dict (a fresh copy each call).

    In AWS mode the keys are read once and kept in memory for this process; call
    `clear_cache()` at the start of each run (a warm Lambda keeps memory between runs).
    Local mode re-reads `env_path` every call, since that costs nothing.
    """
    global _cache
    keys = [key.strip() for key in os.environ.get(PARAMETER_KEYS_ENV, "").split(",") if key.strip()]
    if not keys:
        return load_local_env(env_path)
    if _cache is None:
        _cache = _load_from_aws(os.environ.get(PARAMETER_PREFIX_ENV, ""), keys)
    return dict(_cache)


def fill_from_env(creds: dict[str, str], keys) -> dict[str, str]:
    """Fill each of `keys` that's empty in `creds` from the environment, when set there. Returns `creds`."""
    for key in keys:
        if not creds.get(key) and os.environ.get(key):
            creds[key] = os.environ[key]
    return creds


def clear_cache() -> None:
    """Forget the saved secret so the next `get_secrets()` reads it again."""
    global _cache
    _cache = None
