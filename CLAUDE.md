@AGENTS.md

# Setup

Create the root venv once (in a worktree too: each needs its own), and install again whenever a `requirements*.txt` changes: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r backend/requirements.txt -r backend/requirements-dev.txt`. Then use `.venv/bin/python` for the build graph and the backend tests. Each worktree also needs `npm ci` (again whenever `package-lock.json` changes) for the app checks. If its `node_modules` is a link to the main checkout's (herdr worktrees), remove the link first with `rm node_modules` (never `rm -rf node_modules/`): `npm ci` through the link empties the main checkout's packages. Cloud sessions do this automatically (`.claude/hooks/cloud-setup.sh`).

# Architecture

- **Expo app** in `app/` (screens; Expo Router owns this folder) and `src/` (components, state, theme).
- **Python nightly job** in `backend/`. `run_nightly()` in `backend/nightly.py` runs locally with no AWS; `handler.py` is the only Lambda-aware file (nightly `handler` and the app server's `api_handler`, which serves `backend/app_api.py` behind a Cognito login). `backend/requirements.txt` is separate from the root `requirements.txt` (build-graph tooling).
- **Terraform** in `infra/bootstrap/` (S3 state bucket, run once) and `infra/main/` (Lambda, Scheduler, IAM, secret, logs).
- **Data and secrets:** Turso (SQLite locally); AWS Secrets Manager (`.env` locally).

Full decisions, gotchas and layout: see `AGENTS.md`.

# Pull requests

Write every PR description with `.github/pull_request_template.md`: Problem, Task,
Solution, Evidence and Merge danger, plus Manual checks and Follow-ups when there
are any. This applies to every agent, including when using the `pr` skill.
