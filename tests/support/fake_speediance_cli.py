"""Stand-ins for speediance-cli: `FakeSpeedianceCli` replaces subprocess.run on the tool, and `install_fake_tool`
puts a runnable file at the bundled tool's path so `speediance_client.cli_path()` finds one."""

import subprocess
from pathlib import Path

from backend import speediance_client


class FakeSpeedianceCli:
    """Stands in for subprocess.run on speediance-cli: records the call, prints the user id like login does.

    With `read_cwd`, it also keeps `{name: text}` of the working folder's files at each call.
    """

    def __init__(self, returncode=0, stdout="Logged in as user 4242-secret-user-id\n", read_cwd=False):
        self.returncode = returncode
        self.stdout = stdout
        self.read_cwd = read_cwd
        self.calls = []
        self.files_in_cwd = []

    def __call__(self, args, **kwargs):
        self.calls.append((list(args), kwargs))
        if self.read_cwd:
            self.files_in_cwd.append({p.name: p.read_text() for p in Path(kwargs["cwd"]).iterdir() if p.is_file()})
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
