"""The GitHub Actions workflows run the backend tests once per PR push and once per
main push, never release past a red test, skip draft PRs until they're marked ready,
and still run only for the files each one covers (docs-only changes run nothing)."""

import functools
import re

import pytest
import yaml

from tests.support.repo import REPO_ROOT

WORKFLOWS = REPO_ROOT / ".github" / "workflows"
PR_WORKFLOWS = ["python-tests.yml", "deploy.yml", "client-tests.yml", "terraform-checks.yml"]
DRAFT_GUARD = "!github.event.pull_request.draft"


@functools.cache
def _workflow(name):
    return yaml.safe_load((WORKFLOWS / name).read_text())


def _triggers(name):
    # YAML 1.1 reads the bare key `on` as True.
    workflow = _workflow(name)
    return workflow.get("on", workflow.get(True)) or {}


def _needs(job):
    needs = job.get("needs", [])
    return [needs] if isinstance(needs, str) else needs


def _pattern_matches(pattern, path):
    # GitHub's path filter globs: `**` crosses folders, `*` stays inside one.
    parts = [re.escape(part).replace(r"\*", "[^/]*") for part in pattern.split("**")]
    return re.fullmatch(".*".join(parts), path) is not None


def _runs_for(name, trigger, changed_file):
    # The last matching pattern wins; a leading `!` excludes.
    triggered = False
    for pattern in _triggers(name).get(trigger, {}).get("paths", []):
        if pattern.startswith("!"):
            if _pattern_matches(pattern[1:], changed_file):
                triggered = False
        elif _pattern_matches(pattern, changed_file):
            triggered = True
    return triggered


def test_backend_tests_run_once_per_push_and_gate_the_release_on_main():
    # PRs: python-tests.yml is the one pytest run; main: only the release runs it.
    python_tests = _triggers("python-tests.yml")
    assert "pull_request" in python_tests
    assert "workflow_call" in python_tests
    assert "push" not in python_tests

    jobs = _workflow("deploy.yml")["jobs"]
    assert jobs["tests"]["uses"] == "./.github/workflows/python-tests.yml"
    assert jobs["tests"]["if"] == "github.event_name == 'push'"
    # The release waits for passing tests; the preview never waits for skipped ones.
    assert set(_needs(jobs["apply"])) == {"tests", "build"}
    assert _needs(jobs["build"]) == []
    assert _needs(jobs["plan"]) == ["build"]


def test_draft_prs_run_nothing_until_marked_ready():
    for name in PR_WORKFLOWS:
        assert "ready_for_review" in _triggers(name)["pull_request"]["types"], name
        for job_name, job in _workflow(name)["jobs"].items():
            if _needs(job):
                continue  # a job after a skipped one is skipped too
            condition = str(job.get("if", ""))
            push_only = condition == "github.event_name == 'push'"
            assert DRAFT_GUARD in condition or push_only, f"{name}: {job_name}"


@pytest.mark.parametrize(
    ("changed_file", "expected"),
    [
        ("docs/pending-manual-checks.md", set()),
        ("AGENTS.md", set()),
        ("backend/README.md", {"python-tests.yml"}),  # unchanged: pytest covers backend/**
        ("backend/nightly.py", {"python-tests.yml", "deploy.yml"}),
        ("backend/prompts/plan_generation.md", {"python-tests.yml", "deploy.yml"}),
        ("tests/test_nightly.py", {"python-tests.yml"}),
        ("infra/main/main.tf", {"deploy.yml", "terraform-checks.yml"}),
        # test_alerts.py reads it.
        ("infra/main/alerts.tf", {"python-tests.yml", "deploy.yml", "terraform-checks.yml"}),
        ("src/state/data.ts", {"client-tests.yml"}),
        ("app/index.tsx", {"client-tests.yml"}),
        # Read by test_gitignore.py, test_cloud_setup.py and this file.
        (".gitignore", {"python-tests.yml"}),
        (".claude/hooks/cloud-setup.sh", {"python-tests.yml"}),
        (".github/workflows/client-tests.yml", {"python-tests.yml", "client-tests.yml"}),
    ],
)
def test_a_pr_runs_only_the_workflows_for_the_files_it_changes(changed_file, expected):
    actual = {name for name in PR_WORKFLOWS if _runs_for(name, "pull_request", changed_file)}
    assert actual == expected


@pytest.mark.parametrize("name", ["deploy.yml", "client-tests.yml", "terraform-checks.yml"])
def test_a_merge_runs_a_workflow_for_the_same_files_as_its_pr(name):
    # deploy.yml's push also runs for python-tests.yml, which only its release calls.
    extra = {".github/workflows/python-tests.yml"} if name == "deploy.yml" else set()
    push = _triggers(name)["push"]["paths"]
    assert [p for p in push if p not in extra] == _triggers(name)["pull_request"]["paths"]
