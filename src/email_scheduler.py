import time
import threading
import logging
from datetime import datetime
from zoneinfo import ZoneInfo
from src.database import (
    get_all_active_reminder_users,
    update_last_reminder_sent,
    get_push_subscriptions_for_reminders,
    mark_push_subscription_sent,
    delete_push_subscription_by_endpoint,
)
from src.notifier import (
    evaluate_reminder,
    send_hydration_email,
    is_smtp_configured
)
from src.push_notifications import (
    get_public_key,
    is_expired_subscription_error,
    send_push_notification,
)

logger = logging.getLogger(__name__)

def process_push_reminder_cycle() -> dict:
    """Deliver due hydration reminders to subscribed service workers."""
    subscriptions = get_push_subscriptions_for_reminders()
    stats = {
        "subscriptions_checked": len(subscriptions),
        "push_reminders_sent": 0,
        "push_skipped_cooldown": 0,
        "push_skipped_on_track": 0,
        "push_errors": [],
    }
    if not get_public_key():
        return stats

    for subscription in subscriptions:
        user_id = subscription["user_id"]
        timezone_name = subscription["timezone"]
        user_now = datetime.now(ZoneInfo(timezone_name)).replace(tzinfo=None)
        last_sent = subscription["last_sent"]
        if last_sent:
            try:
                last_sent_at = datetime.strptime(last_sent, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                logger.warning(
                    "Invalid push cooldown timestamp for user %s; skipping subscription.",
                    user_id,
                )
                stats["push_skipped_cooldown"] += 1
                continue
            if (user_now - last_sent_at).total_seconds() < 2700:
                stats["push_skipped_cooldown"] += 1
                continue

        try:
            should_notify, message, _ = evaluate_reminder(
                user_id,
                subscription["inactivity_hours"],
            )
            if not should_notify:
                stats["push_skipped_on_track"] += 1
                continue
            send_push_notification(
                subscription,
                "HydroPulse hydration reminder",
                message,
            )
            mark_push_subscription_sent(
                user_id,
                subscription["endpoint"],
                timezone_name,
            )
            stats["push_reminders_sent"] += 1
        except Exception as exc:
            if is_expired_subscription_error(exc):
                delete_push_subscription_by_endpoint(subscription["endpoint"])
                logger.info("Removed expired push subscription for user %s.", user_id)
                continue
            error_message = f"{user_id}: push delivery failed ({type(exc).__name__})"
            stats["push_errors"].append(error_message)
            logger.error(
                "Could not deliver a push reminder for user %s (%s).",
                user_id,
                type(exc).__name__,
            )

    return stats

def process_reminder_cycle() -> dict:
    """
    Executes a single evaluation pass for all registered users who have automated reminders enabled.
    Returns summary statistics of the cycle.
    """
    now = datetime.now()
    active_users = get_all_active_reminder_users()
    
    stats = {
        "timestamp": now.strftime("%Y-%m-%d %H:%M:%S"),
        "total_active_users": len(active_users),
        "reminders_sent": 0,
        "skipped_cooldown": 0,
        "skipped_on_track": 0,
        "errors": []
    }

    for user_info in active_users:
        uid = user_info["user_id"]
        email = user_info["email"]
        inactivity_hours = user_info["inactivity_hours"]
        last_sent_str = user_info.get("last_sent")
        timezone_name = user_info.get("timezone", "UTC")
        user_now = datetime.now(ZoneInfo(timezone_name)).replace(tzinfo=None)

        # 1. Cooldown check: minimum 45 minutes between reminder emails
        if last_sent_str:
            try:
                if len(last_sent_str) == 10:
                    last_sent_dt = datetime.strptime(last_sent_str, "%Y-%m-%d")
                else:
                    last_sent_dt = datetime.strptime(last_sent_str, "%Y-%m-%d %H:%M:%S")
                
                elapsed_since_last = (user_now - last_sent_dt).total_seconds()
                if elapsed_since_last < 2700:  # 45 minutes
                    stats["skipped_cooldown"] += 1
                    continue
            except Exception:
                pass

        # 2. Evaluate hydration status (quiet hours, daily goal, inactivity)
        try:
            should_notify, message, details = evaluate_reminder(uid, inactivity_hours)
            if should_notify:
                success, msg = send_hydration_email(uid, email, message)
                if success:
                    update_last_reminder_sent(uid, timezone_name)
                    stats["reminders_sent"] += 1
                    logger.info(f"Automated reminder delivered to {uid} ({email}): {msg}")
                else:
                    stats["errors"].append(f"{uid}: {msg}")
                    logger.warning(f"Automated reminder delivery failed for {uid}: {msg}")
            else:
                stats["skipped_on_track"] += 1
        except Exception as e:
            err = f"Error evaluating {uid}: {str(e)}"
            stats["errors"].append(err)
            logger.error(err)

    stats.update(process_push_reminder_cycle())
    return stats

class AutomatedEmailScheduler:
    """Singleton background daemon that runs automated reminder checks."""
    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance.running = False
                cls._instance.worker_thread = None
                cls._instance.interval_seconds = 60
                cls._instance.last_cycle_stats = None
        return cls._instance

    def start(self, interval_seconds: int = 60):
        with self._lock:
            self.interval_seconds = interval_seconds
            if not self.running or self.worker_thread is None or not self.worker_thread.is_alive():
                self.running = True
                self.worker_thread = threading.Thread(target=self._run_loop, daemon=True)
                self.worker_thread.start()
                logger.info(f"Automated Email Scheduler started (polling every {interval_seconds}s).")

    def stop(self):
        with self._lock:
            self.running = False
            logger.info("Automated Email Scheduler stopped.")

    def is_running(self) -> bool:
        return self.running and self.worker_thread is not None and self.worker_thread.is_alive()

    def get_last_stats(self) -> dict:
        return self.last_cycle_stats or {
            "status": "active" if self.is_running() else "idle",
            "interval_seconds": self.interval_seconds,
            "reminders_sent": 0
        }

    def trigger_immediate_cycle(self) -> dict:
        """Run an immediate check across all users."""
        stats = process_reminder_cycle()
        self.last_cycle_stats = stats
        return stats

    def _run_loop(self):
        while self.running:
            try:
                stats = process_reminder_cycle()
                self.last_cycle_stats = stats
            except Exception as e:
                logger.error(f"Error in AutomatedEmailScheduler loop: {e}")
            
            # Sleep in 1-second chunks to allow rapid shutdown
            for _ in range(self.interval_seconds):
                if not self.running:
                    break
                time.sleep(1)

# Global singleton
automated_scheduler = AutomatedEmailScheduler()

if __name__ == "__main__":
    print("[HydroPulse AI] Starting Standalone Automated Reminder Scheduler...")
    automated_scheduler.start(interval_seconds=30)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopping scheduler...")
        automated_scheduler.stop()
