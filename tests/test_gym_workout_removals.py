"""Removing workouts Cadence sent to her Gym Monster 2 that no longer belong (`backend/gym_workout_removals.py`).

Seam: `remove_stale_gym_workouts(database, creds, user_id, today, dry_run, run)`. Only the system boundaries are
faked: Speediance's own API (the opener), speediance-cli (a stand-in for subprocess.run) and Turso (`backend_db`).
"""

import json
import urllib.parse
from datetime import date

import pytest

from backend import speediance_api
from backend.gym_workout_removals import remove_stale_gym_workouts
from backend.strength_pushes import push_strength_workouts
from tests.support.core_rows import seed_user_with_plan, strength_push_rows, strength_workout_row
from tests.support.fake_speediance_api import FakeSpeedianceApi, save_cli_session
from tests.support.fake_speediance_cli import SPEEDIANCE_CREDS, FakeSpeedianceCli, install_fake_tool
from tests.support.strength_replies import save_shortlist_and_strength_day, sample_strength_workout

TODAY = date(2026, 12, 5)
TOKEN = "session-token-1"
LIST_PATH = "app/v4/customTrainingTemplate/appPage"
DELETE_PATH = "app/customTrainingTemplate"

SKIPPED = "Cadence · 2026-12-04 · Legs"  # sent, then she skipped the day: removed
OLD_VERSION = "Cadence · 2026-12-06 · Legs"  # tomorrow's v1, replaced tonight by v2: removed
NEW_VERSION = "Cadence · 2026-12-06 · Legs · v2"  # tomorrow's live workout: kept
DONE = "Cadence · 2026-12-03 · Legs"  # she marked the day done: kept
DONE_ON_MACHINE = "Cadence · 2026-12-02 · Legs"  # skipped, yet the machine has a session with its name: kept
TOO_OLD = "Cadence · 2026-11-20 · Legs"  # skipped, sent more than 14 days ago: left for removal by hand
SOMEONE_ELSES = "Cadence · 2026-12-01 · Legs"  # in another person's history only: never hers to remove

# Her custom workouts on Speediance: id → name. Cadence's own plus a near match and one she made herself.
MACHINE = {9101: SKIPPED, 9102: OLD_VERSION, 9103: NEW_VERSION, 9104: DONE, 9105: DONE_ON_MACHINE, 9106: TOO_OLD,
           9107: SOMEONE_ELSES, 9108: f"{SKIPPED} (1)", 9109: "Sunday mobility"}


class _Machine:
    """Her Speediance workout list, which a DELETE of one id really changes (its replies follow the trial's)."""

    def __init__(self):
        self.workouts = dict(MACHINE)
        self.api = FakeSpeedianceApi({LIST_PATH: self._list, DELETE_PATH: self._delete})

    def _list(self, _request):
        return {"code": 0, "data": [{"id": id_, "name": name, "code": f"code-{id_}"}
                                    for id_, name in self.workouts.items()]}

    def _delete(self, request):
        for id_ in urllib.parse.parse_qs(urllib.parse.urlsplit(request.full_url).query)["ids"]:
            self.workouts.pop(int(id_), None)
        return {"code": 0, "data": None}

    def deletes(self):
        """The ids each DELETE asked for, one list per request."""
        return [urllib.parse.parse_qs(urllib.parse.urlsplit(r.full_url).query).get("ids")
                for r in self.api.requests if r.get_method() == "DELETE"]


def _sessions_tool():
    """speediance-cli's `workouts --json`: her recent sessions, one named like the skipped-but-done day."""
    return FakeSpeedianceCli(stdout=json.dumps([
        {"training_id": 7001, "title": DONE_ON_MACHINE, "date": "2026-12-02", "duration_secs": 1800,
         "volume": 100, "calories": 150, "kind": "program"}], ensure_ascii=False))


def _her_sends(database, monkeypatch, tmp_path):
    """Her plan's strength days and what the nightly push recorded for each, and another person's; her user id."""
    install_fake_tool(monkeypatch, tmp_path)
    monkeypatch.setenv("SPEEDIANCE_TOKEN_CACHE", str(tmp_path / "token.json"))
    save_cli_session(SPEEDIANCE_CREDS, TOKEN, "4242-secret-user-id")
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-16")

    # Tomorrow's day went as v1, then its workout changed and tonight it went again as v2.
    save_shortlist_and_strength_day(database, user_id, plan_id, "2026-12-06", strength_id="tomorrow")
    push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=FakeSpeedianceCli(stdout="null"))
    database.execute("UPDATE workouts SET steps_json = ? WHERE id = 'tomorrow'",
                     (json.dumps(sample_strength_workout(sets_per_exercise=2)),))
    push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=FakeSpeedianceCli(stdout="null"))

    for day, status in (("2026-12-04", "skipped"), ("2026-12-03", "completed"), ("2026-12-02", "skipped"),
                        ("2026-11-20", "skipped")):
        database.execute(*strength_workout_row(user_id, plan_id, day=day, status=status, strength_id=f"day-{day}"))
        database.batch(list(strength_push_rows(user_id, f"day-{day}", day)))

    other_id, other_plan = seed_user_with_plan(database, start_date="2026-11-16")
    database.execute(*strength_workout_row(other_id, other_plan, day="2026-12-01", status="skipped",
                                           strength_id="theirs"))
    database.batch(list(strength_push_rows(other_id, "theirs", "2026-12-01")))
    return user_id


