import tempfile
import os
from pathlib import Path

import src.database as database


def setup_module():
    global original_db, temp_dir
    original_db = database.DB_NAME
    temp_dir = tempfile.TemporaryDirectory()
    database.DB_NAME = str(Path(temp_dir.name) / "test.db")
    database.create_table()


def teardown_module():
    database.DB_NAME = original_db
    temp_dir.cleanup()


def test_registration_and_password_upgrade():
    success, message = database.register_user(
        "Test User",
        "secret123",
        "test@example.com",
        2500,
        70,
        "Moderate",
    )
    assert success
    assert database.authenticate_user("test user", "secret123")


def test_intake_edit_delete_and_history():
    entry_id = database.log_water_intake("test user", 250, "Water")
    assert entry_id > 0
    assert database.update_intake_entry(
        entry_id,
        "test user",
        500,
        "Electrolyte Solution",
        "2026-11-30 10:00:00",
    )
    history = database.get_intake_history("test user", 10)
    assert history[0][1:3] == (500, "Electrolyte Solution")
    assert database.delete_intake_entry(entry_id, "test user")

def test_search_notes_and_appearance_preferences():
    assert database.register_user("history user", "secret123")[0]
    entry_id = database.log_water_intake(
        "history user",
        350,
        "Green tea",
        custom_timestamp="2026-12-01 09:15:00",
        notes="After breakfast",
    )
    results = database.get_intake_entries(
        "history user",
        start_date="2026-12-01",
        end_date="2026-12-01",
        beverage_type="Green tea",
        min_ml=300,
        max_ml=400,
    )
    assert results == [
        {
            "id": entry_id,
            "intake_ml": 350,
            "beverage_type": "Green tea",
            "timestamp": "2026-12-01 09:15:00",
            "notes": "After breakfast",
        }
    ]
    assert database.update_intake_entry(
        entry_id,
        "history user",
        350,
        "Green tea",
        "2026-12-01 09:15:00",
        "Morning drink",
    )
    assert database.get_intake_entries(
        "history user",
        start_date="2026-12-01",
        end_date="2026-12-01",
    )[0]["notes"] == "Morning drink"

    assert database.get_appearance_settings("history user") == {
        "theme": "light",
        "larger_text": False,
        "high_contrast": False,
    }
    database.set_appearance_settings("history user", "dark", True, True)
    assert database.get_appearance_settings("history user") == {
        "theme": "dark",
        "larger_text": True,
        "high_contrast": True,
    }

def test_intake_search_escapes_like_wildcards():
    assert database.register_user("search user", "secret123")[0]
    database.log_water_intake(
        "search user",
        200,
        "Tea 100%",
        custom_timestamp="2026-12-01 09:15:00",
    )
    assert len(
        database.get_intake_entries(
            "search user",
            "2026-12-01",
            "2026-12-01",
            beverage_query="100%",
        )
    ) == 1
    assert database.get_intake_entries(
        "search user",
        "2026-12-01",
        "2026-12-01",
        beverage_query="100_",
    ) == []


def test_session_token():
    token = database.create_session_token("test user")
    assert database.verify_session_token(token) == "test user"


def test_timezone_units_and_idempotent_health_import():
    success, _ = database.register_user(
        "importer",
        "secret123",
        daily_goal_ml=2500,
    )
    assert success
    database.set_user_profile(
        "importer",
        2500,
        timezone_name="Asia/Kolkata",
        display_unit="oz",
    )

    entry = {
        "intake_ml": 250,
        "beverage_type": "Water",
        "timestamp": "2026-12-01T09:00:00+05:30",
    }
    first = database.import_intake_records("importer", [entry])
    second = database.import_intake_records(
        "importer",
        [{**entry, "timestamp": "2026-12-01 09:00:00"}],
    )

    assert first == {"imported": 1, "skipped": 0}
    assert second == {"imported": 0, "skipped": 1}
    profile = database.get_user_profile("importer")
    assert profile["timezone"] == "Asia/Kolkata"
    assert profile["display_unit"] == "oz"
    assert database.get_daily_intake("importer", "2026-12-01") == 250


def test_private_challenge_returns_progress_only():
    assert database.register_user("challenge owner", "secret123")[0]
    assert database.register_user("challenge member", "secret123")[0]
    database.set_user_profile("challenge owner", 500)
    database.set_user_profile("challenge member", 500)
    challenge = database.create_hydration_challenge(
        "challenge owner",
        "Weekly consistency",
        "Owner",
        7,
    )
    assert database.join_hydration_challenge(
        "challenge member",
        challenge["invite_code"],
        "Member",
    )
    database.log_water_intake("challenge owner", 250, "Water")
    progress = database.get_challenge_progress(
        "challenge member",
        challenge["id"],
    )

    assert {row["display_name"] for row in progress} == {"Owner", "Member"}
    assert all(set(row) == {"display_name", "goal_progress_pct"} for row in progress)
    assert all(0 <= row["goal_progress_pct"] <= 100 for row in progress)


def test_account_export_and_deletion_revoke_session_token():
    assert database.register_user("delete me", "secret123")[0]
    database.log_water_intake("delete me", 300, "Water")
    token = database.create_session_token("delete me")

    exported = database.export_user_data("delete me")
    assert exported["username"] == "delete me"
    assert len(exported["intake_history"]) == 1
    assert database.verify_session_token(token) == "delete me"

    assert database.delete_user_account("delete me")
    assert database.verify_session_token(token) is None
    assert database.export_user_data("delete me")["intake_history"] == []
