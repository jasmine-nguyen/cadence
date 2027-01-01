"""Lambda entry points: the only file that knows about Lambda.

`handler` runs the nightly check. `api_handler` serves the app's server addresses
(`backend/app_api.py`) behind API Gateway's login check. `plan_generation_handler` runs a plan
build the app started (`POST /plan/generate`), as its own Lambda from the same zip. `reminder_handler` sends the
daily reminder (`backend/daily_reminder.py`) every 15 minutes, likewise. `pre_sign_up_handler` is the login
service's pre-sign-up trigger: a pass-through (sign-up is open; the emailed code proves the email).
"""

import base64
import json
import os
import sqlite3
import sys
from datetime import datetime

from backend import app_api, coach_limits, db, secrets
from backend.account_logins import AccountLoginsError, user_credentials
from backend.db import TursoError
from backend.secrets import MissingSecretKeyError, SecretsError


def _error_label(error: Exception) -> str:
    """What a failed handler logs: a missing key's fixed text (`secret key missing: EXPO_ACCESS_TOKEN`, key names
    only), else the error's type only, as other errors' text may hold SQL, responses or credentials."""
    return str(error) if isinstance(error, MissingSecretKeyError) else type(error).__name__


def short_user_id(user_id: str) -> str:
    """The code that names a person in logs: the first 8 characters of their id, never the email."""
    return user_id[:8]


def handler(event, context):
    """One invocation is one person's nightly run. The event is read for its flags and `user_id` only, never logged.

    The starter (`nightly_starter_handler`) sends `{"source": "schedule", "user_id": ...}`, one per person; without
    `user_id` (a manual run) it's the only user. A manual `{"practice_run": true}` runs a practice night; a manual
    `{"speediance_login_check": true}` only logs in to Speediance and runs no night. The schedule's event
    (`source: schedule`) never does either. `{"results_only": true}` (the hourly schedule's) only marks finished runs
    done: a failed one is logged without an email or an error, as the next hour tries again and 22:00 emails.
    """
    user_id = event.get("user_id") if isinstance(event, dict) else None
    if not (isinstance(user_id, str) and user_id):
        user_id = None
    manual = isinstance(event, dict) and event.get("source") != "schedule"
    if manual and event.get("speediance_login_check") is True:
        return _check_speediance_login(user_id)

    from backend import nightly  # here, so the API's cold start skips COROS and Claude
    from backend.nightly_failure_reasons import FailureReport

    practice = manual and event.get("practice_run") is True
    results_only = not practice and isinstance(event, dict) and event.get("results_only") is True
    label = "nightly practice run" if practice else "results check" if results_only else "nightly run"
    if user_id:
        label += f" [{short_user_id(user_id)}]"
    argv = (["--user-id", user_id] if user_id else []) + (["--practice"] if practice else [])
    argv += ["--results-only"] if results_only else []
    secrets.clear_cache()  # a warm Lambda keeps memory: re-read the secret every night
    report = FailureReport(user_id=user_id)
    try:
        result = nightly.main(argv, report=report)  # explicit argv: never Lambda's sys.argv
    except SystemExit as exit_:
        if exit_.code not in (None, 0):
            # fail() already printed the fixed reason to stderr (CloudWatch); mark the run failed.
            print(f"{label}: failed", file=sys.stderr)
            if results_only:
                return {"status": "failed"}
            if practice:  # manual: she sees why on screen
                raise RuntimeError("nightly run failed") from None
            try:
                _send_failure_email(report)
            except Exception as error:  # the type only: AWS text may hold the topic or message
                print(f"{label}: alert not sent ({type(error).__name__})")
                raise RuntimeError("nightly run failed") from None  # the alarm emails instead
            print(f"{label}: alert sent")
            return {"status": "failed"}  # not an error: the alarm would send a second email
        print(f"{label}: ok")
    else:
        print(f"{label}: ok" + (f" · {result.summary()}" if result else ""))
    return {"status": "ok"}


def _send_failure_email(report) -> None:
    """Email why the night failed (fixed reasons, the person's short id) through the alarm's SNS topic."""
    from backend.coros_client import MELBOURNE
    from backend.nightly_failure_reasons import Reason, alarm_message

    subject, body = alarm_message(short_user_id(report.user_id) if report.user_id else None,
                                  report.reasons or [(Reason.UNEXPECTED, None)], report.night,
                                  datetime.now(MELBOURNE))
    _publish_alert(os.environ["CADENCE_SNS_ALERT_TOPIC_ARN"], subject, body)


