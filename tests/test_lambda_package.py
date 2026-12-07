"""Building the Lambda zip from the Mac: linux/arm64 deps, backend source only, within Lambda limits."""

import os
import shutil
import zipfile
from pathlib import Path

import pytest

from backend import lambda_package
from tests.support.repo import REPO_ROOT

REAL_BACKEND = REPO_ROOT / "backend"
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
        self.requirement_files = []  # (path, text) of every -r file, read while it still exists

    def __call__(self, cmd):
        cmd = [str(part) for part in cmd]
        self.commands.append(cmd)
        for i, part in enumerate(cmd):
            if part == "-r":
                path = Path(cmd[i + 1])
                self.requirement_files.append((path, path.read_text(encoding="utf-8")))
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


class _FakeGo:
    """Stands in for the Go toolchain: records each build, writes where a cross-built `go install` would."""

    BINARY = b"\x7fELF fake speediance-cli"

    def __init__(self):
        self.builds = []  # (cmd, env)

    def __call__(self, cmd, env):
        cmd = [str(part) for part in cmd]
        self.builds.append((cmd, dict(env)))
        built = lambda_package.go_built_binary(env["GOPATH"])
        built.parent.mkdir(parents=True, exist_ok=True)
        built.write_bytes(self.BINARY)
        os.chmod(built, 0o644)  # the build must set the executable bit itself


@pytest.fixture(autouse=True)
def fake_go(monkeypatch):
    """No test ever runs the real Go toolchain or downloads the Speediance tool."""
    go = _FakeGo()
    monkeypatch.setattr(lambda_package, "_run_go", go)
    return go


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
        "backend/prompts/coaching_rules.md",
        "backend/migrations/0001_create_core_tables.sql",
        "backend/config.example.yaml",
        "coros_mcp/__init__.py",
        "fake_dep/__init__.py",
    ):
        assert expected in names, f"{expected} missing from the Lambda zip"

    for name in names:
        parts = name.split("/")
        assert not any(p.startswith(".") for p in parts), f"local-only file shipped: {name}"
        assert "__pycache__" not in parts and not name.endswith(".pyc"), name
        assert not name.startswith(("backend/build/", "backend/package/")), name
        # pip's console scripts carry the Mac's Python: only the Speediance tool ships in bin/
        assert not name.startswith("bin/") or name == "bin/speediance-cli", name
    assert "backend/lambda_package.py" not in names
    assert "backend/config.yaml" not in names  # Jas's goal settings hold health data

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


def _build(tmp_path, backend_dir, name="cadence-lambda.zip", pip=None):
    return lambda_package.build_package(
        output=tmp_path / "out" / name, backend_dir=backend_dir, run_pip=pip or _FakePip()
    )


def test_zip_holds_the_speediance_cli_as_an_executable_linux_arm64_build_of_the_pinned_version(
    tmp_path, backend_copy, fake_go
):
    with zipfile.ZipFile(_build(tmp_path, backend_copy)) as zf:
        info = zf.getinfo("bin/speediance-cli")
        assert zf.read(info) == _FakeGo.BINARY
    assert (info.external_attr >> 16) & 0o777 == 0o755

    assert len(fake_go.builds) == 1
    cmd, env = fake_go.builds[0]
    assert cmd[:2] == ["go", "install"]
    assert "-modcacherw" in cmd
    # commit f8157ef94171: no /v2 in the module path, so @latest would give the old v1.1.0
    assert cmd[-1] == (
        "github.com/stozo04/speediance-cli/cmd/speediance-cli"
        "@v1.1.1-0.20260910174515-f8157ef94171"
    )
    assert (env["GOOS"], env["GOARCH"], env["CGO_ENABLED"]) == ("linux", "arm64", "0")
    assert "GOBIN" not in env  # a cross-compiled go install refuses a set GOBIN


def test_lambda_deps_come_from_the_backend_pins_minus_coros_mcp_plus_lambda_extras(tmp_path, backend_copy):
    # [A1] the pin lives in backend/requirements.txt only: change it and the build follows
    requirements = backend_copy / "requirements.txt"
    new_pin = "coros-mcp @ git+https://github.com/cygnusb/coros-mcp@0000000000000000000000000000000000000000"
    requirements.write_text(
        "\n".join(new_pin if line.startswith("coros-mcp") else line
                  for line in requirements.read_text(encoding="utf-8").splitlines()) + "\n",
        encoding="utf-8",
    )
    pip = _FakePip()
    _build(tmp_path, backend_copy, pip=pip)

    wheel = next(c for c in pip.commands if "wheel" in c)
    assert new_pin in wheel and COROS_MCP_LINE not in wheel

    extras = backend_copy / "lambda-requirements.txt"
    files = dict(pip.requirement_files)
    assert extras in files, "Lambda extras not installed"
    backend_reqs = [text for path, text in files.items() if path != extras]
    assert len(backend_reqs) == 1
    lines = backend_reqs[0].splitlines()
    assert "anthropic==1.11.0" in lines
    # a git URL under --only-binary=:all: --platform makes pip fail, so coros-mcp must not be here
    assert not any("coros" in line for line in lines)


