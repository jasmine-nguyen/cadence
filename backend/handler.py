"""Lambda entry points: the only file that knows about Lambda.

`handler` runs the nightly check. `api_handler` serves the app's server addresses
(`backend/app_api.py`) behind API Gateway's login check.
"""

import base64
import json
import sqlite3
import sys

from backend import app_api, db, secrets
from backend.db import TursoError
from backend.secrets import SecretsError


def handler(event, context):
    """One invocation is one nightly run. The event is read for one flag only, never logged.

    A manual `{"practice_run": true}` runs a practice night; the schedule's event (`source: schedule`) never does.
    """
    from backend import nightly  # here, so the API's cold start skips COROS and Claude

    practice = isinstance(event, dict) and event.get("practice_run") is True and event.get("source") != "schedule"
    label = "nightly practice run" if practice else "nightly run"
    secrets.clear_cache()  # a warm Lambda keeps memory: re-read the secret every night
    try:
        result = nightly.main(["--practice"] if practice else [])  # explicit argv: never Lambda's sys.argv
    except SystemExit as exit_:
        if exit_.code not in (None, 0):
            # fail() already printed the fixed reason to stderr (CloudWatch); mark the run failed.
            print(f"{label}: failed", file=sys.stderr)
            raise RuntimeError("nightly run failed") from None
        print(f"{label}: ok")
    else:
        print(f"{label}: ok · {result.summary()}")
    return {"status": "ok"}


def _response(status: int, body) -> dict:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}


def api_handler(event, context):
    """One API Gateway HTTP API (payload 2.0) request. The event holds the token: never log it."""
    context_ = event.get("requestContext") or {}
    claims = ((context_.get("authorizer") or {}).get("jwt") or {}).get("claims")
    if not claims:
        return _response(401, {"error": "not logged in"})

    raw_body = event.get("body")
    body = None
    if raw_body:
        try:
            if event.get("isBase64Encoded"):
                raw_body = base64.b64decode(raw_body)
            body = json.loads(raw_body)
        except ValueError:  # bad base64 or JSON; the text is the app's, not echoed back
            return _response(400, {"error": "bad request body"})

    try:
        secrets_ = secrets.get_secrets()
        response = app_api.handle_request(
            db.connect(secrets_),
            (context_.get("http") or {}).get("method", ""),
            event.get("rawPath", ""),
            claims,
            body,
            allowed_email=secrets_.get("CADENCE_API_ALLOWED_EMAIL", ""),
        )
    except (TursoError, SecretsError, sqlite3.Error):
        return _response(503, {"error": "server unavailable"})
    return _response(response.status, response.body)
