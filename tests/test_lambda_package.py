"""Building the Lambda zip from the Mac: linux/arm64 deps, backend source only, within Lambda limits."""

import os
import shutil
import zipfile
from pathlib import Path

import pytest

from backend import lambda_package

REAL_BACKEND = Path(__file__).resolve().parent.parent / "backend"
COROS_MCP_LINE = next(
    line.strip()
    for line in (REAL_BACKEND / "requirements.txt").read_text(encoding="utf-8").splitlines()
    if line.startswith("coros-mcp")
)


def _arg_after(cmd, flag):
    return Path(cmd[cmd.index(flag) + 1])


def _write(path, text="x", mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    os.chmod(path, mode)


class _FakePip:
    """Stands in for pip (network + subprocess): records commands, writes what pip would."""

    def __init__(self):
        self.commands = []

    def __call__(self, cmd):
        cmd = [str(part) for part in cmd]
        self.commands.append(cmd)
        if "-t" not in cmd:
            return
        target = _arg_after(cmd, "-t")
        if "--platform" in cmd:
            _write(target / "fake_dep" / "__init__.py", "VALUE = 1\n")
            _write(target / "fake_dep" / "tool", "#!/bin/sh\n", mode=0o755)
            _write(target / "fake_dep" / "__pycache__" / "x.cpython-312.pyc", "stale")
            _write(target / "bin" / "httpx", "#!/Users/jas/.venv/bin/python\n", mode=0o755)
        else:
            _write(target / "coros_mcp" / "__init__.py", "")


@pytest.fixture
def backend_copy(tmp_path):
    """The real backend source plus local-only files that must never ship."""
    backend = tmp_path / "backend"
    shutil.copytree(
        REAL_BACKEND,
        backend,
        ignore=shutil.ignore_patterns("__pycache__", ".venv", ".data", ".tokens", "build", "package", ".env*"),
    )
    _write(backend / "config.yaml", "goal: 10k\n")
    _write(backend / ".env", "CLAUDE_API_KEY=sk-secret\n")
    _write(backend / ".venv" / "lib" / "x.py")
    _write(backend / ".data" / "cadence.db")
    _write(backend / ".tokens" / "token.json", "{}")
    _write(backend / "__pycache__" / "a.cpython-312.pyc")
    _write(backend / "build" / "old.py")
    _write(backend / "package" / "stale.py")
    return backend


def test_build_zips_backend_source_and_linux_arm64_deps_reproducibly_without_local_files(
    tmp_path, backend_copy
):
    pip = _FakePip()
    first = lambda_package.build_package(
        output=tmp_path / "out" / "first.zip", backend_dir=backend_copy, run_pip=pip
    )

    with zipfile.ZipFile(first) as zf:
        infos = {info.filename: info for info in zf.infolist() if not info.is_dir()}
    names = set(infos)

    for expected in (
        "backend/__init__.py",
        "backend/db.py",
        "backend/nightly.py",
        "backend/workout_planners/claude.py",
        "backend/prompts/coach_system.md",
        "backend/migrations/0001_create_core_tables.sql",
        "backend/config.yaml",
        "coros_mcp/__init__.py",
        "fake_dep/__init__.py",
    ):
        assert expected in names, f"{expected} missing from the Lambda zip"

    for name in names:
        parts = name.split("/")
        assert not any(p.startswith(".") for p in parts), f"local-only file shipped: {name}"
        assert "__pycache__" not in parts and not name.endswith(".pyc"), name
        assert not name.startswith(("backend/build/", "backend/package/", "bin/")), name
    assert "backend/lambda_package.py" not in names

    assert (infos["fake_dep/tool"].external_attr >> 16) & 0o777 == 0o755
    assert (infos["backend/db.py"].external_attr >> 16) & 0o777 == 0o644

    platform_installs = [c for c in pip.commands if "--platform" in c]
    assert len(platform_installs) == 1
    deps = platform_installs[0]
    assert _arg_after(deps, "--platform") == Path("manylinux2014_aarch64")
    assert "--only-binary=:all:" in deps
    assert str(_arg_after(deps, "--python-version")) == "3.12"
    assert str(_arg_after(deps, "--implementation")) == "cp"
    assert not any("coros-mcp" in part or "coros_mcp" in part for part in deps)

    coros_wheel = [c for c in pip.commands if "wheel" in c]
    assert len(coros_wheel) == 1
    assert "--no-deps" in coros_wheel[0] and COROS_MCP_LINE in coros_wheel[0]
    coros_install = [c for c in pip.commands if "install" in c and "coros-mcp" in c]
    assert len(coros_install) == 1 and "--no-deps" in coros_install[0]

    second = lambda_package.build_package(
        output=tmp_path / "out" / "second.zip", backend_dir=backend_copy, run_pip=_FakePip()
    )
    assert first.read_bytes() == second.read_bytes()


@pytest.mark.parametrize(
    "zipped_bytes, unzipped_bytes, limit_in_message",
    [
        (51 * 1024 * 1024, 60 * 1024 * 1024, "50"),
        (1024, 251 * 1024 * 1024, "250"),
    ],
)
def test_package_over_a_lambda_limit_is_rejected_with_the_limit_in_mb(
    tmp_path, zipped_bytes, unzipped_bytes, limit_in_message
):
    zip_path = tmp_path / "cadence-lambda.zip"
    with open(zip_path, "wb") as f:
        f.truncate(zipped_bytes)

    with pytest.raises(lambda_package.PackageTooLargeError) as err:
        lambda_package.check_package_size(zip_path, unzipped_bytes)
    assert limit_in_message in str(err.value)
    assert "MB" in str(err.value)

    small = tmp_path / "small.zip"
    small.write_bytes(b"x" * 1024)
    lambda_package.check_package_size(small, 10 * 1024 * 1024)


def test_cli_returns_1_and_reports_error_when_pip_fails(tmp_path, monkeypatch, capsys):
    def failing_pip(cmd):
        raise lambda_package.subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(lambda_package, "_run_pip", failing_pip)

    assert lambda_package.main(["--output", str(tmp_path / "cadence-lambda.zip")]) == 1
    assert "failed" in capsys.readouterr().err
    assert not (tmp_path / "cadence-lambda.zip").exists()
