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
    assert "Stay on top of hydration." in mobile.text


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


def test_health_connect_import_uses_source_record_id_for_deduplication(api_client):
    headers, _ = register_and_authenticate(api_client, "health-connect-user")
    entry = {
        "intake_ml": 250,
        "beverage_type": "Water",
        "timestamp": "2026-12-01T10:00:00+00:00",
        "client_entry_id": "hc:stable-source-record-1",
        "notes": "Imported from Samsung Health via Health Connect",
    }

    imported = api_client.post(
        "/integrations/health-connect-user/import",
        json={"provider": "android_health_connect", "entries": [entry]},
        headers=headers,
    )
    repeated = api_client.post(
        "/integrations/health-connect-user/import",
        json={
            "provider": "android_health_connect",
            "entries": [{**entry, "timestamp": "2026-12-01T10:00:30+00:00"}],
        },
        headers=headers,
    )
    history = api_client.get("/history/health-connect-user", headers=headers)

    assert imported.status_code == repeated.status_code == 200
    assert imported.json()["imported"] == 1
    assert repeated.json()["imported"] == 0
    assert repeated.json()["skipped"] == 1
    assert history.json()["count"] == 1
    assert history.json()["history"][0]["notes"] == entry["notes"]


def test_history_search_returns_notes_and_filters(api_client):
    headers, _ = register_and_authenticate(api_client, "search-user")
    first = api_client.post(
        "/log-intake/",
        json={
            "user_id": "search-user",
            "intake_ml": 250,
            "beverage_type": "Green tea",
            "timestamp": "2026-12-01 09:00:00",
            "notes": "With breakfast",
        },
        headers=headers,
    )
    api_client.post(
        "/log-intake/",
        json={
            "user_id": "search-user",
            "intake_ml": 500,
            "beverage_type": "Water",
            "timestamp": "2026-12-02 09:00:00",
        },
        headers=headers,
    )
    searched = api_client.get(
        "/history/search-user",
        params={
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
            "beverage": "Green",
            "min_ml": 200,
            "max_ml": 300,
        },
        headers=headers,
    )

    assert first.status_code == 200
    assert searched.status_code == 200
    assert searched.json()["count"] == 1
    assert searched.json()["history"][0]["notes"] == "With breakfast"


def test_push_subscription_is_authenticated_and_user_scoped(api_client, monkeypatch):
    headers, _ = register_and_authenticate(api_client, "push-user")
    monkeypatch.setattr(api, "get_public_key", lambda: None)
    unavailable = api_client.get("/push/vapid-public-key")
    disabled = api_client.post(
        "/push/subscriptions",
        json={
            "endpoint": "https://fcm.googleapis.com/fcm/send/subscription",
            "keys": {"p256dh": "public-key", "auth": "auth-secret"},
        },
        headers=headers,
    )

    monkeypatch.setattr(api, "get_public_key", lambda: "public-vapid-key")
    saved = api_client.post(
        "/push/subscriptions",
        json={
            "endpoint": "https://fcm.googleapis.com/fcm/send/subscription",
            "keys": {"p256dh": "public-key", "auth": "auth-secret"},
        },
        headers=headers,
    )
    wrong_user, _ = register_and_authenticate(api_client, "other-user")
    cross_account_delete = api_client.request(
        "DELETE",
        "/push/subscriptions",
        json={"endpoint": "https://fcm.googleapis.com/fcm/send/subscription"},
        headers=wrong_user,
    )
    removed = api_client.request(
        "DELETE",
        "/push/subscriptions",
        json={"endpoint": "https://fcm.googleapis.com/fcm/send/subscription"},
        headers=headers,
    )

    assert unavailable.json() == {"configured": False, "public_key": None}
    assert disabled.status_code == 503
    assert saved.status_code == 200
    assert cross_account_delete.json()["deleted"] is False
    assert removed.json()["deleted"] is True


def test_push_subscription_rejects_untrusted_endpoint(api_client, monkeypatch):
    headers, _ = register_and_authenticate(api_client, "invalid-push-user")
    monkeypatch.setattr(api, "get_public_key", lambda: "public-vapid-key")
    response = api_client.post(
        "/push/subscriptions",
        json={
            "endpoint": "https://127.0.0.1/private",
            "keys": {"p256dh": "public-key", "auth": "auth-secret"},
        },
        headers=headers,
    )
    assert response.status_code == 400
