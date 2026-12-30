"""The coach's provider list and task table (`backend/workout_planners/__init__.py`): one line moves one task to
another provider or model, and the other tasks stay where they are."""

import json

import pytest

from backend import coach_calls, workout_planners
from backend.workout_planners import claude
from tests.support.coach_tasks import TASK_ASKS
from tests.support.fake_claude_client import FakeClient, use_claude_client
from tests.support.fake_coach_provider import FAKE_KEY_NAME, FakeProvider, register_fake_provider
from tests.support.plan_goals import sample_goal
from tests.support.plan_replies import sample_adjustment, sample_plan, sample_situation


def test_changing_one_task_line_moves_only_that_task_and_its_missing_key_fails_only_it(monkeypatch):
    # Every task starts on Claude Opus 5.5.
    assert set(workout_planners.COACH_TASKS) == {"new_plan", "nightly_review", "check_in", "pace_change",
                                                 "strength_workout"}
    assert set(workout_planners.COACH_TASKS.values()) == {("claude", "claude-opus-5-5")}

    fake = register_fake_provider(monkeypatch, FakeProvider(replies=[(None, json.dumps(sample_plan()))]))
    claude_client = FakeClient(text=json.dumps(sample_adjustment(no_change=True)))
    use_claude_client(monkeypatch, claude_client)
    monkeypatch.setitem(workout_planners.COACH_TASKS, "new_plan", ("fake", "fake-model-2"))  # the one line

    def ask_both(creds):
        plan = coach_calls.ask_coach(creds, lambda planner: planner.generate_plan(sample_goal()))
        night = coach_calls.ask_coach(creds, lambda planner: planner.adjust_plan(sample_situation()))
        return plan, night

    plan, night = ask_both({"CLAUDE_API_KEY": "sk-claude", FAKE_KEY_NAME: "fake-key"})

    assert plan["ok"] is True and (plan["provider"], plan["model"]) == ("fake", "fake-model-2")
    assert len(fake.requests) == 1 and fake.model == "fake-model-2"
    assert night["ok"] is True and (night["provider"], night["model"]) == ("claude", "claude-opus-5-5")
    assert [call["model"] for call in claude_client.calls] == ["claude-opus-5-5"]  # only the nightly review

    # Without the fake provider's key, only the task on it fails; Claude's tasks still run.
    plan, night = ask_both({"CLAUDE_API_KEY": "sk-claude"})

    assert (plan["ok"], plan["status"], plan["missing_key"]) == (False, "api_error", FAKE_KEY_NAME)
    assert len(fake.requests) == 1
    assert night["ok"] is True


# [A1] Each task method asks its own table line: moving any one task sends only that task to the other provider.
@pytest.mark.parametrize("moved", list(TASK_ASKS))
def test_moving_any_one_task_line_sends_only_that_task_to_the_other_provider(monkeypatch, moved):
    fake = register_fake_provider(monkeypatch, FakeProvider())
    claude_client = FakeClient(text="{}")
    use_claude_client(monkeypatch, claude_client)
    monkeypatch.setitem(workout_planners.COACH_TASKS, moved, ("fake", "fake-model-2"))
    creds = {"CLAUDE_API_KEY": "sk-claude", FAKE_KEY_NAME: "fake-key"}

    answered = {task: coach_calls.ask_coach(creds, ask) for task, ask in TASK_ASKS.items()}

    assert {task: (result["provider"], result["model"]) for task, result in answered.items()} == {
        task: ("fake", "fake-model-2") if task == moved else ("claude", "claude-opus-5-5") for task in TASK_ASKS}
    assert fake.requests and fake.model == "fake-model-2"
    assert {call["model"] for call in claude_client.calls} == {"claude-opus-5-5"}


# [A2] An empty key counts as missing (nothing is sent), and an unlisted provider fails the task, never the caller.
@pytest.mark.parametrize("line, creds, error_type", [
    (("claude", "claude-opus-5-5"), {"CLAUDE_API_KEY": ""}, "missing_key"),
    (("nope", "some-model"), {"CLAUDE_API_KEY": "sk-claude"}, "ValueError"),
], ids=["empty_key", "unknown_provider"])
def test_a_task_with_an_empty_key_or_an_unlisted_provider_is_an_api_error_and_sends_nothing(
        monkeypatch, line, creds, error_type):
    made = []
    monkeypatch.setattr(claude, "make_client", lambda api_key: made.append(api_key) or FakeClient(text="{}"))
    monkeypatch.setitem(workout_planners.COACH_TASKS, "new_plan", line)

    result = coach_calls.ask_coach(creds, TASK_ASKS["new_plan"])

    assert (result["ok"], result["status"], result["error_type"]) == (False, "api_error", error_type)
    assert (result["provider"], result["model"]) == line  # a failure still names who would have answered
    assert made == []
