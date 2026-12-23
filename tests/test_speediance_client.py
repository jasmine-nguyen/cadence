"""Running speediance-cli: only the Speediance keys reach the tool, and its output never leaks."""

import json
import os
import subprocess
import tempfile
from pathlib import Path

import pytest

from backend import speediance_client
from tests.support.fake_speediance_cli import FakeSpeedianceCli as _FakeCli
from tests.support.fake_speediance_cli import install_fake_tool as _fake_tool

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


def _tool_on_path(monkeypatch, tmp_path, script):
    """A real shell-script tool on PATH (the Mac's case: no bundled tool), running `script`."""
    tools = tmp_path / "go-bin"
    tools.mkdir()
    tool = tools / "speediance-cli"
    tool.write_text("#!/bin/sh\n" + script)
    tool.chmod(0o755)
    monkeypatch.setattr(speediance_client, "SPEEDIANCE_CLI_PATH", tmp_path / "absent")
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}/usr/bin:/bin")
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
            "SPEEDIANCE_TOKEN_CACHE": "/tmp/speediance/968ac4d06aa62022/token.json",  # her account's own cache
            "SPEEDIANCE_EMAIL": "jas@example.com",
            "SPEEDIANCE_PASSWORD": "gm2-password",
            "SPEEDIANCE_REGION": region,
            "SPEEDIANCE_DEVICE_TYPE": device_type,
        }

    captured = capsys.readouterr()
    assert "secret-user-id" not in captured.out + captured.err
    assert "gm2-password" not in captured.out + captured.err


def test_a_fresh_login_check_uses_an_empty_temp_token_cache_never_the_saved_one_and_keeps_nothing(
    monkeypatch, tmp_path
):
    _fake_tool(monkeypatch, tmp_path)
    for name, value in BASE_ENV.items():
        monkeypatch.setenv(name, value)
    cli = _FakeCli(returncode=2)

    assert speediance_client.check_login(SECRET, run=cli, fresh_token_cache=True) == 2

    cache = Path(cli.calls[0][1]["env"]["SPEEDIANCE_TOKEN_CACHE"])
    saved_cache = Path(BASE_ENV["SPEEDIANCE_TOKEN_CACHE"]).parent
    assert saved_cache not in cache.parents  # a cached token can't hide a wrong password
    assert Path(tempfile.gettempdir()) in cache.parents
    assert not cache.parent.parent.exists()  # the temp folder is gone afterwards


def test_a_login_timeout_raises_a_fixed_error_without_the_captured_output(monkeypatch, tmp_path):
    _fake_tool(monkeypatch, tmp_path)

    with pytest.raises(speediance_client.SpeedianceTimeoutError) as err:  # Settings shows it as "took too long"
        speediance_client.check_login(SECRET, run=_hangs)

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
    seen_env = tmp_path / "seen-env"
    _tool_on_path(
        monkeypatch, tmp_path,
        f'env > "{seen_env}"\n'
        'echo "user id 4242-secret-user-id"\n'
        'echo "token at $SPEEDIANCE_TOKEN_CACHE" >&2\n'
        "exit 2\n",
    )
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


@pytest.fixture
def tool(monkeypatch, tmp_path):
    """The bundled-tool stand-in, with the Lambda-like environment set."""
    for name, value in BASE_ENV.items():
        monkeypatch.setenv(name, value)
    return _fake_tool(monkeypatch, tmp_path)


def _assert_ran_in_a_removed_temp_dir(kwargs):
    cwd = Path(kwargs["cwd"]).resolve()
    assert cwd.parent == Path(tempfile.gettempdir()).resolve()
    assert not cwd.exists()  # cleaned up after the call
    assert set(kwargs["env"]) == SPEEDIANCE_ENV_KEYS
    return cwd


def _hangs(args, **kwargs):
    raise subprocess.TimeoutExpired(args, kwargs["timeout"], output="4242-secret-user-id")


_CALLS = {
    "library": lambda run: speediance_client.get_library(SECRET, run=run),
    "push": lambda run: speediance_client.push_plan(SECRET, PLAN, run=run),
    "workouts": lambda run: speediance_client.get_workouts(SECRET, 7, run=run),
}


def test_get_library_writes_its_catalogue_file_in_a_temp_dir_and_returns_the_printed_catalogue(tool):
    cli = _FakeCli(stdout=json.dumps(CATALOGUE))

    assert speediance_client.get_library(SECRET, run=cli) == CATALOGUE

    args, kwargs = cli.calls[0]
    cwd = _assert_ran_in_a_removed_temp_dir(kwargs)
    assert [str(a) for a in args[:4]] == [str(tool), "library", "--json", "--out"]
    assert Path(args[4]).resolve() == cwd / "library.json" and len(args) == 5


def test_push_plan_dry_run_writes_the_plan_to_a_temp_file_and_adds_the_flag(tool):
    payload = {"name": "Cadence · Strength A", "actionLibraryList": []}
    cli = _FakeCli(stdout=json.dumps(payload), read_cwd=True)

    assert speediance_client.push_plan(SECRET, PLAN, dry_run=True, run=cli) == payload

    args, kwargs = cli.calls[0]
    cwd = _assert_ran_in_a_removed_temp_dir(kwargs)
    assert [str(a) for a in args[:2]] == [str(tool), "push"]
    assert Path(args[2]).resolve() == cwd / "plan.json"
    assert sorted(args[3:]) == ["--dry-run", "--json"]
    assert json.loads(cli.files_in_cwd[0]["plan.json"]) == PLAN


