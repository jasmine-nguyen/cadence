"""Stored COROS and Speediance logins: the copy-from-secret command and `user_credentials`."""

from tests.support.account_logins import KEY_SECRETS
from tests.support.core_rows import new_id, new_user, user_row

SECRET = {
    **KEY_SECRETS,
    "COROS_EMAIL": "jas.coros@example.com",
    "COROS_PASSWORD": "c0r0s-Sup3rS3cret!",
    "COROS_REGION": "us",
    "SPEEDIANCE_EMAIL": "jas.gm2@example.com",
    "SPEEDIANCE_PASSWORD": "Sp33d-Sup3rS3cret!",
    "SPEEDIANCE_REGION": "Global",
    "CLAUDE_API_KEY": "sk-test-not-real",
}
LOGIN_VALUES = [SECRET[k] for k in ("COROS_EMAIL", "COROS_PASSWORD", "SPEEDIANCE_EMAIL", "SPEEDIANCE_PASSWORD")]


def test_copy_from_secret_stores_jas_logins_scrambled_prints_no_values_and_only_her_row_signs_in_with_them(
    backend_db, monkeypatch, capsys
):
    from backend import account_logins

    database = backend_db[0]
    jas = new_user(database)
    monkeypatch.setattr(account_logins, "get_secrets", lambda: dict(SECRET))
    monkeypatch.setattr(account_logins, "connect", lambda secrets: database)

    account_logins.main(["copy-from-secret"])
    account_logins.main(["copy-from-secret"])  # safe to run again: overwrites, never doubles

    out, err = capsys.readouterr()
    assert out.splitlines().count("coros: copied") == 2
    assert out.splitlines().count("speediance: copied") == 2
    assert not [value for value in LOGIN_VALUES if value in out + err]

    rows = database.execute("SELECT * FROM account_logins")
    assert sorted((r["user_id"], r["service"]) for r in rows) == [(jas, "coros"), (jas, "speediance")]
    stored_text = " ".join(str(value) for row in rows for value in dict(row).values())
    assert not [value for value in LOGIN_VALUES if value in stored_text]  # a leaked table exposes nothing

    # Her sign-ins come from her row; other secret keys pass through untouched.
    secret_without_logins = {k: v for k, v in SECRET.items() if not k.startswith(("COROS_", "SPEEDIANCE_"))}
    creds = account_logins.user_credentials(database, secret_without_logins, jas)
    assert {k: creds.get(k) for k in SECRET} == SECRET

    # Someone with no stored logins never falls back to the secret's.
    partner = new_id()
    database.execute(*user_row(partner))
    partner_creds = account_logins.user_credentials(database, dict(SECRET), partner)
    assert not [k for k in partner_creds if k.startswith(("COROS_", "SPEEDIANCE_"))]
    assert partner_creds["CLAUDE_API_KEY"] == "sk-test-not-real"


def test_a_stored_login_read_with_a_wrong_or_missing_key_or_moved_to_another_person_is_refused_with_fixed_text(
    backend_db
):
    import pytest

    from backend.account_logins import AccountLoginsError, user_credentials
    from tests.support.account_logins import STORED_COROS, store_login

    database = backend_db[0]
    jas, partner = new_user(database), new_id()
    database.execute(*user_row(partner))
    store_login(database, jas, "coros", STORED_COROS)
    # A copy of Jas's row put under the partner's id must not sign the partner in as Jas.
    database.execute("INSERT INTO account_logins (user_id, service, login_enc, connected_at) "
                     "SELECT ?, service, login_enc, connected_at FROM account_logins WHERE user_id = ?", (partner, jas))

    other_key = "8Kz0ufOpZ1u2w9bV9xIi7bqOZQ0KqJcVPqQ8fK9zq3Y="  # a valid Fernet key, not the one it was saved with
    for secrets, user_id, message in [
        ({**KEY_SECRETS, "CADENCE_CREDS_KEY": other_key}, jas, "stored login unreadable"),
        ({}, jas, "logins key missing"),
        ({"CADENCE_CREDS_KEY": "not-a-key"}, jas, "logins key missing"),
        (KEY_SECRETS, partner, "stored login unreadable"),
    ]:
        with pytest.raises(AccountLoginsError) as raised:
            user_credentials(database, secrets, user_id)
        assert str(raised.value) == message
        assert raised.value.__cause__ is None  # nothing chained: a decrypt error could carry the token
        assert raised.value.__context__ is None or raised.value.__suppress_context__


