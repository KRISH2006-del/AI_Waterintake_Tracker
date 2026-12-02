import pytest
from fastapi.testclient import TestClient

import src.api as api
import src.database as database


@pytest.fixture
def api_client(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_NAME", str(tmp_path / "api-test.db"))
    database.create_table()
    monkeypatch.setattr(api.agent, "analyze_intake", lambda **kwargs: "Test guidance")
    with TestClient(api.app) as client:
        yield client


def register_and_authenticate(client, username):
    response = client.post(
        "/auth/register",
        json={"username": username, "password": "secret123"},
    )
    assert response.status_code == 200
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}, token


def test_offline_log_sync_is_idempotent_and_mobile_shell_is_served(api_client):
    headers, _ = register_and_authenticate(api_client, "offline-user")
    entry = {
        "user_id": "offline-user",
        "intake_ml": 250,
        "beverage_type": "Water",
        "timestamp": "2026-12-01 09:00:00",
        "client_entry_id": "offline-entry-1",
    }

    first = api_client.post("/log-intake/", json=entry, headers=headers)
    second = api_client.post("/log-intake/", json=entry, headers=headers)
    history = api_client.get("/history/offline-user", headers=headers)
    mobile = api_client.get("/mobile/")

    assert first.status_code == second.status_code == 200
    assert first.json()["entry_id"] == second.json()["entry_id"]
    assert history.json()["count"] == 1
    assert mobile.status_code == 200
    assert "Offline drink logger" in mobile.text


def test_mobile_login_sets_local_timezone_for_offline_sync(api_client):
    registration = api_client.post(
        "/auth/register",
        json={"username": "timezone-user", "password": "secret123"},
    )
    assert registration.status_code == 200
    login = api_client.post(
        "/auth/login",
        json={
            "username": "timezone-user",
            "password": "secret123",
            "timezone": "Asia/Kolkata",
        },
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    synced = api_client.post(
        "/log-intake/",
        json={
            "user_id": "timezone-user",
            "intake_ml": 250,
            "timestamp": "2026-12-01T22:30:00+00:00",
            "client_entry_id": "timezone-entry-1",
        },
        headers=headers,
    )
    history = api_client.get("/history/timezone-user", headers=headers)

    assert login.status_code == 200
    assert database.get_user_profile("timezone-user")["timezone"] == "Asia/Kolkata"
    assert history.json()["history"][0]["timestamp"] == "2026-12-02 04:00:00"
    assert database.get_daily_intake("timezone-user", "2026-12-02") == 250
    assert synced.status_code == 200


def test_health_import_deduplicates_and_account_deletion_revokes_token(api_client):
    headers, token = register_and_authenticate(api_client, "privacy-user")
    import_payload = {
        "provider": "apple_health",
        "entries": [
            {
                "intake_ml": 300,
                "beverage_type": "Water",
                "timestamp": "2026-12-01T10:00:00+00:00",
            }
        ],
    }

    imported = api_client.post(
        "/integrations/privacy-user/import",
        json=import_payload,
        headers=headers,
    )
    repeated = api_client.post(
        "/integrations/privacy-user/import",
        json=import_payload,
        headers=headers,
    )
    deleted = api_client.request(
        "DELETE",
        "/account/privacy-user",
        json={"password": "secret123"},
        headers=headers,
    )
    rejected = api_client.get("/profile/privacy-user", headers=headers)

    assert imported.json()["imported"] == 1
    assert repeated.json()["imported"] == 0
    assert repeated.json()["skipped"] == 1
    assert deleted.status_code == 200
    assert rejected.status_code == 401