def test_a_real_push_has_no_dry_run_flag_and_may_return_null(tool):
    cli = _FakeCli(stdout="null")

    assert speediance_client.push_plan(SECRET, PLAN, run=cli) is None

    assert cli.calls[0][0][3:] == ["--json"]


def test_get_workouts_passes_the_days_and_returns_the_rows(tool):
    cli = _FakeCli(stdout=json.dumps(WORKOUT_ROWS))

    assert speediance_client.get_workouts(SECRET, 7, run=cli) == WORKOUT_ROWS

    args, kwargs = cli.calls[0]
    _assert_ran_in_a_removed_temp_dir(kwargs)
    assert [str(a) for a in args] == [str(tool), "workouts", "--days", "7", "--json"]


def test_get_workouts_refuses_fewer_than_one_day_without_running_the_tool(tool):
    cli = _FakeCli(stdout="[]")

    with pytest.raises(ValueError):
        speediance_client.get_workouts(SECRET, 0, run=cli)

    assert cli.calls == []


# Every command shares one runner, so the codes are tried on one command and the other commands once each.
@pytest.mark.parametrize("command, exit_code", [
    ("push", 2), ("push", 1), ("push", 64), ("push", 65), ("push", 78), ("library", 2), ("workouts", 2)])
def test_a_non_zero_exit_raises_a_fixed_error_with_the_code_and_no_output(tool, capsys, command, exit_code):
    cli = _FakeCli(returncode=exit_code, stdout='{"user": "4242-secret-user-id"}')

    with pytest.raises(speediance_client.SpeedianceCliError) as err:
        _CALLS[command](cli)

    assert err.value.exit_code == exit_code
    assert (exit_code == 2) == isinstance(err.value, speediance_client.SpeedianceAuthError)
    message = str(err.value)
    assert message.startswith(f"speediance-cli {command}")
    assert "secret-user-id" not in message and "gm2-password" not in message
    assert Path(cli.calls[0][1]["cwd"]).name not in message  # no temp path
    captured = capsys.readouterr()
    assert "secret-user-id" not in captured.out + captured.err


def test_exit_2_says_the_login_was_refused_and_to_check_the_login(tool):
    with pytest.raises(speediance_client.SpeedianceAuthError) as err:
        speediance_client.get_library(SECRET, run=_FakeCli(returncode=2))

    assert "refused the login" in str(err.value)
    assert "check the Speediance login" in str(err.value)
    assert "jas@example.com" not in str(err.value)


def test_each_speediance_account_gets_its_own_token_cache_so_a_shared_gm2_never_crosses_accounts():
    def cache(email):
        return speediance_client.cli_environment({"SPEEDIANCE_EMAIL": email}, BASE_ENV)["SPEEDIANCE_TOKEN_CACHE"]

    assert cache("jas@example.com") == "/tmp/speediance/968ac4d06aa62022/token.json"
    assert cache(" Jas@Example.com") == cache("jas@example.com")  # one account, one cache
    assert cache("partner@example.com") == "/tmp/speediance/594c99fe9fa5b19d/token.json"


def test_without_a_token_cache_setting_each_speediance_account_still_gets_its_own_cache_in_the_temp_folder():
    # On the Mac SPEEDIANCE_TOKEN_CACHE is unset: one shared cache would push one person's night into another's GM2.
    def cache(email):
        return speediance_client.cli_environment({"SPEEDIANCE_EMAIL": email}, {"HOME": "/home/sbx_user"})[
            "SPEEDIANCE_TOKEN_CACHE"]

    base = Path(tempfile.gettempdir()) / "cadence-speediance"
    assert cache("jas@example.com") == str(base / "968ac4d06aa62022" / "token.json")
    assert cache("partner@example.com") == str(base / "594c99fe9fa5b19d" / "token.json")


def test_unreadable_output_raises_a_fixed_error_with_nothing_chained(tool):
    with pytest.raises(speediance_client.SpeedianceCliError) as err:
        speediance_client.get_library(SECRET, run=_FakeCli(stdout="user 4242-secret-user-id"))

    assert "secret-user-id" not in str(err.value)
    assert err.value.__cause__ is None and err.value.__suppress_context__


def test_a_workouts_timeout_raises_a_fixed_error_with_nothing_chained(tool):
    with pytest.raises(speediance_client.SpeedianceCliError) as err:
        speediance_client.get_workouts(SECRET, 7, run=_hangs)

    assert str(err.value) == "speediance-cli workouts timed out"
    assert err.value.__cause__ is None and err.value.__suppress_context__


def test_real_tool_writes_its_files_in_a_temp_folder_and_its_output_never_reaches_the_logs(
    monkeypatch, tmp_path, capfd
):
    # a real process on PATH: library writes --out and prints the catalogue, push copies the plan file
    seen = tmp_path / "seen"
    seen.mkdir()
    _tool_on_path(
        monkeypatch, tmp_path,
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
        "fi\n",
    )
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
