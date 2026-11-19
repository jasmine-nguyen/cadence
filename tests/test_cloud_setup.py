"""The cloud start-up hook (.claude/hooks/cloud-setup.sh) installs the backend's
test tools into the build's .venv, and skips the install when nothing changed."""

import os
import shutil
import subprocess
from pathlib import Path

from tests.support.repo import REPO_ROOT

HOOK = REPO_ROOT / ".claude" / "hooks" / "cloud-setup.sh"

# Stands in for the venv's pip (a system boundary: it would download packages).
FAKE_PIP = """#!/bin/bash
echo "$@" >> "$(dirname "$0")/../pip-calls.log"
"""


def _project_copy(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    for folder in ("", "backend"):
        (project / folder).mkdir(parents=True, exist_ok=True)
        for requirements in (REPO_ROOT / folder).glob("requirements*.txt"):
            shutil.copy(requirements, project / folder / requirements.name)
    shutil.copy(REPO_ROOT / "package-lock.json", project / "package-lock.json")
    # node_modules is already up to date, so the hook leaves npm alone.
    (project / "node_modules").mkdir()
    stamp = subprocess.run(
        ["git", "hash-object", "--stdin"], input=(project / "package-lock.json").read_bytes(),
        check=True, capture_output=True,
    ).stdout
    (project / "node_modules" / ".deps-stamp").write_bytes(stamp)

    bin_dir = project / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    for name, script in (("python", "#!/bin/bash\n"), ("pip", FAKE_PIP)):
        (bin_dir / name).write_text(script)
        (bin_dir / name).chmod(0o755)
    return project


def _run_hook(project: Path) -> None:
    env = {**os.environ, "CLAUDE_CODE_REMOTE": "true", "CLAUDE_PROJECT_DIR": str(project)}
    result = subprocess.run(["bash", str(HOOK)], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def _pip_calls(project: Path) -> list[list[str]]:
    log = project / ".venv" / "pip-calls.log"
    return [line.split() for line in log.read_text().splitlines()] if log.exists() else []


def _installed_requirement_files(call: list[str]) -> list[str]:
    return [call[i + 1] for i, arg in enumerate(call[:-1]) if arg == "-r"]


def test_cloud_setup_installs_backend_and_test_tools_once(tmp_path):
    project = _project_copy(tmp_path)

    _run_hook(project)

    files = [name for call in _pip_calls(project) for name in _installed_requirement_files(call)]
    assert "backend/requirements.txt" in files, f"backend libraries not installed; pip got {files}"
    lines = [line.strip() for name in files for line in (project / name).read_text().splitlines()]
    assert any(line.startswith("pytest==") for line in lines), f"no pinned pytest in {files}"
    assert any(line.startswith("pytest-cov==") for line in lines), f"no pinned pytest-cov in {files}"

    calls_after_first_run = len(_pip_calls(project))
    _run_hook(project)
    assert len(_pip_calls(project)) == calls_after_first_run, "second run reinstalled unchanged requirements"


def test_cloud_setup_reinstalls_when_a_backend_requirements_file_changes(tmp_path):
    # [A1] The install stamp must cover the backend files, or a new pin is never installed.
    project = _project_copy(tmp_path)
    _run_hook(project)

    for changed in ("backend/requirements.txt", "backend/requirements-dev.txt"):
        calls_before = len(_pip_calls(project))
        with (project / changed).open("a") as requirements:
            requirements.write("\n# bumped\n")
        _run_hook(project)
        assert len(_pip_calls(project)) == calls_before + 1, f"changing {changed} didn't reinstall"
