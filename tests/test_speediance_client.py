"""Running speediance-cli: only the Speediance keys reach the tool, and its output never leaks."""

import json
import os
import subprocess
import tempfile
from pathlib import Path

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

    def __init__(self, returncode=0, stdout="Logged in as user 4242-secret-user-id\n"):
        self.returncode = returncode
        self.stdout = stdout
        self.calls = []
        self.files_in_cwd = []  # {name: text} of the working dir at each call

    def __call__(self, args, **kwargs):
        self.calls.append((list(args), kwargs))
        cwd = kwargs.get("cwd")
        self.files_in_cwd.append(
            {p.name: p.read_text() for p in Path(cwd).iterdir() if p.is_file()} if cwd else {}
        )
        return subprocess.CompletedProcess(
            args, self.returncode, stdout=self.stdout, stderr="warn: user 4242-secret-user-id"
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


CATALOGUE = [{"id": 101, "name": "Goblet Squat", "muscle": "Legs", "tab": "Strength"}]
PLAN = {
    "name": "Cadence · Strength A",
    "exercises": [{"id": 101, "title": "Goblet Squat", "sets": [{"reps": 10, "weight": 12.5, "mode": 1, "rest": 90}]}],
}
WORKOUT_ROWS = [
    {"training_id": 9, "title": "Strength A", "date": "2026-12-03", "duration_secs": 1800,
     "calories": 210, "volume": 3400, "type": 1, "kind": "template"},
]
SPEEDIANCE_ENV_KEYS = {
    "PATH", "HOME", "TMPDIR", "SPEEDIANCE_TOKEN_CACHE",
    "SPEEDIANCE_EMAIL", "SPEEDIANCE_PASSWORD", "SPEEDIANCE_REGION", "SPEEDIANCE_DEVICE_TYPE",
}


def _assert_ran_in_a_removed_temp_dir(kwargs):
    cwd = Path(kwargs["cwd"]).resolve()
    assert cwd.parent == Path(tempfile.gettempdir()).resolve()
    assert not cwd.exists()  # cleaned up after the call
    assert set(kwargs["env"]) == SPEEDIANCE_ENV_KEYS
    return cwd


def test_library_push_and_workouts_run_with_json_in_a_temp_dir_and_fail_with_fixed_errors(
    monkeypatch, tmp_path, capsys
):
    tool = _fake_tool(monkeypatch, tmp_path)
    for name, value in BASE_ENV.items():
        monkeypatch.setenv(name, value)

    # library: the forced catalogue write goes to the temp dir, the printed catalogue comes back
    cli = _FakeCli(stdout=json.dumps(CATALOGUE))
    assert speediance_client.get_library(SECRET, run=cli) == CATALOGUE
    args, kwargs = cli.calls[0]
    cwd = _assert_ran_in_a_removed_temp_dir(kwargs)
    assert [str(a) for a in args[:4]] == [str(tool), "library", "--json", "--out"]
    assert Path(args[4]).resolve() == cwd / "library.json" and len(args) == 5

    # push, dry run: the plan is written to plan.json in the temp dir and --dry-run is added
    payload = {"name": "Cadence · Strength A", "actionLibraryList": []}
    cli = _FakeCli(stdout=json.dumps(payload))
    assert speediance_client.push_plan(SECRET, PLAN, dry_run=True, run=cli) == payload
    args, kwargs = cli.calls[0]
    cwd = _assert_ran_in_a_removed_temp_dir(kwargs)
    assert [str(a) for a in args[:2]] == [str(tool), "push"]
    assert Path(args[2]).resolve() == cwd / "plan.json"
    assert sorted(args[3:]) == ["--dry-run", "--json"]
    assert json.loads(cli.files_in_cwd[0]["plan.json"]) == PLAN

    # push, real: no --dry-run; the server's reply may be null
    cli = _FakeCli(stdout="null")
    assert speediance_client.push_plan(SECRET, PLAN, run=cli) is None
    args, _ = cli.calls[0]
    assert args[3:] == ["--json"]

    # workouts: --days N, rows returned; days < 1 refused before running
    cli = _FakeCli(stdout=json.dumps(WORKOUT_ROWS))
    assert speediance_client.get_workouts(SECRET, 7, run=cli) == WORKOUT_ROWS
    args, kwargs = cli.calls[0]
    _assert_ran_in_a_removed_temp_dir(kwargs)
    assert [str(a) for a in args] == [str(tool), "workouts", "--days", "7", "--json"]
    cli = _FakeCli(stdout="[]")
    with pytest.raises(ValueError):
        speediance_client.get_workouts(SECRET, 0, run=cli)
    assert cli.calls == []

    # errors: exit 2 is a login failure, any other non-zero a general one; fixed text + the code only
    for exit_code, error_type in [
        (2, speediance_client.SpeedianceAuthError),
        (1, speediance_client.SpeedianceCliError),
        (64, speediance_client.SpeedianceCliError),
        (65, speediance_client.SpeedianceCliError),
        (78, speediance_client.SpeedianceCliError),
    ]:
        for call in (
            lambda run: speediance_client.get_library(SECRET, run=run),
            lambda run: speediance_client.push_plan(SECRET, PLAN, run=run),
            lambda run: speediance_client.get_workouts(SECRET, 7, run=run),
        ):
            cli = _FakeCli(returncode=exit_code, stdout='{"user": "4242-secret-user-id"}')
            with pytest.raises(error_type) as err:
                call(cli)
            assert err.value.exit_code == exit_code
            assert (exit_code == 2) == isinstance(err.value, speediance_client.SpeedianceAuthError)
            message = str(err.value)
            assert "secret-user-id" not in message and "gm2-password" not in message
            assert Path(cli.calls[0][1]["cwd"]).name not in message  # no temp path

    # unreadable stdout and a timeout: fixed errors, nothing chained
    with pytest.raises(speediance_client.SpeedianceCliError) as err:
        speediance_client.get_library(SECRET, run=_FakeCli(stdout="user 4242-secret-user-id"))
    assert "secret-user-id" not in str(err.value)
    assert err.value.__cause__ is None and err.value.__suppress_context__

    def hangs(args, **kwargs):
        raise subprocess.TimeoutExpired(args, kwargs["timeout"], output="4242-secret-user-id")

    with pytest.raises(speediance_client.SpeedianceCliError) as err:
        speediance_client.get_workouts(SECRET, 7, run=hangs)
    assert str(err.value) == "speediance-cli workouts timed out"
    assert err.value.__cause__ is None and err.value.__suppress_context__

    captured = capsys.readouterr()
    assert "secret-user-id" not in captured.out + captured.err


def test_real_tool_writes_its_files_in_a_temp_folder_and_its_output_never_reaches_the_logs(
    monkeypatch, tmp_path, capfd
):
    # a real process on PATH: library writes --out and prints the catalogue, push copies the plan file
    tools = tmp_path / "go-bin"
    tools.mkdir()
    seen = tmp_path / "seen"
    seen.mkdir()
    tool = tools / "speediance-cli"
    tool.write_text(
        "#!/bin/sh\n"
        'cmd="$1"\n'
        f'pwd -P > "{seen}/$cmd-cwd"\n'
        'echo "user 4242-secret-user-id" >&2\n'
        'if [ "$cmd" = "library" ]; then\n'
        '  while [ $# -gt 0 ]; do [ "$1" = "--out" ] && out="$2"; shift; done\n'
        f"  echo '{json.dumps(CATALOGUE)}' > \"$out\"\n"
        f'  ls > "{seen}/library-ls"\n'
        '  cat "$out"\n'
        'elif [ "$cmd" = "push" ]; then\n'
        f'  cp "$2" "{seen}/plan-copy"\n'
        f'  ls > "{seen}/push-ls"\n'
        "  echo '{\"ok\": true}'\n"
        "fi\n"
    )
    tool.chmod(0o755)
    monkeypatch.setattr(speediance_client, "SPEEDIANCE_CLI_PATH", tmp_path / "absent")
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}/usr/bin:/bin")
    repo = Path(speediance_client.__file__).resolve().parent.parent

    assert speediance_client.get_library(SECRET) == CATALOGUE
    assert speediance_client.push_plan(SECRET, PLAN) == {"ok": True}

    for cmd in ("library", "push"):
        cwd = Path((seen / f"{cmd}-cwd").read_text().strip())
        assert cwd.parent == Path(tempfile.gettempdir()).resolve()
        assert not cwd.exists()
    assert "library.json" in (seen / "library-ls").read_text().split()
    assert "plan.json" in (seen / "push-ls").read_text().split()
    assert json.loads((seen / "plan-copy").read_text()) == PLAN
    assert not (repo / "library.json").exists() and not (Path.cwd() / "library.json").exists()

    captured = capfd.readouterr()
    assert captured.out == "" and captured.err == ""