def _publish_alert(topic_arn: str, subject: str, body: str) -> None:
    import boto3  # ships with the Lambda runtime; not needed locally

    boto3.client("sns").publish(TopicArn=topic_arn, Subject=subject, Message=body)


def _check_speediance_login(user_id: str | None) -> dict:
    """Run `speediance-cli login` with `user_id`'s (else the only user's) stored login; log only ok or the exit code,
    never its output."""
    from backend import speediance_client

    secrets.clear_cache()
    try:
        secrets_ = secrets.get_secrets()
        database = db.connect(secrets_)
        user_id = user_id or db.only_user_id(database)
        if user_id is None:
            print("speediance login check: failed (expected exactly one user; add user_id to the event)",
                  file=sys.stderr)
            raise RuntimeError("speediance login check failed")
        print(f"speediance login check [{short_user_id(user_id)}]")
        creds = user_credentials(database, secrets_, user_id)
        if "SPEEDIANCE_EMAIL" not in creds:
            print("speediance login check: failed (no Speediance login stored)", file=sys.stderr)
            raise RuntimeError("speediance login check failed")
        code = speediance_client.check_login(creds)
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


def _invoke_async(function_name: str, payload: dict) -> None:
    """Invoke a Lambda without waiting for it."""
    import boto3  # ships with the Lambda runtime; not needed locally

    boto3.client("lambda").invoke(FunctionName=function_name, InvocationType="Event", Payload=json.dumps(payload))


def _start_worker(payload: dict) -> None:
    """Invoke the plan build Lambda without waiting for it."""
    _invoke_async(os.environ["CADENCE_PLAN_GENERATION_FUNCTION"], payload)


def nightly_starter_handler(event, context):
    """The 22:00 schedule's target: start one nightly run (`cadence-nightly`, async) per person who gets a night
    (`list_users_for_nightly`), so each has its own 15 minutes and fails alone. Never runs a night itself.
    One failed start doesn't stop the rest; the invocation fails after all were tried. Logs name a person by
    `short_user_id` only and an error by its type only.

    The hourly schedule's `{"results_only": true}` starts each person's results check the same way, but a failure only
    logs (`status: failed`): the alarm would email every hour of an outage, which 22:00 reports anyway."""
    from backend.planned_workouts import list_users_for_nightly

    results_only = isinstance(event, dict) and event.get("results_only") is True
    secrets.clear_cache()  # a warm Lambda keeps memory: re-read the secret every night
    try:
        user_ids = list_users_for_nightly(db.connect(secrets.get_secrets()))
    except (SecretsError, TursoError, sqlite3.Error) as error:
        print(f"nightly starter: failed ({_error_label(error)})", file=sys.stderr)
        if results_only:
            return {"status": "failed", "started": 0}
        raise RuntimeError("nightly starter failed") from None
    function_name = os.environ["CADENCE_NIGHTLY_FUNCTION"]
    flags = {"results_only": True} if results_only else {}
    failed = 0
    for user_id in user_ids:
        try:
            _invoke_async(function_name, {"source": "schedule", "user_id": user_id, **flags})
        except Exception as error:  # the type only: AWS text may hold the payload
            failed += 1
            print(f"nightly starter: failed to start [{short_user_id(user_id)}] ({type(error).__name__})",
                  file=sys.stderr)
        else:
            print(f"nightly starter: started [{short_user_id(user_id)}]")
    if failed:
        print(f"nightly starter: {failed} of {len(user_ids)} failed to start", file=sys.stderr)
        if results_only:
            return {"status": "failed", "started": len(user_ids) - failed}
        raise RuntimeError("nightly starter failed")
    return {"status": "ok", "started": len(user_ids)}


def _start_plan_generation(run_id: str) -> None:
    """Start the plan build Lambda without waiting for it: the payload holds the run id only."""
    _start_worker({"run_id": run_id})


def _start_check_in(check_in_id: str) -> None:
    """Start a check-in re-plan on the plan build Lambda without waiting for it: the payload holds the id only."""
    _start_worker({"check_in_id": check_in_id})


def _start_pace_change(pace_change_id: str) -> None:
    """Start a pace change re-plan on the plan build Lambda without waiting for it: the payload holds the id only."""
    _start_worker({"pace_change_id": pace_change_id})


def _start_strength_fill(plan_id: str) -> None:
    """Start writing a plan's missing strength exercises on the plan build Lambda: the payload holds the plan id
    only."""
    _start_worker({"strength_fill_plan_id": plan_id})


class _LoginCheckError(Exception):
    """A live login check failed; `kind` is refused, timeout or unavailable. Fixed text only."""

    def __init__(self, kind: str):
        super().__init__(f"login {kind}")
        self.kind = kind


