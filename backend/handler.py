"""Lambda entry point: the only file that knows about Lambda. Runs the nightly check."""

import sys

from backend import nightly, secrets


def handler(event, context):
    """One invocation is one nightly run. The event is ignored and never logged."""
    secrets.clear_cache()  # a warm Lambda keeps memory: re-read the secret every night
    try:
        result = nightly.main()
    except SystemExit as exit_:
        if exit_.code not in (None, 0):
            # fail() already printed the fixed reason to stderr (CloudWatch); mark the run failed.
            print("nightly run: failed", file=sys.stderr)
            raise RuntimeError("nightly run failed") from None
        print("nightly run: ok")
    else:
        print(f"nightly run: ok · {result.summary()}")
    return {"status": "ok"}
