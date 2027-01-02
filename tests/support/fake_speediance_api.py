"""A stand-in for Speediance's own API (the opener every read of it goes through), and the session speediance-cli
leaves in its token cache, which those reads reuse."""

import json
import urllib.parse
from pathlib import Path

from backend.speediance_client import cli_environment
from tests.support.fake_speediance_cli import SPEEDIANCE_CREDS, install_fake_tool


class FakeSpeedianceApi:
    """Stands in for the opener: answers by path (an exception is raised), records each request (its method is
    `request.get_method()`). A reply may be a callable, given the request, so it can change over calls (e.g. a list
    that no longer holds a deleted workout)."""

    def __init__(self, replies):
        self.replies = replies
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        reply = self.replies[urllib.parse.urlsplit(request.full_url).path.removeprefix("/api/")]
        if callable(reply):
            reply = reply(request)
        if isinstance(reply, Exception):
            raise reply
        return _Response(json.dumps(reply).encode())


class _Response:
    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None


def signed_in_speediance(monkeypatch, tmp_path, token="session-token-1"):
    """Her GM2 login as after speediance-cli signed in: the stand-in tool at the bundled path, the token cache under
    `tmp_path`, and the session (`token`) the tool left there."""
    install_fake_tool(monkeypatch, tmp_path)
    monkeypatch.setenv("SPEEDIANCE_TOKEN_CACHE", str(tmp_path / "token.json"))
    save_cli_session(SPEEDIANCE_CREDS, token, "4242-secret-user-id")


def save_cli_session(creds, token, user_id):
    """Write the session speediance-cli leaves after a login into `creds`' token cache (set SPEEDIANCE_TOKEN_CACHE
    under a temp folder first)."""
    cache = Path(cli_environment(creds)["SPEEDIANCE_TOKEN_CACHE"])
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"token": token, "user_id": user_id}))
