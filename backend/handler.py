"""Lambda entry points: the only file that knows about Lambda.

`handler` runs the nightly check. `api_handler` serves the app's server addresses
(`backend/app_api.py`) behind API Gateway's login check. `plan_generation_handler` runs a plan
build the app started (`POST /plan/generate`), as its own Lambda from the same zip. `reminder_handler` sends the
daily reminder (`backend/daily_reminder.py`) every 15 minutes, likewise. `pre_sign_up_handler` is the login
service's pre-sign-up trigger: it refuses any email not on the invite list (`CADENCE_INVITED_EMAILS`).
"""

import base64
import json
import os
import sqlite3
import sys
from datetime import datetime

from backend import app_api, db, secrets
from backend.account_logins import AccountLoginsError, user_credentials
from backend.db import TursoError
from backend.secrets import SecretsError


def handler(event, context):
    """One invocation is one nightly run. The event is read for one flag only, never logged.

    A manual `{"practice_run": true}` runs a practice night; a manual `{"speediance_login_check": true}`
    only logs in to Speediance and runs no night. The schedule's event (`source: schedule`) never does either.
    """
    manual = isinstance(event, dict) and event.get("source") != "schedule"
    if manual and event.get("speediance_login_check") is True:
        return _check_speediance_login()

    from backend import nightly  # here, so the API's cold start skips COROS and Claude

    practice = manual and event.get("practice_run") is True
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


def _check_speediance_login() -> dict:
    """Run `speediance-cli login` with the only user's stored login; log only ok or the exit code, never its output."""
    from backend import speediance_client

    secrets.clear_cache()
    try:
        secrets_ = secrets.get_secrets()
        database = db.connect(secrets_)
        user_id = db.only_user_id(database)
        if user_id is None:
            print("speediance login check: failed (expected exactly one user)", file=sys.stderr)
            raise RuntimeError("speediance login check failed")
        code = speediance_client.check_login(user_credentials(database, secrets_, user_id))
    except (SecretsError, AccountLoginsError, speediance_client.SpeedianceCliError) as err:
        print(f"speediance login check: failed ({err})", file=sys.stderr)  # all carry fixed text only
        raise RuntimeError("speediance login check failed") from None
    except (TursoError, sqlite3.Error) as error:  # the type only: the text may hold SQL or response details
        print(f"speediance login check: failed ({type(error).__name__})", file=sys.stderr)
        raise RuntimeError("speediance login check failed") from None
    if code != 0:
        print(f"speediance login check: failed (exit {code})", file=sys.stderr)
        raise RuntimeError("speediance login check failed")
    print("speediance login check: ok")
    return {"status": "ok"}


def _response(status: int, body) -> dict:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}


def _start_worker(payload: dict) -> None:
    """Invoke the plan build Lambda without waiting for it."""
    import boto3  # ships with the Lambda runtime; not needed locally

    boto3.client("lambda").invoke(
        FunctionName=os.environ["CADENCE_PLAN_GENERATION_FUNCTION"],
        InvocationType="Event",
        Payload=json.dumps(payload),
    )


def _start_plan_generation(run_id: str) -> None:
    """Start the plan build Lambda without waiting for it: the payload holds the run id only."""
    _start_worker({"run_id": run_id})


def _start_check_in(check_in_id: str) -> None:
    """Start a check-in re-plan on the plan build Lambda without waiting for it: the payload holds the id only."""
    _start_worker({"check_in_id": check_in_id})


def _invited_emails(email: str) -> frozenset[str]:
    """The secret's invite list. On a miss the saved secret is dropped and read again once, so an email just added
    to the secret gets in on a warm instance."""
    invited = _read_invited_emails()
    if email.lower() in invited:
        return invited
    secrets.clear_cache()
    return _read_invited_emails()


def _read_invited_emails() -> frozenset[str]:
    """The secret's invite list (`CADENCE_INVITED_EMAILS`), parsed."""
    return app_api.parse_invited_emails(secrets.get_secrets().get("CADENCE_INVITED_EMAILS", ""))


class _LoginCheckError(Exception):
    """A live login check failed; `kind` is refused, timeout or unavailable. Fixed text only."""

    def __init__(self, kind: str):
        super().__init__(f"login {kind}")
        self.kind = kind


_LOGIN_CHECK_TIMEOUT_S = 12  # one check must fit in the API Lambda's 29 s


