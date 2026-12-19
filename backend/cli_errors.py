"""The fixed-message error exits shared by Cadence's command-line tools."""

import sqlite3
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import NoReturn

from backend.account_logins import AccountLoginsError, user_credentials
from backend.coros_client import CorosWriteError
from backend.db import Database, TursoError, only_user_id
from backend.secrets import SecretsError


def fail(message: str) -> NoReturn:
    """Print `error: <message>` to stderr and exit 1. Never pass exception text: it may hold credentials."""
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


class CliError(Exception):
    """A fixed message that holds no secrets; cli_failures shows it."""


def resolve_user_id(database: Database, user_id_arg: str | None, *, hint: str | None = "pass --user-id") -> str:
    """`--user-id` if given, else the only user. Call inside `cli_failures`: it raises CliError otherwise."""
    user_id = user_id_arg or only_user_id(database)
    if user_id is None:
        raise CliError("expected exactly one user" + (f"; {hint}" if hint else ""))
    return user_id


def stored_coros_credentials(database: Database, secrets: dict, user_id: str) -> dict:
    """`user_id`'s stored logins (`user_credentials`); CliError before any COROS sign-in when COROS isn't connected."""
    creds = user_credentials(database, secrets, user_id)
    if not (creds.get("COROS_EMAIL") and creds.get("COROS_PASSWORD")):
        raise CliError("COROS credentials missing")
    return creds


@dataclass
class CliStage:
    name: str = "database"  # named in the message for an unexpected error


@contextmanager
def cli_failures(safe_errors: tuple[type[Exception], ...] = (), prefix: str = "",
                 on_error: Callable[[Exception, str], None] | None = None) -> Iterator[CliStage]:
    """Turn errors into fixed `error: …` exits. Set the yielded stage's `name` as the tool moves on.

    `safe_errors` are the tool's own errors whose text holds no secrets: their message is shown.
    `prefix` starts every message, e.g. `run_nightly: `.
    Read the secret inside the block: any SecretsError shows `could not read secret`.
    `on_error` is called with the error and the stage's name before the exit.
    """
    stage = CliStage()
    try:
        try:
            yield stage
        except Exception as error:
            if on_error is not None:
                on_error(error, stage.name)
            raise
    except (TursoError, sqlite3.Error):
        fail(f"{prefix}database request failed")
    except CorosWriteError:
        fail(f"{prefix}COROS write failed")
    except SecretsError:  # its text varies and may quote the secret
        fail(f"{prefix}could not read secret")
    except (CliError, AccountLoginsError, *safe_errors) as error:
        fail(f"{prefix}{error}")
    except Exception as error:  # coros-mcp and network errors: their text may hold credentials
        fail(f"{prefix}{stage.name} failed ({type(error).__name__})")
