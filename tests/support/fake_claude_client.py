"""A pretend anthropic client for planner tests: no network, records every request."""

import json
import re
import sys
import types
from types import SimpleNamespace

import pytest

from backend import secrets
from backend.workout_planners import claude
from tests.support.core_rows import save_adjustment


@pytest.fixture
def env_claude_key(tmp_path, monkeypatch):
    """An empty `CLAUDE_API_KEY=` in .env and `sk-from-env` in the environment."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("CLAUDE_API_KEY=\n")
    monkeypatch.setenv("CLAUDE_API_KEY", "sk-from-env")
    secrets.clear_cache()

_THINKING_THEN_TEXT = object()


def install_fake_anthropic(monkeypatch) -> list[dict]:
    """Put a pretend `anthropic` module in sys.modules. Returns the list that collects each
    `Anthropic(**kwargs)`; the client it builds fails every call with RuntimeError."""
    made = []

    def _fail(**kwargs):
        raise RuntimeError("fake anthropic client")

    fake = types.ModuleType("anthropic")
    fake.Anthropic = lambda **kwargs: made.append(kwargs) or SimpleNamespace(
        beta=SimpleNamespace(messages=SimpleNamespace(create=_fail)))
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    return made


def route_real_anthropic(monkeypatch, transport):
    """Make the real SDK's `anthropic.Anthropic` send every request to `transport(request)` instead of the
    network. Skips the test without anthropic or httpx2; returns httpx2 for building replies and errors."""
    anthropic = pytest.importorskip("anthropic")
    httpx2 = pytest.importorskip("httpx2")
    real = anthropic.Anthropic
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: real(
        http_client=httpx2.Client(transport=httpx2.MockTransport(transport)), **kwargs))
    return httpx2


def tagged_block(text: str, tag: str) -> str:
    """The text inside the <tag>...</tag> block of a request message."""
    return re.search(rf"<{tag}>(.*?)</{tag}>", text, re.S).group(1)


def sent_strength_request(call: dict) -> dict:
    """The strength request a recorded call sent (its <strength_request> block)."""
    return json.loads(tagged_block(call["messages"][0]["content"], "strength_request"))


def use_claude_client(monkeypatch, client) -> None:
    """Every Claude call built from a key gets `client` instead of a real one."""
    monkeypatch.setattr(claude, "make_client", lambda api_key: client)


def text_block(text):
    return SimpleNamespace(type="text", text=text)


class FakeClient:
    """Pretend anthropic client: records `beta.messages.create(**kwargs)`.

    Replies with a thinking block then `text`, or with `content` exactly as given. `texts` gives one reply
    text per call instead (the last one repeats), and `stop_reasons` one stop reason per call likewise. A subclass
    can pick each reply's text from its request by overriding `_text_for`."""

    def __init__(self, text=None, stop_reason="end_turn", error=None, content=_THINKING_THEN_TEXT, texts=None,
                 stop_reasons=None):
        self.text = text
        self.texts = list(texts) if texts else None
        self.stop_reason = stop_reason
        self.stop_reasons = list(stop_reasons) if stop_reasons else None
        self.error = error
        self.content = content
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))
        self.messages = SimpleNamespace(create=self._unexpected)

    def _unexpected(self, **kwargs):
        raise AssertionError("expected client.beta.messages.create (server-side fallbacks)")

    def _text_for(self, kwargs):
        return self.texts[min(len(self.calls), len(self.texts)) - 1] if self.texts else self.text

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        text = self._text_for(kwargs)
        stop_reason = (self.stop_reasons[min(len(self.calls), len(self.stop_reasons)) - 1] if self.stop_reasons
                       else self.stop_reason)
        content = self.content
        if content is _THINKING_THEN_TEXT:
            content = [SimpleNamespace(type="thinking", thinking="considering HRV", signature="sig")]
            if text is not None:
                content.append(text_block(text))
        return SimpleNamespace(
            id="msg_test", type="message", role="assistant", model="claude-opus-5-5", stop_reason=stop_reason,
            content=content, usage=SimpleNamespace(input_tokens=4200, output_tokens=1900),
        )


class RunsDuringCall(FakeClient):
    """The coach takes minutes to answer; `during()` (her edit in the app, another job) runs meanwhile."""

    def __init__(self, during, text):
        super().__init__(text=text)
        self._during = during

    def _create(self, **kwargs):
        self._during()
        return super()._create(**kwargs)


class SavesAdjustmentDuringCall(RunsDuringCall):
    """Another job saves an adjustment (`source`, at `created_at`) while the coach answers."""

    def __init__(self, database, user_id, plan_id, source, created_at, text):
        super().__init__(lambda: save_adjustment(database, user_id, plan_id, source, created_at), text)