def test_local_only_files_in_nested_folders_never_ship(tmp_path, backend_copy):
    # [A2]
    for planted in (
        "prompts/.DS_Store",
        "prompts/.cache/draft.md",
        "workout_planners/.env",
        "workout_planners/__pycache__/claude.cpython-312.pyc",
        "migrations/.tokens/token.json",
        "workout_planners/build/old.py",
    ):
        _write(backend_copy / planted, "secret")

    with zipfile.ZipFile(_build(tmp_path, backend_copy)) as zf:
        names = set(zf.namelist())

    assert "backend/workout_planners/claude.py" in names
    leaked = sorted(
        n for n in names
        if any(p.startswith(".") or p in ("__pycache__", "build") for p in n.split("/"))
    )
    assert leaked == []


def test_fresh_checkout_with_new_mtimes_and_other_umask_gives_identical_zip(tmp_path, backend_copy):
    # [A3] a new clone has new mtimes and maybe a different umask: Terraform must not redeploy
    first = _build(tmp_path, backend_copy, "first.zip").read_bytes()

    for path in backend_copy.rglob("*"):
        if path.is_file():
            os.utime(path, (1_900_000_000, 1_900_000_000))
            os.chmod(path, 0o664)
    os.chmod(backend_copy / "db.py", 0o600)

    assert _build(tmp_path, backend_copy, "second.zip").read_bytes() == first


def test_cli_builds_the_zip_and_reports_both_sizes(tmp_path, monkeypatch, capsys):
    # [A4]
    monkeypatch.setattr(lambda_package, "_run_pip", _FakePip())
    output = tmp_path / "cadence-lambda.zip"

    assert lambda_package.main(["--output", str(output)]) == 0

    out = capsys.readouterr().out
    assert f"Built {output}" in out and "MB zipped" in out and "MB unzipped" in out
    with zipfile.ZipFile(output) as zf:
        assert "backend/prompts/coaching_rules.md" in zf.namelist()


def test_cli_returns_1_and_explains_when_the_package_is_too_large(tmp_path, monkeypatch, capsys):
    # [A5]
    monkeypatch.setattr(lambda_package, "_run_pip", _FakePip())
    real_check = lambda_package.check_package_size
    monkeypatch.setattr(
        lambda_package, "check_package_size",
        lambda zip_path, unzipped: real_check(zip_path, unzipped, max_zipped=1),
    )

    assert lambda_package.main(["--output", str(tmp_path / "cadence-lambda.zip")]) == 1
    captured = capsys.readouterr()
    assert "Lambda package failed" in captured.err and "S3" in captured.err
    assert "Built" not in captured.out


def test_cli_returns_1_and_says_to_install_go_when_go_is_missing(tmp_path, monkeypatch, capsys):
    def no_go(cmd, env):
        raise FileNotFoundError(2, "No such file or directory", "go")

    monkeypatch.setattr(lambda_package, "_run_pip", _FakePip())
    monkeypatch.setattr(lambda_package, "_run_go", no_go)

    assert lambda_package.main(["--output", str(tmp_path / "cadence-lambda.zip")]) == 1
    assert "Lambda package failed: Go isn't installed (brew install go)" in capsys.readouterr().err
    assert not (tmp_path / "cadence-lambda.zip").exists()


def test_a_build_on_a_linux_arm64_host_still_ships_the_speediance_cli(tmp_path, backend_copy, monkeypatch):
    # [A3] backend/README.md's fallback builds inside Lambda's arm64 image. There the target is the
    # host, so `go install` writes $GOPATH/bin/speediance-cli, with no linux_arm64/ folder.
    import platform

    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "machine", lambda: "aarch64")

    def native_go(cmd, env):
        built = Path(env["GOPATH"]) / "bin" / "speediance-cli"
        built.parent.mkdir(parents=True, exist_ok=True)
        built.write_bytes(_FakeGo.BINARY)

    monkeypatch.setattr(lambda_package, "_run_go", native_go)

    with zipfile.ZipFile(_build(tmp_path, backend_copy)) as zf:
        assert zf.read("bin/speediance-cli") == _FakeGo.BINARY


@pytest.mark.parametrize(
    "zipped, unzipped, too_large",
    [
        (lambda_package.MAX_ZIPPED_BYTES, lambda_package.MAX_UNZIPPED_BYTES, False),
        (lambda_package.MAX_ZIPPED_BYTES + 1, 1024, True),
        (1024, lambda_package.MAX_UNZIPPED_BYTES + 1, True),
    ],
)
def test_package_exactly_at_a_lambda_limit_is_allowed_one_byte_over_is_not(
    tmp_path, zipped, unzipped, too_large
):
    # [A6]
    zip_path = tmp_path / "cadence-lambda.zip"
    with open(zip_path, "wb") as f:
        f.truncate(zipped)

    if too_large:
        with pytest.raises(lambda_package.PackageTooLargeError):
            lambda_package.check_package_size(zip_path, unzipped)
    else:
        lambda_package.check_package_size(zip_path, unzipped)
