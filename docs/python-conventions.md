# Python conventions

How Python in `backend/` and `tests/` is named. Code outlives its card, so every name describes behaviour a reader can see without the board.

## Modules

Name a module with a noun phrase for what it owns, so the name alone says what's inside:

- `plan_generation.py` (a new plan), `coros_client.py` (talks to COROS), `secrets.py` (loads credentials).
- A bare verb (`suggest.py`, `run.py`) or a catch-all (`utils.py`, `helpers.py`) names no owner: pick the thing it produces or wraps instead.

Functions are verb phrases (`get_secrets`, `plan_dates`), constants are `UPPER_SNAKE`, module-private names start with `_`.

## Card IDs

Card IDs (`CAD-44`) belong in branch names, commit messages and PR titles. File names, module names, test names, docstrings and doc headings describe behaviour. `git log` and `git blame` link code back to its card.

One exception: a comment may name the card that will finish pending work, e.g. `# CAD-81 sets this on the Lambda`.

## Tests

- One file per module under test, and only one: `tests/test_<module>.py`, e.g. `tests/test_secrets.py` for `backend/secrets.py`. A module in a package takes what it is: `test_claude_planner.py` for `workout_planners/claude.py`.
- Acceptance, edge-case and adversarial tests all go in that one file. Never add a second file for the same module (`_qa`, `_adversarial`, `_edge_cases`, `_acceptance`).
- A test lives with the function it calls: a `generate_plan` test goes in `test_plan_generation.py` even when it checks the Claude request.
- Fakes and sample data used by more than one file live in `tests/support/`.
- Database tests take `backend_db` (the fake Turso, as in production). `both_backends_db` runs a test twice, so it's for the connection tests in `test_db.py` only: nothing past `backend/db.py` knows which back end it has.
- Never write a real migration's number in a test: name it without the number through `tests/support/migrations.py` (made-up migrations in the runner's own tests keep theirs).
- Extend an existing test before adding one. Add a parametrized case only when it would fail for a break no other case catches: one case on each side of a limit, not several.
- Test names say what happens and when: `test_local_mode_returns_env_file_credentials_without_aws`.

## Environment variables and secret keys

`UPPER_SNAKE`, service first, so related keys sort together and anyone can tell which service a key is for:

- **An outside service's credentials:** `<SERVICE>_<THING>`, e.g. `COROS_EMAIL`, `CLAUDE_API_KEY`, `TURSO_AUTH_TOKEN`, `SPEEDIANCE_REGION`.
- **Cadence's own settings:** `CADENCE_<SERVICE>_<THING>`, e.g. `CADENCE_AWS_PARAMETER_KEYS` (which keys a Lambda reads from Parameter Store). `CADENCE_` marks it as ours. Leave bare `AWS_` names to AWS: its SDK reads them and Lambda reserves some.
- Claude's key is `CLAUDE_API_KEY`. `ANTHROPIC_API_KEY` in the environment switches the build's agents to per-token billing.

Every key is listed in `.env.example` with an empty value. The AWS secret uses the same key names.
