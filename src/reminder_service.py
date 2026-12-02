import argparse
import time
import sys
from pathlib import Path
from datetime import datetime

# Add project root to sys.path
sys.path.append(str(Path(__file__).resolve().parent.parent))

from src.notifier import send_desktop_notification, evaluate_reminder

def run_service(user_id: str, inactivity_hours: float, check_interval_seconds: int):
    print(f"[HydroPulse AI] Standalone Reminder Service started for user: {user_id}")
    print(f"[HydroPulse AI] Inactivity threshold: {inactivity_hours} hours")
    print(f"[HydroPulse AI] Check interval: {check_interval_seconds} seconds")
    print("[HydroPulse AI] Press Ctrl+C to terminate.")

    # Send initial start confirmation toast
    send_desktop_notification(
        "HydroPulse AI Reminders Active",
        f"Monitoring hydration for {user_id}. You will be alerted after {inactivity_hours} hours of inactivity."
    )

    last_notified = None

    while True:
        try:
            now = datetime.now()
            if last_notified:
                cooldown = (now - last_notified).total_seconds()
                if cooldown < 1800:
                    time.sleep(check_interval_seconds)
                    continue

            should_notify, message, details = evaluate_reminder(user_id, inactivity_hours)
            status = details.get("status")
            print(f"[{now.strftime('%H:%M:%S')}] Status: {status} | Elapsed: {details.get('elapsed_hours')} hrs")

            if should_notify:
                print(f"[{now.strftime('%H:%M:%S')}] Triggering notification: {message}")
                delivered = send_desktop_notification("HydroPulse AI Reminder", message)
                if delivered:
                    last_notified = now
                    print(f"[{now.strftime('%H:%M:%S')}] Notification successfully delivered.")

            time.sleep(check_interval_seconds)
        except KeyboardInterrupt:
            print("\n[HydroPulse AI] Reminder service stopped by user.")
            break
        except Exception as e:
            print(f"[HydroPulse AI] Error: {e}")
            time.sleep(check_interval_seconds)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="HydroPulse AI - Standalone Desktop Reminder Service")
    parser.add_argument("--user", type=str, default="default_user", help="Username to track")
    parser.add_argument("--hours", type=float, default=2.0, help="Inactivity hours before alert")
    parser.add_argument("--interval", type=int, default=30, help="Check loop interval in seconds")
    args = parser.parse_args()

    run_service(user_id=args.user, inactivity_hours=args.hours, check_interval_seconds=args.interval)
