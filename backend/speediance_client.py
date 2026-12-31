"""Runs `speediance-cli`, the Speediance tool (Go) that talks to her Gym Monster 2.

On Lambda the tool ships at `bin/speediance-cli` in the zip (`backend/lambda_package.py`); on the
Mac it's the one on PATH. Locally the tool reads `.env` from the working directory; here it gets
its settings as env vars instead, built from her stored login: only the Speediance keys, the token cache
and basic paths, so AWS keys and the other services' secrets never reach a third-party tool.

Every command but login runs with `--json` in a fresh temp folder (`/tmp` on Lambda), removed
afterwards: `library` always writes its catalogue file and `push` reads a plan file, and neither may
land in the repo or the read-only package folder. Only stdout is parsed; stderr is never read.

Never log the credentials or the tool's output (it holds her user id). Errors carry fixed text and
the exit code only, never the output.
"""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, TypedDict

SPEEDIANCE_CLI_PATH = Path(__file__).resolve().parent.parent / "bin" / "speediance-cli"
DEFAULT_REGION = "Global"
DEFAULT_DEVICE_TYPE = "1"  # the GM2's catalogue; 2 is a different, smaller one
MACHINE_READ_TIMEOUT_S = 45  # a nightly read of her GM2 sessions, part of the night's 900 s (`backend/coach_calls.py`)
_PASSED_FROM_ENV = ("PATH", "HOME", "TMPDIR", "SPEEDIANCE_TOKEN_CACHE")
Runner = Callable[..., subprocess.CompletedProcess]  # subprocess.run, or a test stand-in


class SpeedianceCliError(Exception):
    """The tool couldn't be run or failed. The message is fixed text: never the tool's output."""

    def __init__(self, message: str, exit_code: int | None = None):
        super().__init__(message)
        self.exit_code = exit_code


class SpeedianceAuthError(SpeedianceCliError):
    """The tool exited 2: Speediance refused the login.

    Only seen once the cached token in `SPEEDIANCE_TOKEN_CACHE` has expired or is missing: while it's
    valid the tool skips the login, so a wrong stored password doesn't fail.
    """


class SpeedianceTimeoutError(SpeedianceCliError):
    """The tool didn't finish in time."""


class LibraryExercise(TypedDict):
    id: int
    name: str
    muscle: str
    tab: str


def cli_path() -> Path:
    """The bundled tool when it's there (Lambda), else the one on PATH (Mac)."""
    if SPEEDIANCE_CLI_PATH.exists():
        return SPEEDIANCE_CLI_PATH
    found = shutil.which("speediance-cli")
    if not found:
        raise SpeedianceCliError("speediance-cli not found", exit_code=127)  # the shell's "not found"
    return Path(found)


def cli_environment(creds: dict[str, str], base_env=os.environ) -> dict[str, str]:
    """The tool's whole environment: basic paths and the token cache, plus her stored Speediance login.

    The token cache (`SPEEDIANCE_TOKEN_CACHE`, else `cadence-speediance/token.json` in the temp folder) moves into a
    folder named from a hash of the email, so each Speediance account (two people sharing one GM2) signs in with its
    own cached token and never another's, on the Mac too.
    """
    env = {key: base_env[key] for key in _PASSED_FROM_ENV if key in base_env}
    cache = Path(env.get("SPEEDIANCE_TOKEN_CACHE") or Path(tempfile.gettempdir()) / "cadence-speediance" / "token.json")
    account = hashlib.sha256(creds.get("SPEEDIANCE_EMAIL", "").strip().lower().encode()).hexdigest()[:16]
    env["SPEEDIANCE_TOKEN_CACHE"] = str(cache.parent / account / cache.name)
    env["SPEEDIANCE_EMAIL"] = creds.get("SPEEDIANCE_EMAIL", "")
    env["SPEEDIANCE_PASSWORD"] = creds.get("SPEEDIANCE_PASSWORD", "")
    env["SPEEDIANCE_REGION"] = creds.get("SPEEDIANCE_REGION") or DEFAULT_REGION
    env["SPEEDIANCE_DEVICE_TYPE"] = creds.get("SPEEDIANCE_DEVICE_TYPE") or DEFAULT_DEVICE_TYPE
    return env


