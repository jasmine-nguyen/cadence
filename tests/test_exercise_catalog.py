from datetime import datetime, timezone

import pytest

from backend import exercise_catalog
from backend.exercise_catalog import (
    filter_catalog,
    format_catalog_for_prompt,
    read_exercise_catalog,
    refresh_exercise_catalog,
)
from backend.speediance_client import SpeedianceCliError
from tests.support.core_rows import new_user

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)

# Bodyweight is always allowed; load_owned_accessories adds it to her config list.
OWNED = frozenset({"barbell", "single_handle", "bodyweight"})

# A small hand-written catalogue in the shape `speediance-cli library --json` returns.
LIBRARY = [
    {"id": 101, "name": "Barbell Back Squat", "muscle": "Legs", "tab": "Training"},
    {"id": 102, "name": "Dual-Handle Chest Press", "muscle": "Chest", "tab": "Training"},  # not owned
    {"id": 389955728048129, "name": "Single-Arm Single-Leg Romanian Deadlift", "muscle": "Legs", "tab": "Training"},
    {"id": 372782731493377, "name": "Single-Arm Single-Leg Romanian Deadlift", "muscle": "Legs", "tab": "Training"},
    {"id": 101, "name": "Barbell Back Squat", "muscle": "Legs", "tab": "Training"},  # repeated id
    {"id": 103, "name": "Bodyweight Squat", "muscle": "Legs", "tab": "Training"},
    {"id": 104, "name": "Push-Up", "muscle": "Chest", "tab": "Bodyweight"},  # no prefix, bodyweight tab
    {"id": 105, "name": "Kettlebell Swing", "muscle": "Glutes", "tab": "Training"},  # no equipment word
    {"id": 106, "name": "Barbell Hip Thrust", "muscle": "Glutes", "tab": "Stretch"},  # other tab
    {"id": 107, "name": "Tricep Rope Pushdown", "muscle": "Arms", "tab": "Warmup"},  # not owned
]


def test_filter_catalog_keeps_only_exercises_her_accessories_allow_by_id_and_reports_what_it_left_out():
    kept, report = filter_catalog(LIBRARY, OWNED)

    assert sorted((row["id"], row["accessory"]) for row in kept) == [
        (101, "barbell"),
        (103, "bodyweight"),
        (104, "bodyweight"),
        (372782731493377, "single_handle"),
        (389955728048129, "single_handle"),
    ]
    assert report.other_tab == {"Stretch": 1}
    assert sum(report.unknown_prefix.values()) == 1
    assert all(prefix.startswith("Kettlebell") for prefix in report.unknown_prefix)


def test_refresh_exercise_catalog_replaces_her_saved_shortlist_and_refuses_an_empty_one(backend_db):
    database = backend_db[0]
    user_id = new_user(database)
    other_user_id = new_user(database)
    refresh_exercise_catalog(database, other_user_id, LIBRARY[:1], OWNED, NOW)

    refresh_exercise_catalog(database, user_id, LIBRARY, OWNED, NOW)
    assert refresh_exercise_catalog(database, user_id, LIBRARY[2:4], OWNED, NOW) == 2

    def saved(uid):
        return sorted((row["exercise_id"], row["accessory"]) for row in read_exercise_catalog(database, uid))

    expected = [(372782731493377, "single_handle"), (389955728048129, "single_handle")]
    assert saved(user_id) == expected
    assert saved(other_user_id) == [(101, "barbell")]

    # A catalogue read that leaves nothing to keep must not wipe her list.
    with pytest.raises(ValueError):
        refresh_exercise_catalog(database, user_id, [LIBRARY[1]], OWNED, NOW)
    assert saved(user_id) == expected


def test_prompt_text_groups_her_shortlist_by_muscle_with_ids_and_stays_within_budget():
    rows = [
        {"exercise_id": 389955728048129, "name": "Single-Arm Single-Leg Romanian Deadlift", "muscle": "Legs"},
        {"exercise_id": 104, "name": "Push-Up", "muscle": "Chest"},
        {"exercise_id": 101, "name": "Barbell Back Squat", "muscle": "Legs"},
    ]
    assert format_catalog_for_prompt(rows) == (
        "## Chest\n104 Push-Up\n\n"
        "## Legs\n101 Barbell Back Squat\n389955728048129 Single-Arm Single-Leg Romanian Deadlift"
    )

    many = [{"exercise_id": 389955728048129 + i, "name": "Barbell Single-Leg Deadlift",  # a typical length
             "muscle": f"Muscle {i % 12}"} for i in range(500)]
    assert len(format_catalog_for_prompt(many)) < 25_000


