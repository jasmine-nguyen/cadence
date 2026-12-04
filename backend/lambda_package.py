"""Build the Lambda deployment zip: `python -m backend.lambda_package`.

A plain `pip install` on the Mac pulls macOS wheels (pydantic-core, jiter,
cryptography…) that crash on Lambda's linux/arm64. So third-party deps are
installed as manylinux aarch64 wheels for CPython 3.12. coros-mcp is pure
Python: it's built from the pin in `backend/requirements.txt` and installed
without its deps (the ones it needs are in `backend/lambda-requirements.txt`).

The zip holds `backend/` (source, prompts, migrations, *.yaml but never the
health-holding config.yaml) plus the deps at
the top level, and is checked against Lambda's 50 MB zipped (direct upload) and
250 MB unzipped limits. boto3 isn't bundled: the Lambda runtime ships it.

The zip also ships `bin/speediance-cli` (0755): the Speediance tool, written in Go,
cross-built for linux/arm64 from a pinned commit. Building the zip needs Go
(`brew install go`).
"""

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
DEFAULT_OUTPUT = BACKEND_DIR / "build" / "cadence-lambda.zip"
COROS_MCP_REQUIREMENT_PREFIX = "coros-mcp"
LAMBDA_PLATFORM = "manylinux2014_aarch64"
LAMBDA_PYTHON_VERSION = "3.12"
MAX_ZIPPED_BYTES = 50 * 1024 * 1024
MAX_UNZIPPED_BYTES = 250 * 1024 * 1024
ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
_SKIPPED_DIRS = {"__pycache__", "build", "package"}
_MB = 1024 * 1024

# Commit f8157ef94171: the version the Mac uses and CAD-32 tested by hand. Keep the two in step.
# The module path has no major-version suffix at this commit, so @latest would give the old v1.1.0.
SPEEDIANCE_CLI_PACKAGE = "github.com/stozo04/speediance-cli/cmd/speediance-cli"
SPEEDIANCE_CLI_VERSION = "v1.1.1-0.20260910174515-f8157ef94171"
SPEEDIANCE_CLI_ZIP_PATH = Path("bin") / "speediance-cli"


class PackageTooLargeError(Exception):
    """The package breaks a Lambda size limit."""


class GoMissingError(Exception):
    """Go isn't installed, so the Speediance tool can't be built."""


def _is_local_only(relative: Path) -> bool:
    return any(part.startswith(".") or part in _SKIPPED_DIRS for part in relative.parts)


def select_source_files(backend_dir: Path) -> list[Path]:
    """Backend files that ship, relative to `backend_dir`: an allow-list, never the whole folder."""
    backend_dir = Path(backend_dir)
    selected = set()
    for pattern in ("**/*.py", "prompts/**/*", "migrations/*.sql", "*.yaml"):
        for path in backend_dir.glob(pattern):
            relative = path.relative_to(backend_dir)
            if path.is_file() and not _is_local_only(relative):
                selected.add(relative)
    selected.discard(Path("lambda_package.py"))
    selected.discard(Path("config.yaml"))  # the goal settings hold health data, and nothing in the Lambda reads them
    return sorted(selected)


def pip_commands(
    requirements_path: Path, extras_path: Path, wheels_dir: Path, target_dir: Path
) -> list[list[str]]:
    """The pip calls: build coros-mcp's wheel, install it without deps, install the rest for Lambda."""
    lines = Path(requirements_path).read_text(encoding="utf-8").splitlines()
    coros_line = next(line.strip() for line in lines if line.startswith(COROS_MCP_REQUIREMENT_PREFIX))
    others = Path(wheels_dir) / "backend-requirements.txt"
    Path(wheels_dir).mkdir(parents=True, exist_ok=True)
    others.write_text(
        "".join(f"{line}\n" for line in lines if not line.startswith(COROS_MCP_REQUIREMENT_PREFIX)),
        encoding="utf-8",
    )
    pip = [sys.executable, "-m", "pip"]
    return [
        [*pip, "wheel", "--no-deps", "-w", str(wheels_dir), coros_line],
        [*pip, "install", "--no-deps", "--no-index", "--find-links", str(wheels_dir),
         COROS_MCP_REQUIREMENT_PREFIX, "-t", str(target_dir)],
        [*pip, "install", "-r", str(others), "-r", str(extras_path),
         "--platform", LAMBDA_PLATFORM, "--only-binary=:all:",
         "--python-version", LAMBDA_PYTHON_VERSION, "--implementation", "cp",
         "-t", str(target_dir)],
    ]


