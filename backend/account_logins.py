"""Each person's COROS and Speediance logins, stored encrypted in `account_logins`.

One Fernet token per service holds JSON {user_id, service, email, password, region}; the key is
`CADENCE_CREDS_KEY` in the secret, so a leaked database alone exposes nothing. `user_credentials` is the
only source of a person's `COROS_*` and `SPEEDIANCE_*` keys: it drops the secret's own (no fallback).

Never print, log or return a login, not even the email. Errors carry fixed text only.

Last resort: copy the logins `.env` holds into one person's row, from the repo root (safe to rerun; prints no values):
    python -m backend.account_logins copy-from-secret [--user-id ID] [--dry-run]
"""

import argparse
import json

from cryptography.fernet import Fernet, InvalidToken

from backend.db import Database, connect
from backend.secrets import get_secrets

CREDS_KEY = "CADENCE_CREDS_KEY"
SERVICES = ("coros", "speediance")
REGIONS = {"coros": ("eu", "us", "asia", "cn"), "speediance": ("Global", "EU")}  # what each service accepts
_KEYS = {
    "coros": ("COROS_EMAIL", "COROS_PASSWORD", "COROS_REGION"),
    "speediance": ("SPEEDIANCE_EMAIL", "SPEEDIANCE_PASSWORD", "SPEEDIANCE_REGION"),
}
_DEFAULT_REGIONS = {"coros": "us", "speediance": "Global"}
_LOGIN_KEYS = {key for keys in _KEYS.values() for key in keys}  # SPEEDIANCE_DEVICE_TYPE is the GM2's, not a login


class AccountLoginsError(Exception):
    """A stored login couldn't be written or read. The message is fixed text: never a value."""


def _fernet(secrets: dict) -> Fernet:
    try:
        return Fernet(secrets[CREDS_KEY])
    except (KeyError, ValueError, TypeError):
        raise AccountLoginsError("logins key missing") from None


def require_creds_key(secrets: dict) -> None:
    """Raise AccountLoginsError when `CADENCE_CREDS_KEY` is missing or isn't a Fernet key."""
    _fernet(secrets)


def encrypt_login(secrets: dict, user_id: str, service: str, email: str, password: str, region: str) -> str:
    login = {"user_id": user_id, "service": service, "email": email, "password": password, "region": region}
    return _fernet(secrets).encrypt(json.dumps(login).encode()).decode()


def decrypt_login(secrets: dict, user_id: str, service: str, token: str) -> dict:
    """{email, password, region}. A wrong key, a damaged token or one saved for another row is refused."""
    try:
        login = json.loads(_fernet(secrets).decrypt(token.encode()))
    except (InvalidToken, ValueError):
        raise AccountLoginsError("stored login unreadable") from None
    if login.get("user_id") != user_id or login.get("service") != service:
        raise AccountLoginsError("stored login unreadable")
    return login


def save_login(database: Database, secrets: dict, user_id: str, service: str, email: str, password: str,
               region: str, now: str) -> None:
    """Save (or replace) `user_id`'s `service` login. `now` is the ISO time it was connected."""
    database.execute(
        "INSERT INTO account_logins (user_id, service, login_enc, connected_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (user_id, service) DO UPDATE SET login_enc = excluded.login_enc, "
        "connected_at = excluded.connected_at",
        (user_id, service, encrypt_login(secrets, user_id, service, email, password, region), now),
    )


def email_used_by_someone_else(database: Database, secrets: dict, user_id: str, service: str, email: str) -> bool:
    """True when another person has a `service` login stored with `email` (any case)."""
    rows = database.execute("SELECT user_id, login_enc FROM account_logins WHERE service = ? AND user_id != ?",
                            (service, user_id))
    return any(decrypt_login(secrets, row["user_id"], service, row["login_enc"])["email"].lower() == email.lower()
               for row in rows)


def connected_services(database: Database, user_id: str) -> dict[str, str]:
    """service → when it was connected, for each login `user_id` has stored. Nothing is decrypted."""
    rows = database.execute("SELECT service, connected_at FROM account_logins WHERE user_id = ?", (user_id,))
    return {row["service"]: row["connected_at"] for row in rows}


# Which services `user_id` (the one parameter) has a login stored for, as one SQL value (comma-separated, NULL for
# none), so a caller's existing read can carry it; `services_from_sql` reads it back.
CONNECTED_SERVICES_SQL = "(SELECT group_concat(service) FROM account_logins WHERE user_id = ?)"


def services_from_sql(value: str | None) -> frozenset[str]:
    """`CONNECTED_SERVICES_SQL`'s value as a set of service names."""
    return frozenset(value.split(",")) if value else frozenset()


def gym_login_missing(connected, strength_days: int) -> bool:
    """Whether `strength_days` need a Speediance login that `connected` (her stored services) lacks: strength
    workouts go to the GM2, so a person without one gets runs only (0 strength days is always fine)."""
    return strength_days > 0 and "speediance" not in connected


def user_credentials(database: Database, secrets: dict, user_id: str) -> dict:
    """`secrets` with the COROS and Speediance email, password and region replaced by `user_id`'s stored logins.

    The secret's own login keys are always dropped: a service she hasn't connected is simply absent.
    """
    creds = {k: v for k, v in secrets.items() if k not in _LOGIN_KEYS}
    rows = database.execute("SELECT service, login_enc FROM account_logins WHERE user_id = ?", (user_id,))
    for row in rows:
        login = decrypt_login(secrets, user_id, row["service"], row["login_enc"])
        email_key, password_key, region_key = _KEYS[row["service"]]
        creds.update({email_key: login["email"], password_key: login["password"], region_key: login["region"]})
    return creds


def main(argv: list[str] | None = None) -> None:
    from datetime import datetime, timezone

    from backend.cli_errors import cli_failures, resolve_user_id  # here: it imports the COROS client

    parser = argparse.ArgumentParser(description="Copy the secret's COROS and Speediance logins into her row.")
    commands = parser.add_subparsers(dest="command", required=True)
    copy = commands.add_parser("copy-from-secret", help="store the secret's logins for one person (overwrites)")
    copy.add_argument("--user-id", help="whose row (default: the only user)")
    copy.add_argument("--dry-run", action="store_true", help="say what would be copied; save nothing")
    args = parser.parse_args(argv)

    with cli_failures(prefix="copy logins: "):
        secrets = get_secrets()  # the only reader of the secret's login keys
        database = connect(secrets)
        user_id = resolve_user_id(database, args.user_id)
        now = datetime.now(timezone.utc).isoformat()
        for service in SERVICES:
            email_key, password_key, region_key = _KEYS[service]
            if not (secrets.get(email_key) and secrets.get(password_key)):
                print(f"{service}: not in secret")
                continue
            if args.dry_run:
                print(f"{service}: would copy")
                continue
            region = secrets.get(region_key) or _DEFAULT_REGIONS[service]
            save_login(database, secrets, user_id, service, secrets[email_key], secrets[password_key], region, now)
            print(f"{service}: copied")


if __name__ == "__main__":
    main()