def test_copy_from_secret_copies_only_what_the_secret_holds_and_a_dry_run_saves_nothing(
    backend_db, monkeypatch, capsys
):
    # [A1] a service missing from the secret is reported and left unstored; --dry-run stores nothing;
    # a missing region takes the service's default; a rerun replaces the stored password.
    from backend import account_logins

    database = backend_db[0]
    jas = new_user(database)
    secret = {**KEY_SECRETS, "COROS_EMAIL": SECRET["COROS_EMAIL"], "COROS_PASSWORD": SECRET["COROS_PASSWORD"],
              "SPEEDIANCE_EMAIL": SECRET["SPEEDIANCE_EMAIL"]}  # no COROS region, no Speediance password
    monkeypatch.setattr(account_logins, "get_secrets", lambda: dict(secret))
    monkeypatch.setattr(account_logins, "connect", lambda secrets: database)

    account_logins.main(["copy-from-secret", "--dry-run"])
    assert capsys.readouterr().out.splitlines() == ["coros: would copy", "speediance: not in secret"]
    assert database.execute("SELECT * FROM account_logins") == []

    account_logins.main(["copy-from-secret"])
    assert capsys.readouterr().out.splitlines() == ["coros: copied", "speediance: not in secret"]
    creds = account_logins.user_credentials(database, KEY_SECRETS, jas)
    assert {k: v for k, v in creds.items() if k.startswith(("COROS_", "SPEEDIANCE_"))} == {
        "COROS_EMAIL": SECRET["COROS_EMAIL"], "COROS_PASSWORD": SECRET["COROS_PASSWORD"], "COROS_REGION": "us"}

    secret["COROS_PASSWORD"] = "n3w-C0r0s-Pass!"
    account_logins.main(["copy-from-secret"])
    assert account_logins.user_credentials(database, KEY_SECRETS, jas)["COROS_PASSWORD"] == "n3w-C0r0s-Pass!"


def test_copy_from_secret_dry_run_with_both_logins_and_a_run_with_neither_store_nothing_and_print_no_login(
    backend_db, monkeypatch, capsys
):
    from backend import account_logins

    database = backend_db[0]
    new_user(database)
    monkeypatch.setattr(account_logins, "connect", lambda secrets: database)

    monkeypatch.setattr(account_logins, "get_secrets", lambda: dict(SECRET))
    account_logins.main(["copy-from-secret", "--dry-run"])
    assert capsys.readouterr().out.splitlines() == ["coros: would copy", "speediance: would copy"]

    monkeypatch.setattr(account_logins, "get_secrets", lambda: dict(KEY_SECRETS))
    account_logins.main(["copy-from-secret"])
    out, err = capsys.readouterr()
    assert out.splitlines() == ["coros: not in secret", "speediance: not in secret"]

    assert database.execute("SELECT * FROM account_logins") == []
    assert not [value for value in LOGIN_VALUES if value in out + err]


def test_copy_from_secret_without_the_logins_key_exits_1_with_fixed_text_and_stores_nothing(
    backend_db, monkeypatch, capsys
):
    # [A2]
    import pytest

    from backend import account_logins

    database = backend_db[0]
    new_user(database)
    secret = {k: v for k, v in SECRET.items() if k != "CADENCE_CREDS_KEY"}
    monkeypatch.setattr(account_logins, "get_secrets", lambda: dict(secret))
    monkeypatch.setattr(account_logins, "connect", lambda secrets: database)

    with pytest.raises(SystemExit) as exit_info:
        account_logins.main(["copy-from-secret"])

    out, err = capsys.readouterr()
    assert exit_info.value.code == 1
    assert err.strip() == "error: copy logins: logins key missing"
    assert not [value for value in LOGIN_VALUES if value in out + err]
    assert database.execute("SELECT * FROM account_logins") == []