_LOGIN_CHECK_TIMEOUT_S = 12  # one check must fit in the API Lambda's 29 s


def _check_login(service: str, login: dict) -> None:
    """Sign in to COROS or Speediance once with a login she's saving (Settings or onboarding's Connect your accounts).

    The clients are imported here, so other requests' cold start skips coros-mcp. A failure raises an error with a
    `kind` (refused, timeout or unavailable; COROS also wrong region): `coros_client.CorosLoginError` for COROS,
    `_LoginCheckError` for Speediance. Nothing is kept (Speediance gets an empty token cache)."""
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
        secrets_ = secrets.get_secrets()
        response = app_api.handle_request(
            db.connect(secrets_),
            (context_.get("http") or {}).get("method", ""),
            event.get("rawPath", ""),
            claims,
            body,
            exempt_emails=coach_limits.exempt_emails(secrets_),  # an edit applies from the next fresh read
            start_plan_generation=_start_plan_generation,
            start_check_in=_start_check_in,
            check_login=_check_login,
            creds_key=secrets_.get("CADENCE_CREDS_KEY", ""),
            start_strength_fill=_start_strength_fill,
            start_pace_change=_start_pace_change,
        )
    except (TursoError, SecretsError, sqlite3.Error, AccountLoginsError) as error:
        print(f"api: server unavailable ({_error_label(error)})", file=sys.stderr)
        secrets.clear_cache()  # the token may have changed: the next request re-reads the secret
        return _response(503, {"error": "server unavailable"})
    return _response(response.status, response.body)


def pre_sign_up_handler(event, context):
    """Cognito's pre-sign-up trigger: a pass-through, as sign-up is open (kept so a release is safe whichever of the
    code and Terraform lands first). Logs the outcome only, never the email or the event."""
    print("sign-up: allowed")
    return event  # unchanged: no auto-confirm, so Cognito still emails the code


def reminder_handler(event, context):
    """One 15-minute schedule tick: send every person's reminder that's due. Logs fixed lines and short ids only,
    never the message or the token; any failure raises a fixed error (after the others are sent) so the alarm fires."""
    from backend import daily_reminder

    secrets.clear_cache()  # a warm Lambda keeps memory: re-read the secret every run
    try:
        tick = daily_reminder.send_reminders_now(secrets.get_secrets())
    except Exception as error:
        print(f"reminder: failed ({_error_label(error)})", file=sys.stderr)
        raise RuntimeError("reminder failed") from None
    for user_id, reason in tick.failed:
        print(f"reminder: failed [{short_user_id(user_id)}] ({reason})", file=sys.stderr)
    if tick.sent:
        print(f"reminder: sent {tick.sent}")
    elif not tick.failed:
        print("reminder: not due")
    if tick.failed:
        raise RuntimeError("reminder failed")
    return {"status": "sent" if tick.sent else "not due"}


def plan_generation_handler(event, context):
    """One plan build the app started (`{"run_id": ...}`), one missed-runs check-in re-plan (`{"check_in_id": ...}`),
    one pace change re-plan (`{"pace_change_id": ...}`), or the exercises for strength days she added
    (`{"strength_fill_plan_id": ...}`). Progress and outcome go on the run's, check-in's or pace change's row; logs
    are fixed text."""
    from backend import pace_change, plan_generation  # here, so the API's cold start skips COROS and Claude
    from backend.coros_client import MELBOURNE

    def run_worker(work, id_: str) -> dict:
        secrets.clear_cache()  # a warm Lambda keeps memory: re-read the secret every job
        secrets_ = secrets.get_secrets()
        work(db.connect(secrets_), secrets_, id_, datetime.now(MELBOURNE).date())
        return {"status": "ok"}

    def run_check_in(*args) -> None:
        from backend import check_in  # here: only a check-in loads it

        check_in.run_check_in(*args, start_strength_fill=_start_strength_fill)

    def run_pace_change(*args) -> None:
        pace_change.run_pace_change(*args, start_strength_fill=_start_strength_fill)

    jobs = (("check_in_id", run_check_in), ("pace_change_id", run_pace_change),
            ("strength_fill_plan_id", plan_generation.fill_strength_days), ("run_id", plan_generation.run_generation))
    for key, work in jobs:
        id_ = event.get(key) if isinstance(event, dict) else None
        if isinstance(id_, str) and id_:
            return run_worker(work, id_)
    print("plan generation: no run id; nothing was asked", file=sys.stderr)
    return {"status": "ignored"}
