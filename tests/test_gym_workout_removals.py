"""Removing workouts Cadence sent to her Gym Monster 2 that no longer belong (`backend/gym_workout_removals.py`).

Seam: `remove_stale_gym_workouts(database, creds, user_id, today, dry_run, run)`. Only the system boundaries are
faked: Speediance's own API (the opener), speediance-cli (a stand-in for subprocess.run) and Turso (`backend_db`).
"""

import json
import urllib.error
import urllib.parse
from datetime import date

import pytest

from backend import speediance_api
from backend.gym_workout_removals import remove_stale_gym_workouts
from backend.strength_pushes import push_strength_workouts
from tests.support.core_rows import (legs_push_name, seed_user_with_plan, strength_push_rows, strength_set_row,
                                     strength_workout_row)
from tests.support.fake_speediance_api import FakeSpeedianceApi, save_cli_session, signed_in_speediance
from tests.support.fake_speediance_cli import SPEEDIANCE_CREDS, FakeSpeedianceCli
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

    def __init__(self, workouts=None):
        self.workouts = dict(MACHINE if workouts is None else workouts)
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
    signed_in_speediance(monkeypatch, tmp_path)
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
    signed_in_speediance(monkeypatch, tmp_path)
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


# Each case: her strength days (date, status, with saved sets), what the push recorded (date, version, status) and
# the names on her machine (a name twice: a retried push made two), then the names deleted (one id per request)
# and the sends recorded as removed.
@pytest.mark.parametrize("days, sends, on_machine, deleted, recorded", [
    ([("2026-11-22", "skipped", False)], [("2026-11-22", 1, "sent")], [legs_push_name("2026-11-22")],
     [legs_push_name("2026-11-22")], [legs_push_name("2026-11-22")]),
    ([("2026-11-21", "skipped", False)], [("2026-11-21", 1, "sent")], [legs_push_name("2026-11-21")], [], []),
    ([("2026-12-04", "skipped", False)], [("2026-12-04", 1, "sending")], [legs_push_name("2026-12-04")], [], []),
    ([("2026-12-04", "skipped", False)], [("2026-12-04", 1, "failed")], [legs_push_name("2026-12-04")],
     [legs_push_name("2026-12-04")], [legs_push_name("2026-12-04")]),
    ([("2026-12-04", "skipped", False)], [("2026-12-04", 1, "failed")], [], [], [legs_push_name("2026-12-04")]),
    ([("2026-12-03", "planned", False)], [("2026-12-03", 1, "sent")], [legs_push_name("2026-12-03")], [], []),
    ([("2026-12-03", "planned", True)], [("2026-12-03", 1, "sent"), ("2026-12-03", 2, "sent")],
     [legs_push_name("2026-12-03"), legs_push_name("2026-12-03", 2)], [], []),
    ([("2026-12-03", "completed", False)], [("2026-12-03", 1, "sent"), ("2026-12-03", 2, "sent")],
     [legs_push_name("2026-12-03"), legs_push_name("2026-12-03", 2)], [], []),
    ([("2026-12-06", "planned", False)], [("2026-12-06", 1, "sent"), ("2026-12-06", 2, "failed")],
     [legs_push_name("2026-12-06"), legs_push_name("2026-12-06", 2)], [], []),
    ([("2026-12-04", "replaced", False), ("2026-12-04", "planned", False)], [("2026-12-04", 1, "sent")],
     [legs_push_name("2026-12-04")], [], []),
    ([("2026-12-04", "skipped", False)], [("2026-12-04", 1, "sent")], [legs_push_name("2026-12-04")] * 2,
     [legs_push_name("2026-12-04")] * 2, [legs_push_name("2026-12-04")]),
], ids=["13 days ago is in the window", "14 days ago is left for removal by hand",
        "a send still going is never touched", "a failed send that reached the machine is removed",
        "a failed send never created is recorded quietly", "a past day still planned keeps its workout",
        "an older version of a day with saved sets is kept", "an older version of a done day is kept",
        "a failed newer version leaves the older one", "a replaced day with a new day on its date keeps the send",
        "each copy of a retried push in its own request"])
def test_only_sends_that_no_longer_belong_and_she_did_not_do_are_removed(
    backend_db, monkeypatch, tmp_path, days, sends, on_machine, deleted, recorded
):  # [A1]-[A11]
    database = backend_db[0]
    signed_in_speediance(monkeypatch, tmp_path)
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-16")
    for index, (day, status, with_sets) in enumerate(days):
        database.execute(*strength_workout_row(user_id, plan_id, day=day, status=status, strength_id=f"day-{index}"))
        if with_sets:
            database.execute(*strength_set_row(user_id, f"day-{index}", day, 0, 0, 101, "Squat", 10, 20))
    for day, version, status in sends:  # each send is for the first day on its date (the one it was made for)
        strength_id = next(f"day-{i}" for i, d in enumerate(days) if d[0] == day)
        database.batch(list(strength_push_rows(user_id, strength_id, day, status=status, version=version)))
    machine = _Machine({9200 + i: name for i, name in enumerate(on_machine)})
    monkeypatch.setattr(speediance_api, "NO_REDIRECT_OPENER", machine.api)

    remove_stale_gym_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY,
                              run=FakeSpeedianceCli(stdout="[]"), sleep=lambda _s: None)

    names = {str(9200 + i): name for i, name in enumerate(on_machine)}
    assert all(len(request) == 1 for request in machine.deletes())
    assert sorted(names[request[0]] for request in machine.deletes()) == sorted(deleted)
    assert _removed(database, user_id) == sorted(recorded)


# When Cadence can't tell what's on the machine (the session read fails, comes back empty while Speediance drops out
# for a moment, so a session she did may be hidden, or her workout list has another shape), nothing is deleted or recorded, and the
# workout is named for removal by hand.
@pytest.mark.parametrize("trouble", ["session read fails", "empty sessions, unconfirmed",
                                     "list has another shape"])
def test_nothing_is_deleted_when_the_machine_cannot_be_read(backend_db, monkeypatch, tmp_path, trouble):  # [A12]
    database = backend_db[0]
    user_id = _one_skipped_send(database, monkeypatch, tmp_path)
    machine = _Machine()
    monkeypatch.setattr(speediance_api, "NO_REDIRECT_OPENER", machine.api)
    tool = _sessions_tool()
    if trouble == "session read fails":
        tool = FakeSpeedianceCli(returncode=1, stdout="")
    elif trouble == "empty sessions, unconfirmed":
        tool = FakeSpeedianceCli(stdout="[]")
        blip = iter([urllib.error.URLError("no connection")])  # the first request only: a delete would work
        machine.api.replies[LIST_PATH] = lambda request: next(blip, None) or machine._list(request)
    else:
        machine.api.replies[LIST_PATH] = {"code": 0, "data": {"total": 9}}

    lines = remove_stale_gym_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=tool, sleep=lambda _s: None)

    assert machine.deletes() == []
    assert f"strength: {SKIPPED} needs removing in the Speediance app" in lines
    assert _removed(database, user_id) == []