def _removed(database, user_id):
    return sorted(row["name"] for row in database.execute(
        "SELECT name FROM strength_push_history WHERE user_id = ? AND removed_at IS NOT NULL", (user_id,)))


def test_nightly_check_removes_only_her_skipped_and_replaced_workouts_one_id_at_a_time_and_once(
    backend_db, monkeypatch, tmp_path
):
    database = backend_db[0]
    user_id = _her_sends(database, monkeypatch, tmp_path)
    machine = _Machine()
    monkeypatch.setattr(speediance_api, "NO_REDIRECT_OPENER", machine.api)

    # A practice run only says what it would remove: nothing is asked of Speediance or the tool, nothing recorded.
    practice_tool = _sessions_tool()
    lines = remove_stale_gym_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, dry_run=True, run=practice_tool)
    assert f"would remove {SKIPPED}" in lines and f"would remove {OLD_VERSION}" in lines
    assert machine.api.requests == [] and practice_tool.calls == []
    assert _removed(database, user_id) == []

    # The real night: exactly the skipped day's and the old version's workouts go, each in its own DELETE, and the
    # list read afterwards confirms it before they're recorded as removed.
    lines = remove_stale_gym_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=_sessions_tool())
    assert sorted(machine.deletes()) == [["9101"], ["9102"]]
    assert sorted(machine.workouts.values()) == sorted(
        name for id_, name in MACHINE.items() if id_ not in (9101, 9102))
    assert f"strength: removed {SKIPPED} from the Gym Monster" in lines
    assert f"strength: removed {OLD_VERSION} from the Gym Monster" in lines
    assert _removed(database, user_id) == sorted([SKIPPED, OLD_VERSION])
    output = "\n".join(lines)
    assert not any(secret in output for secret in ("910", "code-", TOKEN, "Sunday mobility", SOMEONE_ELSES))

    # A rerun the same night deletes nothing more.
    deletes_so_far = len(machine.deletes())
    remove_stale_gym_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=_sessions_tool())
    assert len(machine.deletes()) == deletes_so_far


def _one_skipped_send(database, monkeypatch, tmp_path):
    """Her skipped day's workout, sent the night before, and the session speediance-cli left; her user id."""
    install_fake_tool(monkeypatch, tmp_path)
    monkeypatch.setenv("SPEEDIANCE_TOKEN_CACHE", str(tmp_path / "token.json"))
    save_cli_session(SPEEDIANCE_CREDS, TOKEN, "4242-secret-user-id")
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-16")
    database.execute(*strength_workout_row(user_id, plan_id, day="2026-12-04", status="skipped", strength_id="day"))
    database.batch(list(strength_push_rows(user_id, "day", "2026-12-04")))
    return user_id


# A delete Speediance refuses, or one her list still shows after every check, keeps the line for removal by hand
# and is tried again the next night; an ended sign-in at the first request signs in once and goes on.
@pytest.mark.parametrize("trouble", ["delete refused", "still listed", "signed out"])
def test_a_workout_that_could_not_be_removed_is_named_for_removal_by_hand_and_tried_again_later(
    backend_db, monkeypatch, tmp_path, trouble
):
    database = backend_db[0]
    user_id = _one_skipped_send(database, monkeypatch, tmp_path)
    machine, tool = _Machine(), _sessions_tool()
    monkeypatch.setattr(speediance_api, "NO_REDIRECT_OPENER", machine.api)
    if trouble == "delete refused":
        machine.api.replies[DELETE_PATH] = {"code": 500, "data": None}
    elif trouble == "still listed":
        machine.api.replies[DELETE_PATH] = {"code": 0, "data": None}  # accepted, yet the list keeps it
    else:
        answer, signed_out = machine.api.replies[LIST_PATH], iter([{"code": 90, "data": None}])
        machine.api.replies[LIST_PATH] = lambda request: next(signed_out, None) or answer(request)
        tool.on_call = lambda: save_cli_session(SPEEDIANCE_CREDS, "session-token-2", "4242-secret-user-id")

    lines = remove_stale_gym_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=tool, sleep=lambda _s: None)

    if trouble == "signed out":
        assert lines == [f"strength: removed {SKIPPED} from the Gym Monster"]
        assert len(tool.calls) == 2  # the session list, then the one sign-in
        assert _removed(database, user_id) == [SKIPPED]
    else:
        assert lines == [f"strength: {SKIPPED} needs removing in the Speediance app"]
        assert machine.deletes() == [["9101"]]
        assert _removed(database, user_id) == []


def test_a_night_with_nothing_to_remove_never_contacts_speediance(backend_db, monkeypatch, tmp_path):
    database = backend_db[0]
    user_id = _one_skipped_send(database, monkeypatch, tmp_path)
    database.execute("UPDATE workouts SET status = 'planned' WHERE id = 'day'")  # the day still belongs
    machine, tool = _Machine(), _sessions_tool()
    monkeypatch.setattr(speediance_api, "NO_REDIRECT_OPENER", machine.api)

    assert remove_stale_gym_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=tool) == []
    assert (tool.calls, machine.api.requests) == ([], [])