def write_deterministic_zip(root_dir: Path, zip_path: Path) -> int:
    """Zip `root_dir` with sorted entries, a fixed timestamp and normalised modes.

    Returns the total unzipped bytes. Identical output requires pip to resolve the
    same dependency versions; only direct deps are pinned, so a new transitive
    release changes the hash.
    """
    root_dir = Path(root_dir)
    files = sorted(
        p for p in root_dir.rglob("*")
        if p.is_file() and "__pycache__" not in p.relative_to(root_dir).parts and p.suffix != ".pyc"
    )
    total = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            info = zipfile.ZipInfo(path.relative_to(root_dir).as_posix(), date_time=ZIP_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3  # Unix, so Lambda honours external_attr
            mode = 0o755 if path.stat().st_mode & 0o111 else 0o644
            info.external_attr = (0o100000 | mode) << 16
            data = path.read_bytes()
            total += len(data)
            zf.writestr(info, data)
    return total


def check_package_size(
    zip_path: Path,
    unzipped_bytes: int,
    max_zipped: int = MAX_ZIPPED_BYTES,
    max_unzipped: int = MAX_UNZIPPED_BYTES,
) -> None:
    """Raise PackageTooLargeError if the package breaks either Lambda limit."""
    zipped = os.path.getsize(zip_path)
    if zipped > max_zipped:
        raise PackageTooLargeError(
            f"Zip is {zipped / _MB:.1f} MB, over Lambda's {max_zipped // _MB} MB direct-upload "
            "limit. Upload it via S3 or move dependencies into a Lambda layer."
        )
    if unzipped_bytes > max_unzipped:
        raise PackageTooLargeError(
            f"Package is {unzipped_bytes / _MB:.1f} MB unzipped, over Lambda's "
            f"{max_unzipped // _MB} MB limit. Move dependencies into a Lambda layer or trim them."
        )


def go_build_command(go_dir: Path) -> tuple[list[str], dict[str, str]]:
    """The `go install` call and its env: the pinned Speediance tool for linux/arm64, all Go files under `go_dir`."""
    go_dir = Path(go_dir)
    env = {k: v for k, v in os.environ.items() if k != "GOBIN"}  # a cross-compiled go install refuses GOBIN
    env["GOENV"] = "off"  # ignore `go env -w` settings (e.g. a saved GOBIN) on the Mac
    env.update(
        GOOS="linux", GOARCH="arm64", CGO_ENABLED="0",
        GOPATH=str(go_dir), GOCACHE=str(go_dir / "cache"), GOMODCACHE=str(go_dir / "mod"),
    )
    cmd = [
        "go", "install", "-trimpath", "-modcacherw", "-ldflags=-s -w -buildid=",
        f"{SPEEDIANCE_CLI_PACKAGE}@{SPEEDIANCE_CLI_VERSION}",
    ]
    return cmd, env


def go_built_binary(go_dir: Path) -> Path:
    """Where `go install` writes the tool: $GOPATH/bin/linux_arm64/ when cross-compiling, $GOPATH/bin/ on a
    linux/arm64 host (Lambda's build image), where it's a native build."""
    native = platform.system() == "Linux" and platform.machine() in ("aarch64", "arm64")
    return Path(go_dir) / "bin" / ("" if native else "linux_arm64") / "speediance-cli"


def _run_pip(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def _run_go(cmd: list[str], env: dict[str, str]) -> None:
    subprocess.run(cmd, env=env, check=True)


def _add_speediance_cli(staging: Path, go_dir: Path, run_go) -> None:
    cmd, env = go_build_command(go_dir)
    try:
        run_go(cmd, env)
    except FileNotFoundError as err:
        raise GoMissingError("Go isn't installed (brew install go)") from err
    destination = staging / SPEEDIANCE_CLI_ZIP_PATH
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(go_built_binary(go_dir), destination)
    os.chmod(destination, 0o755)


def _build(output: Path, backend_dir: Path, run_pip, run_go=None) -> tuple[Path, int]:
    output = Path(output)
    backend_dir = Path(backend_dir)
    with tempfile.TemporaryDirectory() as tmp:
        wheels = Path(tmp) / "wheels"
        staging = Path(tmp) / "staging"
        staging.mkdir()
        for cmd in pip_commands(
            backend_dir / "requirements.txt", backend_dir / "lambda-requirements.txt", wheels, staging
        ):
            run_pip(cmd)
        # pip -t writes console scripts with the Mac's Python in their shebang: useless on Lambda.
        shutil.rmtree(staging / "bin", ignore_errors=True)
        _add_speediance_cli(staging, Path(tmp) / "go", run_go or _run_go)  # looked up now, so tests can fake it
        for relative in select_source_files(backend_dir):
            destination = staging / "backend" / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backend_dir / relative, destination)
        output.parent.mkdir(parents=True, exist_ok=True)
        unzipped = write_deterministic_zip(staging, output)
    check_package_size(output, unzipped)
    return output, unzipped


def build_package(
    output: Path = DEFAULT_OUTPUT, backend_dir: Path = BACKEND_DIR, run_pip=_run_pip, run_go=None
) -> Path:
    """Build the Lambda zip at `output` and return its path."""
    return _build(output, backend_dir, run_pip, run_go)[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the Cadence Lambda deployment zip.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    try:
        path, unzipped = _build(args.output, BACKEND_DIR, _run_pip)
    except (PackageTooLargeError, GoMissingError, subprocess.CalledProcessError) as err:
        print(f"Lambda package failed: {err}", file=sys.stderr)
        return 1
    print(f"Built {path} ({path.stat().st_size / _MB:.1f} MB zipped, {unzipped / _MB:.1f} MB unzipped)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
