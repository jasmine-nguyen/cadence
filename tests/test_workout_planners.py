"""The coach's provider list and task table (`backend/workout_planners/__init__.py`): one line moves one task to
another provider or model, and the other tasks stay where they are."""

import json

from backend import coach_calls, workout_planners
from backend.workout_planners import claude
from tests.support.fake_claude_client import FakeClient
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
    monkeypatch.setattr(claude, "make_client", lambda api_key: claude_client)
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
