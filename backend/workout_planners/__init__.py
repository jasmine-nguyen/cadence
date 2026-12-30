"""The coach's AI providers (one module per provider) and which one answers each task.

A provider's module has `make_provider(model, api_key, client=None)`, whose result's `send(request)` sends one neutral
request (`backend/coach_calls.py`) and returns `(status, text, usage, error_type)`. Modules load only when a task uses
them, so their SDKs never slow a start that asks no coach. Stdlib only here.
"""

import importlib

# Provider name → (its module, the secret key holding its API key).
PROVIDERS = {
    "claude": ("backend.workout_planners.claude", "CLAUDE_API_KEY"),
}

# Which provider and model answer each task: change one line to move that task.
COACH_TASKS = {
    "new_plan": ("claude", "claude-opus-5-5"),
    "nightly_review": ("claude", "claude-opus-5-5"),
    "check_in": ("claude", "claude-opus-5-5"),
    "pace_change": ("claude", "claude-opus-5-5"),
    "strength_workout": ("claude", "claude-opus-5-5"),
}


class MissingProviderKey(Exception):
    """A task's provider has no API key. Carries the key's name only."""

    def __init__(self, key: str):
        super().__init__(key)
        self.key = key


def provider_key(name: str) -> str:
    """The secret key holding provider `name`'s API key."""
    if name not in PROVIDERS:
        raise ValueError(f"unknown coach provider: {name}")
    return PROVIDERS[name][1]


def task_keys(*tasks: str, choice: tuple[str, str] | None = None) -> tuple[str, ...]:
    """The API keys `tasks` need (`choice`, a (provider, model) override, in place of the table), for `fill_from_env`."""
    names = [choice[0] if choice else COACH_TASKS[task][0] for task in tasks]
    return tuple(dict.fromkeys(provider_key(name) for name in names))


def load_provider(name: str, model: str, creds: dict, client=None):
    """Provider `name` for `model`, its module imported now. `client` (tests) stands in for its SDK client; without
    one, a missing or empty key raises MissingProviderKey."""
    key = provider_key(name)
    if client is None and not creds.get(key):
        raise MissingProviderKey(key)
    return importlib.import_module(PROVIDERS[name][0]).make_provider(model, creds.get(key), client)
