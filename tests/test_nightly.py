"""The nightly job runs locally from the CLI, with no AWS involved."""

import subprocess
import sys

from tests.support.repo import REPO_ROOT


def test_nightly_module_runs_from_cli():
    result = subprocess.run(
        [sys.executable, "-m", "backend.nightly"], cwd=REPO_ROOT, capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    assert "run_nightly" in result.stdout
