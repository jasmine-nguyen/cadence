"""A stand-in for Speediance's own API (the opener every read of it goes through), and the session speediance-cli
leaves in its token cache, which those reads reuse."""

import json
import urllib.parse
from pathlib import Path

from backend.speediance_client import cli_environment


class FakeSpeedianceApi:
    """Stands in for the opener: answers by path (an exception is raised), records each request."""

    def __init__(self, replies):
        self.replies = replies
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        reply = self.replies[urllib.parse.urlsplit(request.full_url).path.removeprefix("/api/")]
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


def save_cli_session(creds, token, user_id):
    """Write the session speediance-cli leaves after a login into `creds`' token cache (set SPEEDIANCE_TOKEN_CACHE
    under a temp folder first)."""
    cache = Path(cli_environment(creds)["SPEEDIANCE_TOKEN_CACHE"])
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"token": token, "user_id": user_id}))
