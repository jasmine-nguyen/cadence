"""The GitHub workflows gate releases on the backend tests: the release's build waits for
them, and a run that collects no tests fails instead of passing."""

import os
import subprocess
import sys
from pathlib import Path

import yaml

from tests.support.repo import REPO_ROOT

WORKFLOWS = REPO_ROOT / ".github" / "workflows"
TESTS_WORKFLOW = "./.github/workflows/python-tests.yml"


def _workflow(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text())


def _triggers(workflow: dict) -> dict:
    # PyYAML reads the bare `on:` key as the boolean True.
    return workflow.get("on", workflow.get(True)) or {}


def _needs(job: dict) -> list[str]:
    needs = job.get("needs", [])
    return [needs] if isinstance(needs, str) else list(needs)


def test_release_build_waits_for_the_backend_tests_without_an_aws_login():
    release = _workflow("deploy.yml")
    jobs = release["jobs"]

    test_jobs = [name for name, job in jobs.items() if job.get("uses") == TESTS_WORKFLOW]
    assert test_jobs, "the release runs no backend tests"
    assert any(name in _needs(jobs["build"]) for name in test_jobs), (
        "the Lambda zip is built without waiting for the backend tests"
    )
    for name in test_jobs:
        assert "id-token" not in (jobs[name].get("permissions") or {}), (
            "the backend tests must never get an AWS login"
        )

    assert "workflow_call" in _triggers(_workflow("python-tests.yml")), (
        "python-tests.yml can't be called by the release"
    )


def test_backend_test_step_fails_when_no_tests_are_collected(tmp_path: Path):
    steps = _workflow("python-tests.yml")["jobs"]["pytest"]["steps"]
    run_tests = next(step for step in steps if "pytest" in step.get("run", ""))

    # An empty project: pytest collects nothing and exits 5.
    (tmp_path / "pytest.ini").write_text("[pytest]\ntestpaths = tests\n")
    (tmp_path / "tests").mkdir()
    venv_bin = str(Path(sys.executable).parent)
    env = {**os.environ, "PATH": f"{venv_bin}{os.pathsep}{os.environ.get('PATH', '')}"}

    result = subprocess.run(
        ["bash", "-e", "-c", run_tests["run"]],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )

    assert result.returncode != 0, "a run with zero collected tests passed"
