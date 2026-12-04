"""Running speediance-cli: only the Speediance keys reach the tool, and its output never leaks."""

import os
import subprocess

import pytest

from backend import speediance_client

BASE_ENV = {
    "PATH": "/var/lang/bin:/usr/bin",
    "HOME": "/home/sbx_user",
    "TMPDIR": "/tmp",
    "SPEEDIANCE_TOKEN_CACHE": "/tmp/speediance/token.json",
    "AWS_SECRET_ACCESS_KEY": "aws-secret",
    "AWS_SESSION_TOKEN": "aws-session",
    "CLAUDE_API_KEY": "sk-claude",
}
SECRET = {
    "SPEEDIANCE_EMAIL": "jas@example.com",
    "SPEEDIANCE_PASSWORD": "gm2-password",
    "COROS_PASSWORD": "coros-password",
    "TURSO_AUTH_TOKEN": "turso-token",
}


class _FakeCli:
    """Stands in for subprocess.run on speediance-cli: records the call, prints the user id like login does."""

    def __init__(self, returncode=0):
        self.returncode = returncode
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append((list(args), kwargs))
        return subprocess.CompletedProcess(
            args, self.returncode, stdout="Logged in as user 4242-secret-user-id\n", stderr="note"
        )



def _fake_tool(monkeypatch, tmp_path):
    """A runnable stand-in at the bundled tool's path."""
    tool = tmp_path / "speediance-cli"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    monkeypatch.setattr(speediance_client, "SPEEDIANCE_CLI_PATH", tool)
    return tool

def test_login_passes_only_speediance_keys_and_the_token_cache_and_never_echoes_the_output(
    monkeypatch, tmp_path, capsys
):
    tool = _fake_tool(monkeypatch, tmp_path)
    for name, value in BASE_ENV.items():
        monkeypatch.setenv(name, value)

    cases = [
        # (secret overrides, expected region, expected device type, exit code)
        ({}, "Global", "1", 0),  # GM2 catalogue is device type 1
        ({"SPEEDIANCE_REGION": "", "SPEEDIANCE_DEVICE_TYPE": ""}, "Global", "1", 2),
        ({"SPEEDIANCE_REGION": "EU", "SPEEDIANCE_DEVICE_TYPE": "2"}, "EU", "2", 0),
    ]
    for overrides, region, device_type, exit_code in cases:
        cli = _FakeCli(returncode=exit_code)

        assert speediance_client.check_login({**SECRET, **overrides}, run=cli) == exit_code

        assert len(cli.calls) == 1
        args, kwargs = cli.calls[0]
        assert [str(a) for a in args] == [str(tool), "login"]
        assert kwargs["env"] == {
            "PATH": BASE_ENV["PATH"],
            "HOME": BASE_ENV["HOME"],
            "TMPDIR": BASE_ENV["TMPDIR"],
            "SPEEDIANCE_TOKEN_CACHE": "/tmp/speediance/token.json",
            "SPEEDIANCE_EMAIL": "jas@example.com",
            "SPEEDIANCE_PASSWORD": "gm2-password",
            "SPEEDIANCE_REGION": region,
            "SPEEDIANCE_DEVICE_TYPE": device_type,
        }

    captured = capsys.readouterr()
    assert "secret-user-id" not in captured.out + captured.err
    assert "gm2-password" not in captured.out + captured.err


def test_a_login_timeout_raises_a_fixed_error_without_the_captured_output(monkeypatch, tmp_path):
    tool = _fake_tool(monkeypatch, tmp_path)

    def hangs(args, **kwargs):
        raise subprocess.TimeoutExpired(args, kwargs["timeout"], output="secret-user-id")

    with pytest.raises(speediance_client.SpeedianceCliError) as err:
        speediance_client.check_login(SECRET, run=hangs)

    assert str(err.value) == "speediance-cli login timed out"
    assert err.value.__cause__ is None and err.value.__suppress_context__


def test_a_missing_cli_raises_a_fixed_error(monkeypatch, tmp_path):
    monkeypatch.setattr(speediance_client, "SPEEDIANCE_CLI_PATH", tmp_path / "absent")
    monkeypatch.setattr(speediance_client.shutil, "which", lambda name: None)

    with pytest.raises(speediance_client.SpeedianceCliError, match="^speediance-cli not found$"):
        speediance_client.check_login(SECRET, run=_FakeCli())


def test_without_a_bundled_cli_the_one_on_path_runs_and_its_output_never_reaches_the_logs(
    monkeypatch, tmp_path, capfd
):
    # [A1] a real process: the Mac's tool on PATH, printing the user id the way login does
    tools = tmp_path / "go-bin"
    tools.mkdir()
    seen_env = tmp_path / "seen-env"
    tool = tools / "speediance-cli"
    tool.write_text(
        "#!/bin/sh\n"
        f'env > "{seen_env}"\n'
        'echo "user id 4242-secret-user-id"\n'
        'echo "token at $SPEEDIANCE_TOKEN_CACHE" >&2\n'
        "exit 2\n"
    )
    tool.chmod(0o755)
    monkeypatch.setattr(speediance_client, "SPEEDIANCE_CLI_PATH", tmp_path / "absent")
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}/usr/bin:/bin")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret")

    assert speediance_client.check_login(SECRET) == 2

    captured = capfd.readouterr()
    assert captured.out == "" and captured.err == ""
    env = seen_env.read_text()
    assert "SPEEDIANCE_EMAIL=jas@example.com" in env
    assert "aws-secret" not in env and "coros-password" not in env
