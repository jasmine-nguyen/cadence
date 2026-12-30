"""A pretend coach provider: no network, records every neutral request it's sent.

It answers as a provider's file does (`send(request)` → `(status, text, usage, error_type)`), so the shared
asking-the-coach code (`backend/coach_calls.py`) can be tested without Claude. `register_fake_provider` adds it to
`backend.workout_planners.PROVIDERS` as `fake`, so the task table can point a task at it.
"""

import sys

from backend import workout_planners

FAKE_KEY_NAME = "FAKE_API_KEY"
FAKE_USAGE = {"input_tokens": 120, "output_tokens": 45}


class FakeProvider:
    """Answers each call with the next of `replies` (`(status, text)`, the last one repeats; status None means the
    text is ready), or raises `error` on every call. `requests` holds every request sent."""

    def __init__(self, replies=((None, "{}"),), error=None, model="fake-model"):
        self.replies = list(replies)
        self.error = error
        self.model = model
        self.requests = []

    def send(self, request: dict):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        status, text = self.replies[min(len(self.requests), len(self.replies)) - 1]
        return status, text, dict(FAKE_USAGE), status


_registered = None


def make_provider(model, api_key, client=None):
    """`load_provider`'s hook: the registered FakeProvider, told its model."""
    _registered.model = model
    return _registered


def register_fake_provider(monkeypatch, provider: FakeProvider) -> FakeProvider:
    """List `provider` as the `fake` provider (key `FAKE_API_KEY`) for this test only."""
    monkeypatch.setitem(workout_planners.PROVIDERS, "fake", (__name__, FAKE_KEY_NAME))
    monkeypatch.setattr(sys.modules[__name__], "_registered", provider)
    return provider
