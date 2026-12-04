"""Runs `speediance-cli`, the Speediance tool (Go) that talks to Jas's Gym Monster 2.

On Lambda the tool ships at `bin/speediance-cli` in the zip (`backend/lambda_package.py`); on the
Mac it's the one on PATH. Locally the tool reads `.env` from the working directory; here it gets
its settings as env vars instead, built from the secret: only the Speediance keys, the token cache
and basic paths, so AWS keys and the other services' secrets never reach a third-party tool.

Never log the credentials or the tool's output (it holds her user id).
"""

import os
import shutil
import subprocess
from pathlib import Path

SPEEDIANCE_CLI_PATH = Path(__file__).resolve().parent.parent / "bin" / "speediance-cli"
DEFAULT_REGION = "Global"
DEFAULT_DEVICE_TYPE = "1"  # the GM2's catalogue; 2 is a different, smaller one
_PASSED_FROM_ENV = ("PATH", "HOME", "TMPDIR", "SPEEDIANCE_TOKEN_CACHE")


class SpeedianceCliError(Exception):
    """The tool couldn't be run. The message is fixed text: never the tool's output."""


def cli_path() -> Path:
    """The bundled tool when it's there (Lambda), else the one on PATH (Mac)."""
    if SPEEDIANCE_CLI_PATH.exists():
        return SPEEDIANCE_CLI_PATH
    found = shutil.which("speediance-cli")
    if not found:
        raise SpeedianceCliError("speediance-cli not found")
    return Path(found)


def cli_environment(creds: dict[str, str], base_env=os.environ) -> dict[str, str]:
    """The tool's whole environment: basic paths and the token cache, plus the secret's Speediance keys."""
    env = {key: base_env[key] for key in _PASSED_FROM_ENV if key in base_env}
    env["SPEEDIANCE_EMAIL"] = creds.get("SPEEDIANCE_EMAIL", "")
    env["SPEEDIANCE_PASSWORD"] = creds.get("SPEEDIANCE_PASSWORD", "")
    env["SPEEDIANCE_REGION"] = creds.get("SPEEDIANCE_REGION") or DEFAULT_REGION
    env["SPEEDIANCE_DEVICE_TYPE"] = creds.get("SPEEDIANCE_DEVICE_TYPE") or DEFAULT_DEVICE_TYPE
    return env


def check_login(creds: dict[str, str], run=subprocess.run, timeout: int = 60) -> int:
    """Run `speediance-cli login` and return its exit code only; its output is dropped.

    Exit codes: 0 ok, 1 failure, 2 auth, 64 usage, 65 unknown exercise id or bad plan, 78 config.
    """
    try:
        result = run(
            [cli_path(), "login"], env=cli_environment(creds),
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise SpeedianceCliError("speediance-cli login timed out") from None  # it carries the output
    return result.returncode
