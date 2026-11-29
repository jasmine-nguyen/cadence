""".gitignore keeps secrets, tokens, Jas's data and Terraform state out of git, while the
Terraform lock files and the .env example stay committable."""

import subprocess

from tests.support.repo import REPO_ROOT

MUST_BE_IGNORED = [
    # Credentials
    ".env",
    ".env.local",
    "backend/.env",
    "backend/.env.dev",
    "creds.json",
    "backend/creds.json",
    "api-creds.json",  # the cadence/api setup step writes it next to creds.json
    # COROS / Speediance token caches
    ".cache/coros/token.json",
    "backend/.tokens/coros.json",
    "backend/cache/token_coros.json",
    # Local database (holds cycle data)
    "backend/.data/cadence.db",
    "backend/.data/cadence.db-wal",
    # Goal settings (age, health conditions)
    "backend/config.yaml",
    # Terraform state and variables (state can hold secret values)
    "infra/main/terraform.tfstate",
    "infra/main/terraform.tfstate.backup",
    "infra/main/nested/terraform.tfstate",
    "infra/main/prod.tfvars",
    "infra/main/terraform.tfvars.json",
]

MUST_BE_COMMITTABLE = [
    ".env.example",
    "backend/config.example.yaml",
    "infra/main/.terraform.lock.hcl",
    "infra/bootstrap/.terraform.lock.hcl",
]


def _is_ignored(path: str) -> bool:
    # --no-index: judge by the ignore rules alone, whether or not the path is tracked.
    result = subprocess.run(["git", "check-ignore", "--quiet", "--no-index", path], cwd=REPO_ROOT)
    assert result.returncode in (0, 1), f"git check-ignore errored on {path}"
    return result.returncode == 0


def test_gitignore_keeps_secrets_and_state_out_but_commits_lock_files_and_env_example():
    not_ignored = [p for p in MUST_BE_IGNORED if not _is_ignored(p)]
    wrongly_ignored = [p for p in MUST_BE_COMMITTABLE if _is_ignored(p)]

    assert not_ignored == [], f"these should be ignored: {not_ignored}"
    assert wrongly_ignored == [], f"these should be committable: {wrongly_ignored}"
