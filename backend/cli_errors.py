"""The fixed-message error exits shared by Cadence's command-line tools."""

import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import NoReturn

from backend.coros_client import CorosWriteError
from backend.db import Database, TursoError, only_user_id


def fail(message: str) -> NoReturn:
    """Print `error: <message>` to stderr and exit 1. Never pass exception text: it may hold credentials."""
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def resolve_user_id(database: Database, user_id_arg: str | None) -> str:
    """`--user-id` if given, else the only user; exits 1 when there isn't exactly one."""
    user_id = user_id_arg or only_user_id(database)
    if user_id is None:
        fail("expected exactly one user; pass --user-id")
    return user_id


@dataclass
class CliStage:
    name: str = "database"  # named in the message for an unexpected error


@contextmanager
def cli_failures(safe_errors: tuple[type[Exception], ...] = ()) -> Iterator[CliStage]:
    """Turn errors into fixed `error: …` exits. Set the yielded stage's `name` as the tool moves on.

    `safe_errors` are the tool's own errors whose text holds no secrets: their message is shown.
    """
    stage = CliStage()
    try:
        yield stage
    except (TursoError, sqlite3.Error):
        fail("database request failed")
    except CorosWriteError:
        fail("COROS write failed")
    except safe_errors as error:
        fail(str(error))
    except Exception as error:  # coros-mcp and network errors: their text may hold credentials
        fail(f"{stage.name} failed ({type(error).__name__})")
