"""The GitHub Actions workflows run the backend tests once per PR push and once per
main push, never release past a red test, skip draft PRs until they're marked ready,
and still run only for the files each one covers (docs-only changes run nothing)."""

import re

import yaml

from tests.support.repo import REPO_ROOT

WORKFLOWS = REPO_ROOT / ".github" / "workflows"

PR_EVENT_TYPES = {"opened", "synchronize", "reopened", "ready_for_review"}
DRAFT_GUARD = "!github.event.pull_request.draft"

DEPLOY_PATHS = [
    "infra/**",
    "backend/**",
    ".github/workflows/deploy.yml",
    ".github/workflows/python-tests.yml",
    "!**/*.md",
    "backend/prompts/**",
]
CLIENT_PATHS = [
    "src/**",
    "app/**",
    "package.json",
    "package-lock.json",
    "tsconfig.json",
    "jest.config.js",
    "babel.config.js",
    "app.json",
    "metro.config.js",
    ".github/workflows/client-tests.yml",
]
TERRAFORM_PATHS = ["infra/**", ".github/workflows/terraform-checks.yml"]

# Each workflow's path filters, by trigger. None: the workflow has no such trigger.
EXPECTED_PATHS = {
    "python-tests.yml": {
        "pull_request": [
            "backend/**",
            "tests/**",
            "pytest.ini",
            ".gitignore",
            ".claude/hooks/**",
            ".github/workflows/python-tests.yml",
            "infra/main/alerts.tf",  # test_alerts.py reads it
            # test_ci_workflows.py reads these.
            ".github/workflows/deploy.yml",
            ".github/workflows/client-tests.yml",
            ".github/workflows/terraform-checks.yml",
            ".github/workflows/testflight.yml",
        ],
        "push": None,
    },
    "deploy.yml": {"pull_request": DEPLOY_PATHS, "push": DEPLOY_PATHS},
    "client-tests.yml": {"pull_request": CLIENT_PATHS, "push": CLIENT_PATHS},
    "terraform-checks.yml": {"pull_request": TERRAFORM_PATHS, "push": TERRAFORM_PATHS},
}


def _workflow(name):
    return yaml.safe_load((WORKFLOWS / name).read_text())


def _triggers(workflow):
    # YAML 1.1 reads the bare key `on` as True.
    return workflow.get("on", workflow.get(True)) or {}


def _condition(job):
    return str(job.get("if", ""))


def test_backend_tests_run_once_per_push_and_gate_the_release_on_main():
    python_tests = _triggers(_workflow("python-tests.yml"))
    deploy_jobs = _workflow("deploy.yml")["jobs"]

    # PRs: python-tests.yml is the one visible pytest check; main: only the release runs it.
    assert "pull_request" in python_tests
    assert "workflow_call" in python_tests
    assert "push" not in python_tests

    tests_if = _condition(deploy_jobs["tests"])
    assert "github.event_name == 'push'" in tests_if
    assert "pull_request" not in tests_if

    # On main the build (and so the release) waits for passing tests.
    build_if = _condition(deploy_jobs["build"])
    assert deploy_jobs["build"]["needs"] in ("tests", ["tests"])
    assert "github.event_name == 'push' && needs.tests.result == 'success'" in build_if
    assert "!cancelled()" in build_if
    assert deploy_jobs["apply"]["needs"] in ("build", ["build"])

    # On a PR the preview still runs although its backend-tests ancestor was skipped.
    plan_if = _condition(deploy_jobs["plan"])
    assert "!cancelled()" in plan_if
    assert "needs.build.result == 'success'" in plan_if


def test_draft_prs_run_nothing_until_ready_and_path_filters_are_kept():
    for name, expected in EXPECTED_PATHS.items():
        workflow = _workflow(name)
        triggers = _triggers(workflow)

        pull_request = triggers["pull_request"]
        assert PR_EVENT_TYPES <= set(pull_request.get("types", [])), name

        for job_name, job in workflow["jobs"].items():
            condition = _condition(job)
            push_only = "github.event_name == 'push'" in condition and "pull_request" not in condition
            assert DRAFT_GUARD in condition or push_only, f"{name}: {job_name}"

        for trigger, paths in expected.items():
            if paths is None:
                assert trigger not in triggers, f"{name}: {trigger}"
                continue
            actual = triggers[trigger]["paths"]
            assert sorted(actual) == sorted(paths), f"{name}: {trigger}"
            if "!**/*.md" in actual:
                # The prompts are re-included after the docs exclusion: order matters.
                assert actual.index("!**/*.md") < actual.index("backend/prompts/**"), name


def _pattern_matches(pattern, path):
    # GitHub's path filter globs: `**` crosses folders, `*` stays inside one.
    parts = [re.escape(part).replace(r"\*", "[^/]*") for part in pattern.split("**")]
    return re.fullmatch(".*".join(parts), path) is not None


def _paths_trigger(paths, changed_file):
    # The last matching pattern wins; a leading `!` excludes.
    triggered = False
    for pattern in paths:
        if pattern.startswith("!"):
            if _pattern_matches(pattern[1:], changed_file):
                triggered = False
        elif _pattern_matches(pattern, changed_file):
            triggered = True
    return triggered


def test_a_pr_changing_only_a_file_the_backend_tests_read_still_runs_them():
    # [A1] On a PR, python-tests.yml is now the only pytest run, so it must start for
    # every file a test reads, not just backend/ and tests/.
    pr_paths = _triggers(_workflow("python-tests.yml"))["pull_request"]["paths"]
    read_by_tests = [
        "backend/nightly.py",
        "tests/test_nightly.py",
        "pytest.ini",
        ".gitignore",  # test_gitignore.py
        ".claude/hooks/cloud-setup.sh",  # test_cloud_setup.py
        ".github/workflows/deploy.yml",  # test_ci_workflows.py
        "infra/main/alerts.tf",  # test_alerts.py
    ]
    missed = [path for path in read_by_tests if not _paths_trigger(pr_paths, path)]
    assert missed == []