def _check_login(service: str, login: dict) -> None:
    """Sign in to COROS or Speediance once with a login she's saving (Settings or onboarding's Connect your accounts).

    The clients are imported here, so other requests' cold start skips coros-mcp. A failure raises an error with a
    `kind` (refused, timeout or unavailable): `coros_client.CorosLoginError` for COROS, `_LoginCheckError` for
    Speediance. Nothing is kept (Speediance gets an empty token cache)."""
    if service == "coros":
        from backend import coros_client

        # CorosLoginError carries the same `kind`
        coros_client.check_login(login["email"], login["password"], login["region"], timeout_s=_LOGIN_CHECK_TIMEOUT_S)
        return
    from backend import speediance_client

    creds = {"SPEEDIANCE_EMAIL": login["email"], "SPEEDIANCE_PASSWORD": login["password"],
             "SPEEDIANCE_REGION": login["region"]}
    try:
        code = speediance_client.check_login(creds, timeout=_LOGIN_CHECK_TIMEOUT_S, fresh_token_cache=True)
    except speediance_client.SpeedianceTimeoutError:
        raise _LoginCheckError("timeout") from None
    except speediance_client.SpeedianceCliError:
        raise _LoginCheckError("unavailable") from None
    if code == 2:
        raise _LoginCheckError("refused")
    if code != 0:
        raise _LoginCheckError("unavailable")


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
        invited_emails = _invited_emails(str(claims.get("email") or ""))
        secrets_ = secrets.get_secrets()
        response = app_api.handle_request(
            db.connect(secrets_),
            (context_.get("http") or {}).get("method", ""),
            event.get("rawPath", ""),
            claims,
            body,
            invited_emails=invited_emails,
            start_plan_generation=_start_plan_generation,
            start_check_in=_start_check_in,
            check_login=_check_login,
            creds_key=secrets_.get("CADENCE_CREDS_KEY", ""),
        )
    except (TursoError, SecretsError, sqlite3.Error, AccountLoginsError) as error:
        # the type only: the error's text may hold SQL or response details
        print(f"api: server unavailable ({type(error).__name__})", file=sys.stderr)
        secrets.clear_cache()  # the token may have changed: the next request re-reads the secret
        return _response(503, {"error": "server unavailable"})
    return _response(response.status, response.body)


NOT_INVITED_MARKER = "not invited"  # the app looks for this text in Cognito's refusal (src/auth/cognito.ts)


def pre_sign_up_handler(event, context):
    """Cognito's pre-sign-up trigger: refuse an email that isn't on the invite list before a code is sent.
    Logs the outcome only, never the email or the event."""
    secrets.clear_cache()  # a warm Lambda keeps memory: a newly added invite must count right away
    try:
        invited = _read_invited_emails()
    except SecretsError as error:
        print(f"sign-up: unavailable ({type(error).__name__})", file=sys.stderr)
        raise RuntimeError("sign-up unavailable") from None
    email = str(((event.get("request") or {}).get("userAttributes") or {}).get("email") or "")
    if email.lower() not in invited:
        print("sign-up: refused")
        raise Exception(NOT_INVITED_MARKER)
    print("sign-up: allowed")
    return event  # unchanged: no auto-confirm, so Cognito still emails the code


def reminder_handler(event, context):
    """One 15-minute schedule tick: send today's reminder if it's due. Logs fixed lines only, never the message or
    the token; a failure raises a fixed error so the invocation counts as failed."""
    from backend import daily_reminder

    secrets.clear_cache()  # a warm Lambda keeps memory: re-read the secret every run
    try:
        sent = daily_reminder.send_reminder_now(secrets.get_secrets())
    except Exception as error:
        print(f"reminder: failed ({type(error).__name__})", file=sys.stderr)
        raise RuntimeError("reminder failed") from None
    print("reminder: sent" if sent else "reminder: not due")
    return {"status": "sent" if sent else "not due"}


def plan_generation_handler(event, context):
    """One plan build the app started (`{"run_id": ...}`), or one missed-runs check-in re-plan (`{"check_in_id": ...}`).
    Progress and outcome go on the run's or check-in's row; logs are fixed text."""
    from backend import plan_generation  # here, so the API's cold start skips COROS and Claude
    from backend.coros_client import MELBOURNE

    def run_worker(work, id_: str) -> dict:
        secrets.clear_cache()  # a warm Lambda keeps memory: re-read the secret every job
        secrets_ = secrets.get_secrets()
        work(db.connect(secrets_), secrets_, id_, datetime.now(MELBOURNE).date())
        return {"status": "ok"}

    check_in_id = event.get("check_in_id") if isinstance(event, dict) else None
    if isinstance(check_in_id, str) and check_in_id:
        from backend import check_in

        return run_worker(check_in.run_check_in, check_in_id)
    run_id = event.get("run_id") if isinstance(event, dict) else None
    if not isinstance(run_id, str) or not run_id:
        print("plan generation: no run id; nothing was asked", file=sys.stderr)
        return {"status": "ignored"}
    return run_worker(plan_generation.run_generation, run_id)
