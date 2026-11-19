"""The build's checks (the ```checks``` block in AGENTS.md) run the backend tests
with a Python that has the test tools installed."""

import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BUILD_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"


def _build_check_commands() -> list[str]:
    # Read the block the same way the build does, with the build's own reader.
    output = subprocess.run(
        [str(BUILD_PYTHON), "-c", "import build_graph, json; print(json.dumps(build_graph.check_commands()))"],
        cwd=REPO_ROOT, check=True, capture_output=True, text=True,
    ).stdout
    return json.loads(output)


def test_build_checks_run_backend_tests_with_a_python_that_has_pytest():
    pytest_checks = [command for command in _build_check_commands() if "pytest" in command]
    assert pytest_checks, "the build's checks don't run the backend tests"

    for command in pytest_checks:
        # --version proves the check's Python can run pytest without re-running this suite.
        result = subprocess.run(
            f"{command} --version", shell=True, cwd=REPO_ROOT, capture_output=True, text=True,
        )
        assert result.returncode == 0, f"{command!r} can't run pytest:\n{result.stdout}{result.stderr}"
        assert "pytest" in (result.stdout + result.stderr)
