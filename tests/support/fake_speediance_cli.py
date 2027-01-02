"""Stand-ins for speediance-cli: `FakeSpeedianceCli` replaces subprocess.run on the tool, and `install_fake_tool`
puts a runnable file at the bundled tool's path so `speediance_client.cli_path()` finds one."""

import json
import subprocess
from pathlib import Path

from backend import speediance_client

SPEEDIANCE_CREDS = {"SPEEDIANCE_EMAIL": "jas@example.com", "SPEEDIANCE_PASSWORD": "gm2-password"}  # a stored GM2 login


class FakeSpeedianceCli:
    """Stands in for subprocess.run on speediance-cli: records the call, prints the user id like login does.

    With `read_cwd`, it also keeps `{name: text}` of the working folder's files at each call. `on_call()` runs at
    each call, while the tool would be running (e.g. to read what's saved by then).
    """

    def __init__(self, returncode=0, stdout="Logged in as user 4242-secret-user-id\n", read_cwd=False, on_call=None):
        self.returncode = returncode
        self.stdout = stdout
        self.read_cwd = read_cwd
        self.on_call = on_call
        self.calls = []
        self.files_in_cwd = []

    def __call__(self, args, **kwargs):
        self.calls.append((list(args), kwargs))
        if self.read_cwd:
            self.files_in_cwd.append({p.name: p.read_text() for p in Path(kwargs["cwd"]).iterdir() if p.is_file()})
        if self.on_call:
            self.on_call()
        return subprocess.CompletedProcess(
            args, self.returncode, stdout=self.stdout, stderr="warn: user 4242-secret-user-id"
        )


def install_fake_tool(monkeypatch, tmp_path, script=""):
    """A runnable stand-in at the bundled tool's path, running the shell `script` (by default: nothing)."""
    tool = tmp_path / "speediance-cli"
    tool.write_text("#!/bin/sh\n" + script)
    tool.chmod(0o755)
    monkeypatch.setattr(speediance_client, "SPEEDIANCE_CLI_PATH", tool)
    return tool


def signed_out_tool(creds, sessions):
    """speediance-cli's `workouts --json` after Speediance ended the saved sign-in (code 90): it lists nothing while
    `creds`' token cache is there, and `sessions` once the cache was dropped (it signs in afresh and saves the new
    session there, as the real tool does). `cache_at_each_run` records, per call, whether the cache was there."""
    cache = Path(speediance_client.cli_environment(creds)["SPEEDIANCE_TOKEN_CACHE"])
    tool = FakeSpeedianceCli(stdout="[]")
    tool.cache_at_each_run = []

    def on_call():
        signed_in_again = not cache.exists()
        tool.cache_at_each_run.append(not signed_in_again)
        tool.stdout = json.dumps(sessions, ensure_ascii=False) if signed_in_again else "[]"
        if signed_in_again:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"token": "session-token-2", "user_id": "4242-secret-user-id"}))

    tool.on_call = on_call
    return tool
