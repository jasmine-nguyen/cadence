"""The Lambda entry point (`backend/handler.py`): one invocation is one nightly run.

Seam: `handler(event, context)`. Only the system boundaries are faked: Secrets Manager
(`fake_secrets_manager`), the database (`backend_db`) and the nightly comparison itself.
"""

import json

import pytest

from backend import db, nightly
from tests.support import fake_secrets_manager
from tests.support.core_rows import new_id, user_row
from tests.support.fake_coros_api import COROS_CREDS


def test_each_invocation_re_reads_the_secret_and_a_failed_run_raises_a_fixed_error(
    backend_db, monkeypatch, capsys
):
    database = backend_db[0]
    db.apply_migrations(database)
    user_id = new_id()
    database.batch([user_row(user_id)])
    monkeypatch.setattr(nightly, "connect", lambda secrets: database)
    runs = []
    monkeypatch.setattr(nightly, "run_nightly", lambda database, creds, uid, today: runs.append(uid))

    leftover_password = "old-secret-pw-not-in-coros"
    calls = fake_secrets_manager.install(monkeypatch, response=[
        {"SecretString": json.dumps(COROS_CREDS)},
        {"SecretString": json.dumps(COROS_CREDS)},
        # The password was removed from the secret: the next run must see that, not a cached copy.
        {"SecretString": json.dumps({"COROS_EMAIL": COROS_CREDS["COROS_EMAIL"], "TURSO_AUTH_TOKEN": leftover_password})},
    ])

    from backend.handler import handler

    assert handler({"source": "schedule"}, None) == {"status": "ok"}
    assert handler({"source": "schedule"}, None) == {"status": "ok"}
    assert len(calls) == 2
    assert runs == [user_id, user_id]

    with pytest.raises(RuntimeError) as error_info:
        handler({}, None)

    out, err = capsys.readouterr()
    assert len(calls) == 3
    assert str(error_info.value) == "nightly run failed"
    assert err.strip() == "error: run_nightly: COROS credentials missing"
    shown = out + err + str(error_info.value)
    for value in (COROS_CREDS["COROS_EMAIL"], COROS_CREDS["COROS_PASSWORD"], leftover_password):
        assert value not in shown
