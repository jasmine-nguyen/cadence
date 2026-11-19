"""The fixed-message error exit shared by Cadence's command-line tools."""

import sys
from typing import NoReturn


def fail(message: str) -> NoReturn:
    """Print `error: <message>` to stderr and exit 1. Never pass exception text: it may hold credentials."""
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)
