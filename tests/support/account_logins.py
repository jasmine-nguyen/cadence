"""Shared stored-login setup: a test `CADENCE_CREDS_KEY` and `store_login`, which saves one person's
COROS or Speediance login in `account_logins` through the module's own save."""

from tests.support.fake_coros_api import COROS_CREDS

TEST_CREDS_KEY = "tZ9iX9FAqBpf0-B2C-POmys5s3AVAcmlKzhn85sKpWA="  # a Fernet key made for tests only
KEY_SECRETS = {"CADENCE_CREDS_KEY": TEST_CREDS_KEY}
# The secret as it is before the old keys are removed: the logins key plus the old shared COROS login, which no
# sign-in may use.
SECRET_WITH_OLD_LOGINS = {**COROS_CREDS, **KEY_SECRETS}

STORED_COROS = {"email": "partner.coros@example.com", "password": "St0red-C0r0s-Pass!", "region": "eu"}
STORED_SPEEDIANCE = {"email": "partner.gm2@example.com", "password": "St0red-Gym-Pass!", "region": "EU"}

# The same logins as secret-style keys, for `store_logins_from`: distinct from any test secret's own login.
STORED_LOGIN_KEYS = {
    "COROS_EMAIL": STORED_COROS["email"], "COROS_PASSWORD": STORED_COROS["password"],
    "COROS_REGION": STORED_COROS["region"],
    "SPEEDIANCE_EMAIL": STORED_SPEEDIANCE["email"], "SPEEDIANCE_PASSWORD": STORED_SPEEDIANCE["password"],
    "SPEEDIANCE_REGION": STORED_SPEEDIANCE["region"],
}

CONNECTED_AT = "2026-12-05T09:00:00+00:00"


def store_login(database, user_id, service, login):
    """Save `login` ({email, password, region}) as `user_id`'s `service` login with the test key."""
    from backend.account_logins import save_login

    save_login(database, KEY_SECRETS, user_id, service, login["email"], login["password"], login["region"],
               CONNECTED_AT)


def store_logins_from(database, creds, user_id=None):
    """Store the COROS and Speediance logins found in `creds` (secret-style `COROS_*`/`SPEEDIANCE_*` keys) for
    `user_id` (default: every user in the database), as the copy command would. A service without an email is
    skipped."""
    from backend.account_logins import _DEFAULT_REGIONS, _KEYS

    user_ids = [user_id] if user_id else [row["id"] for row in database.execute("SELECT id FROM users")]
    for uid in user_ids:
        for service, (email_key, password_key, region_key) in _KEYS.items():
            if creds.get(email_key):
                store_login(database, uid, service, {"email": creds[email_key],
                                                     "password": creds.get(password_key, ""),
                                                     "region": creds.get(region_key) or _DEFAULT_REGIONS[service]})