def _install_command(monkeypatch, tmp_path, database, owned="[barbell, single_handle]", library=LIBRARY) -> str:
    """Point the command at `database`, a fake catalogue read and a settings file; return the file's path."""
    config = tmp_path / "config.yaml"
    config.write_text(f"goal: 5k\nowned_accessories: {owned}\n", encoding="utf-8")
    monkeypatch.setattr(exercise_catalog, "get_secrets", lambda: {})
    monkeypatch.setattr(exercise_catalog, "connect", lambda secrets: database)

    def fake_get_library(secrets):
        if isinstance(library, Exception):
            raise library
        return library

    monkeypatch.setattr(exercise_catalog, "get_library", fake_get_library)
    return str(config)


def test_command_dry_run_saves_nothing_then_a_real_run_saves_and_prints_only_counts(
    backend_db, monkeypatch, capsys, tmp_path
):
    database = backend_db[0]
    user_id = new_user(database)
    config = _install_command(monkeypatch, tmp_path, database)

    exercise_catalog.main(["--config", config, "--dry-run"])
    out = capsys.readouterr().out
    assert read_exercise_catalog(database, user_id) == []
    assert "would save 5 exercises" in out
    assert "left out: other tab Stretch (1)" in out
    assert "left out: no equipment word Kettlebell Swing (1)" in out
    assert "Romanian" not in out and "Legs" not in out  # exercise names and muscles are never printed

    exercise_catalog.main(["--config", config])
    assert "saved 5 exercises" in capsys.readouterr().out
    assert len(read_exercise_catalog(database, user_id)) == 5


def test_command_reads_the_catalogue_with_the_chosen_persons_stored_speediance_login(
    backend_db, monkeypatch, capsys, tmp_path
):
    # [A5] never the secret's old login: a second person's shortlist comes from her own account
    from tests.support.account_logins import KEY_SECRETS, STORED_SPEEDIANCE, store_login

    database = backend_db[0]
    new_user(database)
    partner = new_user(database)
    store_login(database, partner, "speediance", STORED_SPEEDIANCE)
    config = _install_command(monkeypatch, tmp_path, database)
    monkeypatch.setattr(exercise_catalog, "get_secrets", lambda: dict(
        KEY_SECRETS, SPEEDIANCE_EMAIL="jas.gm2@example.com", SPEEDIANCE_PASSWORD="old-gm2-pw"))
    seen = []
    monkeypatch.setattr(exercise_catalog, "get_library", lambda creds: seen.append(creds) or LIBRARY)

    exercise_catalog.main(["--config", config, "--user-id", partner, "--dry-run"])

    assert [(c["SPEEDIANCE_EMAIL"], c["SPEEDIANCE_PASSWORD"], c["SPEEDIANCE_REGION"]) for c in seen] == [
        (STORED_SPEEDIANCE["email"], STORED_SPEEDIANCE["password"], STORED_SPEEDIANCE["region"])]
    assert STORED_SPEEDIANCE["password"] not in capsys.readouterr().out


@pytest.mark.parametrize("owned, library, message", [
    ("[barbell, kettlebell]", LIBRARY,
     "owned_accessories must be a list from: barbell, dual_handles, single_handle, tricep_rope, bench"),
    ("[barbell]", SpeedianceCliError("speediance-cli library failed"), "speediance-cli library failed"),
    ("[barbell]", [LIBRARY[1]], "the filtered catalogue is empty: nothing saved"),
])
def test_command_failures_exit_with_fixed_messages_and_save_nothing(
    backend_db, monkeypatch, capsys, tmp_path, owned, library, message
):
    database = backend_db[0]
    user_id = new_user(database)
    config = _install_command(monkeypatch, tmp_path, database, owned, library)

    with pytest.raises(SystemExit):
        exercise_catalog.main(["--config", config])

    assert capsys.readouterr().err.strip() == f"error: exercise_catalog: {message}"
    assert read_exercise_catalog(database, user_id) == []


