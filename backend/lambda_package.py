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
"""

import argparse
import os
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


class PackageTooLargeError(Exception):
    """The package breaks a Lambda size limit."""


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


def _run_pip(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def _build(output: Path, backend_dir: Path, run_pip) -> tuple[Path, int]:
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
        for relative in select_source_files(backend_dir):
            destination = staging / "backend" / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backend_dir / relative, destination)
        output.parent.mkdir(parents=True, exist_ok=True)
        unzipped = write_deterministic_zip(staging, output)
    check_package_size(output, unzipped)
    return output, unzipped


def build_package(output: Path = DEFAULT_OUTPUT, backend_dir: Path = BACKEND_DIR, run_pip=_run_pip) -> Path:
    """Build the Lambda zip at `output` and return its path."""
    return _build(output, backend_dir, run_pip)[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the Cadence Lambda deployment zip.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    try:
        path, unzipped = _build(args.output, BACKEND_DIR, _run_pip)
    except (PackageTooLargeError, subprocess.CalledProcessError) as err:
        print(f"Lambda package failed: {err}", file=sys.stderr)
        return 1
    print(f"Built {path} ({path.stat().st_size / _MB:.1f} MB zipped, {unzipped / _MB:.1f} MB unzipped)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