def check_login(
    creds: dict[str, str], run: Runner = subprocess.run, timeout: int = 60, fresh_token_cache: bool = False
) -> int:
    """Run `speediance-cli login` and return its exit code only; its output is dropped.

    With `fresh_token_cache` the tool gets an empty token cache in a temp folder, removed afterwards, so a cached
    token can't hide a wrong password and nothing is kept (checking a login before it's saved).
    Exit codes: 0 ok, 1 failure, 2 auth, 64 usage, 65 unknown exercise id or bad plan, 78 config.
    """
    if not fresh_token_cache:
        return _run(creds, ["login"], run, timeout).returncode
    with tempfile.TemporaryDirectory(prefix="speediance-login-") as tmp:
        base_env = {**os.environ, "SPEEDIANCE_TOKEN_CACHE": str(Path(tmp) / "token.json")}
        return _run(creds, ["login"], run, timeout, base_env=base_env).returncode


def get_library(creds: dict[str, str], run: Runner = subprocess.run, timeout: int = 120) -> list[LibraryExercise]:
    """The exercise catalogue: `[{id, name, muscle, tab}]`."""
    return _run_json(creds, lambda tmp: ["library", "--json", "--out", str(tmp / "library.json")], run, timeout)


def push_plan(
    creds: dict[str, str], plan: dict, dry_run: bool = False, run: Runner = subprocess.run, timeout: int = 120
) -> Any:
    """Send a workout to the Gym Monster 2; with `dry_run`, only build it and return the payload.

    Plan: `{"name", "exercises": [{"id", "title", "sets": [{"reps", "weight", "mode", "rest"}]}]}`.
    Weights are in kg (Speediance stores lb; the tool converts). Returns the parsed reply, which may
    be None. Never retried: a repeated push creates a second workout. A timeout or non-zero exit after
    the tool started may still have created the workout. Check the Speediance app before pushing again.
    """
    def args(tmp: Path) -> list[str]:
        return ["push", str(tmp / "plan.json"), "--json", *(["--dry-run"] if dry_run else [])]

    return _run_json(creds, args, run, timeout, files={"plan.json": json.dumps(plan)})


def get_workouts(creds: dict[str, str], days: int, run: Runner = subprocess.run, timeout: int = 120) -> list[dict]:
    """Strength sessions from the last `days` days. Rows may hold workout titles: never log them."""
    if days < 1:
        raise ValueError("days must be at least 1")
    return _run_json(creds, lambda tmp: ["workouts", "--days", str(days), "--json"], run, timeout)


def _run(
    creds: dict[str, str], args: list[str], run: Runner, timeout: int, cwd: str | None = None, base_env=os.environ
) -> subprocess.CompletedProcess:
    try:
        return run(
            [cli_path(), *args], env=cli_environment(creds, base_env),
            capture_output=True, text=True, timeout=timeout, cwd=cwd,
        )
    except subprocess.TimeoutExpired:
        raise SpeedianceTimeoutError(f"speediance-cli {args[0]} timed out") from None  # it carries the output
    except OSError:  # e.g. the bundled file isn't executable: like not found, it never ran
        raise SpeedianceCliError(f"speediance-cli {args[0]} could not start", exit_code=127) from None


def _run_json(
    creds: dict[str, str],
    build_args: Callable[[Path], list[str]],
    run: Runner,
    timeout: int,
    files: dict[str, str] | None = None,
) -> Any:
    """Run in a fresh temp folder (`files` written there first); return stdout parsed as JSON."""
    try:
        temp_folder = tempfile.TemporaryDirectory(prefix="speediance-")
        for name, text in (files or {}).items():
            (Path(temp_folder.name) / name).write_text(text)
    except OSError:  # no temp folder or file (e.g. /tmp full): like not found, the tool never ran
        raise SpeedianceCliError("speediance-cli could not start (temp folder)", exit_code=127) from None
    with temp_folder as tmp:
        folder = Path(tmp)
        args = build_args(folder)
        result = _run(creds, args, run, timeout, cwd=tmp)
    command = args[0]  # only the subcommand reaches errors: the other args hold the temp path
    if result.returncode == 2:
        raise SpeedianceAuthError(
            f"speediance-cli {command}: Speediance refused the login (exit 2); "
            "check the Speediance login",
            exit_code=2,
        )
    if result.returncode != 0:
        raise SpeedianceCliError(
            f"speediance-cli {command} failed (exit {result.returncode})", exit_code=result.returncode
        )
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        raise SpeedianceCliError(f"speediance-cli {command} gave unreadable output") from None