def test_filter_catalog_drops_bad_ids_and_partial_equipment_words_and_counts_what_it_left_out():
    library = [
        {"id": "108", "name": "Barbell Curl", "muscle": "Arms", "tab": "Training"},  # id not a number
        {"id": None, "name": "Barbell Row", "muscle": "Back", "tab": "Training"},
        {"id": True, "name": "Barbell Lunge", "muscle": "Legs", "tab": "Training"},
        {"name": "Barbell Press", "muscle": "Shoulders", "tab": "Training"},  # no id
        {"id": 109, "name": "Single-Armed Row", "muscle": "Back", "tab": "Training"},  # not the whole word
        {"id": 110, "name": "BarbellCurl", "muscle": "Arms", "tab": "Training"},
        {"id": 111, "name": "Dual-Handle Fly", "muscle": "Chest", "tab": "Bodyweight"},  # named gear wins over tab
        {"id": 112, "name": "Barbell", "muscle": "Legs", "tab": "Warmup"},  # the word alone
        {"id": 112, "name": "Barbell", "muscle": "Legs", "tab": "Warmup"},
        {"id": 113, "name": "\u200bBarbell Curl", "muscle": "Arms", "tab": "Training"},  # zero-width space
    ]

    kept, report = filter_catalog(library, OWNED)

    assert [(row["id"], row["name"], row["accessory"]) for row in kept] == [
        (112, "Barbell", "barbell"), (113, "Barbell Curl", "barbell")]
    assert report.unknown_prefix == {"Single-Armed Row": 1, "BarbellCurl": 1}
    assert (report.kept, report.not_owned, report.duplicate_ids, report.bad_ids) == (2, 1, 1, 4)


def test_filter_catalog_finds_the_first_equipment_word_anywhere_and_drops_excluded_ids(monkeypatch):
    monkeypatch.setattr(exercise_catalog, "EXCLUDED_IDS", frozenset({101}))
    library = [
        {"id": 120, "name": "Standing Barbell Curl", "muscle": "Arms", "tab": "Training"},
        {"id": 121, "name": "Seated Single-Arm Tricep Rope Pushdown", "muscle": "Arms", "tab": "Training"},
        {"id": 122, "name": "Kneeling Tricep Rope Crunch", "muscle": "Core", "tab": "Training"},
        {"id": 123, "name": "Dead Bug", "muscle": "Core", "tab": "Warmup"},  # no word, Warmup tab
        {"id": 124, "name": "Plank Hold", "muscle": "Core", "tab": "Training"},  # no word, Training tab
        {"id": 125, "name": "Kneeling Single-handle Row", "muscle": "Back", "tab": "Training"},  # other spellings
        {"id": 126, "name": "Single Handle Woodchop", "muscle": "Core", "tab": "Training"},
        {"id": 101, "name": "Barbell Back Squat", "muscle": "Legs", "tab": "Training"},  # excluded
    ]

    kept, report = filter_catalog(library, OWNED)

    assert [(row["id"], row["accessory"]) for row in kept] == [
        (120, "barbell"), (121, "single_handle"), (123, "bodyweight"), (125, "single_handle"),
        (126, "single_handle")]
    assert report.not_owned == 1  # tricep rope isn't in OWNED
    assert report.unknown_prefix == {"Plank Hold": 1}


@pytest.mark.parametrize("setting, owned", [
    ("owned_accessories: [barbell, bench]", {"barbell", "bench", "bodyweight"}),
    ("owned_accessories: []", {"bodyweight"}),
    ("owned_accessories: [bodyweight]", None),  # always allowed, but not hers to list
    ("owned_accessories: kettlebell", None),
    ("owned_accessories:", None),
    ("injuries: []", None),
])
def test_load_owned_accessories_adds_bodyweight_and_refuses_anything_else_without_echoing_it(
    tmp_path, setting, owned
):
    config = tmp_path / "config.yaml"
    config.write_text(f"goal: 5k\n{setting}\n", encoding="utf-8")

    if owned is not None:
        assert exercise_catalog.load_owned_accessories(config) == owned
        return
    with pytest.raises(exercise_catalog.CatalogSettingsError) as error:
        exercise_catalog.load_owned_accessories(config)
    assert "kettlebell" not in str(error.value)


def test_saved_shortlist_reads_back_in_order_with_every_field(backend_db):
    database = backend_db[0]
    user_id = new_user(database)
    refresh_exercise_catalog(database, user_id, LIBRARY, OWNED, NOW)

    rows = read_exercise_catalog(database, user_id)

    assert [(r["muscle"], r["name"], r["exercise_id"], r["tab"]) for r in rows] == [
        ("Chest", "Push-Up", 104, "Bodyweight"),
        ("Legs", "Barbell Back Squat", 101, "Training"),
        ("Legs", "Bodyweight Squat", 103, "Training"),
        ("Legs", "Single-Arm Single-Leg Romanian Deadlift", 372782731493377, "Training"),
        ("Legs", "Single-Arm Single-Leg Romanian Deadlift", 389955728048129, "Training"),
    ]
