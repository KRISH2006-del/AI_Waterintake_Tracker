import src.database as database
import src.email_scheduler as email_scheduler


def test_push_reminder_cycle_sends_once_per_subscription(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_NAME", str(tmp_path / "push-test.db"))
    database.create_table()
    assert database.register_user(
        "push reminder user",
        "secret123",
        timezone_name="UTC",
    )[0]
    database.save_push_subscription(
        "push reminder user",
        "https://push.example.test/subscription",
        "public-key",
        "auth-secret",
    )
    sent = []
    monkeypatch.setattr(email_scheduler, "get_public_key", lambda: "public-vapid-key")
    monkeypatch.setattr(
        email_scheduler,
        "evaluate_reminder",
        lambda user_id, threshold: (True, "Time to hydrate.", {}),
    )
    monkeypatch.setattr(
        email_scheduler,
        "send_push_notification",
        lambda subscription, title, body: sent.append((subscription, title, body)),
    )

    first = email_scheduler.process_push_reminder_cycle()
    second = email_scheduler.process_push_reminder_cycle()

    assert first["push_reminders_sent"] == 1
    assert second["push_reminders_sent"] == 0
    assert second["push_skipped_cooldown"] == 1
    assert len(sent) == 1
