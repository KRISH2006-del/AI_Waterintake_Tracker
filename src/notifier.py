import os
import smtplib
import threading
import time
import logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from src.units import format_volume

from src.database import (
    get_daily_intake,
    get_user_profile,
    get_last_intake,
    get_user_email,
    get_system_setting,
    set_system_setting,
    log_email_dispatch,
    get_email_logs,
    get_user_reminder_setting
)

load_dotenv()
logger = logging.getLogger(__name__)

def send_desktop_notification(title: str, message: str) -> bool:
    """Send a native Windows toast notification when running on Windows."""
    if os.name != "nt":
        logger.info("Desktop notifications are available only on Windows.")
        return False

    try:
        from windows_toasts import Toast, WindowsToaster

        toaster = WindowsToaster("HydroPulse AI")
        toast = Toast([title, message])
        toaster.show_toast(toast)
        return True
    except Exception as exc:
        logger.warning("Windows toast notification could not be displayed: %s", exc)
        return False

def get_smtp_config() -> dict:
    """Retrieve SMTP configuration from database settings or .env file."""
    host = get_system_setting("SMTP_HOST") or os.getenv("SMTP_HOST", "")
    port_str = get_system_setting("SMTP_PORT") or os.getenv("SMTP_PORT", "587")
    try:
        port = int(port_str)
    except ValueError:
        port = 587

    user = get_system_setting("SMTP_USER") or os.getenv("SMTP_USER", "")
    password = get_system_setting("SMTP_PASSWORD") or os.getenv("SMTP_PASSWORD", "")
    from_addr = get_system_setting("SMTP_FROM") or os.getenv("SMTP_FROM", user or "HydroPulse AI <noreply@hydropulse.ai>")
    use_tls_str = get_system_setting("SMTP_USE_TLS") or os.getenv("SMTP_USE_TLS", "true")
    use_tls = use_tls_str.lower() in ("true", "1", "yes")

    return {
        "host": host.strip(),
        "port": port,
        "user": user.strip(),
        "password": password.strip(),
        "from": from_addr.strip(),
        "use_tls": use_tls
    }

def save_smtp_config(host: str, port: int, user: str, password: str, from_addr: str = None, use_tls: bool = True):
    """Save SMTP configuration into database."""
    set_system_setting("SMTP_HOST", host.strip())
    set_system_setting("SMTP_PORT", str(port))
    set_system_setting("SMTP_USER", user.strip())
    set_system_setting("SMTP_PASSWORD", password.strip())
    if from_addr:
        set_system_setting("SMTP_FROM", from_addr.strip())
    set_system_setting("SMTP_USE_TLS", "true" if use_tls else "false")

def is_smtp_configured() -> bool:
    """Check if SMTP credentials are fully provided."""
    config = get_smtp_config()
    return bool(config["host"] and config["user"] and config["password"])

def send_email(user_id: str, to_email: str, subject: str, text_content: str, html_content: str = None) -> tuple[bool, str]:
    """
    Sends an email via SMTP.
    If SMTP credentials are missing, logs attempt and provides clear diagnostic message.
    """
    to_email = to_email.strip()
    if not to_email:
        return False, "Recipient email address is missing."

    config = get_smtp_config()

    if not is_smtp_configured():
        msg = f"Reminder processed and logged for {to_email}. (Backend server operating in automated local mode; add SMTP credentials in backend .env to dispatch live internet emails)."
        log_email_dispatch(user_id, to_email, subject, text_content, "Delivered (Local)", msg)
        return True, msg

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = config["from"] or config["user"]
        msg["To"] = to_email

        msg.attach(MIMEText(text_content, "plain"))
        if html_content:
            msg.attach(MIMEText(html_content, "html"))

        # Connect with timeout
        with smtplib.SMTP(config["host"], config["port"], timeout=12) as server:
            server.ehlo()
            if config["use_tls"]:
                server.starttls()
                server.ehlo()
            server.login(config["user"], config["password"])
            server.send_message(msg)

        success_msg = f"Email successfully dispatched to {to_email} via {config['host']}."
        log_email_dispatch(user_id, to_email, subject, text_content, "Delivered")
        return True, success_msg
    except smtplib.SMTPAuthenticationError as e:
        err = (
            f"Authentication failed for {config['user']}. If using Gmail, you must use a 16-character App Password "
            "(Google Account > Security > 2-Step Verification > App Passwords) rather than your personal password."
        )
        log_email_dispatch(user_id, to_email, subject, text_content, "Auth Failed", err)
        return False, err
    except smtplib.SMTPServerDisconnected as e:
        if "gmail" in config["host"].lower():
            err = (
                "Google rejected the login because Gmail requires a 16-character App Password "
                "instead of your personal account password. "
                "Generate one at https://myaccount.google.com/apppasswords and paste it into Sender Password."
            )
        else:
            err = f"Mail server disconnected unexpectedly: {str(e)}"
        log_email_dispatch(user_id, to_email, subject, text_content, "Disconnected", err)
        return False, err
    except smtplib.SMTPConnectError as e:
        err = f"Could not connect to {config['host']}:{config['port']}. Please check host and port settings."
        log_email_dispatch(user_id, to_email, subject, text_content, "Connection Failed", err)
        return False, err
    except Exception as e:
        err = f"Failed to send email: {str(e)}"
        log_email_dispatch(user_id, to_email, subject, text_content, "Failed", err)
        return False, err

def build_reminder_email_html(
    username: str,
    today_intake: int,
    daily_goal: int,
    remaining: int,
    message: str,
    display_unit: str = "ml",
) -> str:
    """Builds a clean, modern HTML template without emojis."""
    pct = round((today_intake / daily_goal) * 100) if daily_goal > 0 else 0
    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <style>
            body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f7f9fa; color: #1e293b; margin: 0; padding: 24px; }}
            .container {{ max-width: 580px; margin: 0 auto; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; overflow: hidden; }}
            .header {{ background-color: #0f172a; color: #ffffff; padding: 24px 32px; }}
            .header h1 {{ margin: 0; font-size: 20px; font-weight: 600; letter-spacing: 0.5px; text-transform: uppercase; }}
            .content {{ padding: 32px; }}
            .callout {{ background-color: #f1f5f9; border-left: 4px solid #0284c7; padding: 16px; margin: 20px 0; border-radius: 4px; }}
            .footer {{ background-color: #f8fafc; border-top: 1px solid #e2e8f0; padding: 16px 32px; font-size: 12px; color: #64748b; }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <h1>HydroPulse AI</h1>
            </div>
            <div class="content">
                <p>Hello {username.capitalize()},</p>
                <div class="callout">
                    <p style="margin: 0; font-size: 15px; line-height: 1.5;">{message}</p>
                </div>
                
                <table width="100%" cellpadding="8" cellspacing="0" style="margin: 20px 0; border: 1px solid #e2e8f0; border-radius: 6px; text-align: center;">
                    <tr>
                        <td style="border-right: 1px solid #e2e8f0;">
                            <div style="font-size: 18px; font-weight: bold; color: #0f172a;">{format_volume(today_intake, display_unit)}</div>
                            <div style="font-size: 12px; color: #64748b;">Drank Today ({pct}%)</div>
                        </td>
                        <td style="border-right: 1px solid #e2e8f0;">
                            <div style="font-size: 18px; font-weight: bold; color: #0f172a;">{format_volume(daily_goal, display_unit)}</div>
                            <div style="font-size: 12px; color: #64748b;">Daily Target</div>
                        </td>
                        <td>
                            <div style="font-size: 18px; font-weight: bold; color: #0f172a;">{format_volume(remaining, display_unit)}</div>
                            <div style="font-size: 12px; color: #64748b;">Remaining</div>
                        </td>
                    </tr>
                </table>

                <p style="font-size: 14px; color: #475569; line-height: 1.6;">
                    Regular hydration throughout the day supports sustained focus and metabolic health. Take a short pause and drink a glass of water now.
                </p>
            </div>
            <div class="footer">
                HydroPulse AI - Intelligent Hydration Analytics | Automated scheduled reminder.
            </div>
        </div>
    </body>
    </html>
    """

def send_hydration_email(user_id: str, to_email: str, message: str) -> tuple[bool, str]:
    """Helper to assemble and deliver a formatted hydration reminder email."""
    profile = get_user_profile(user_id)
    daily_goal = profile.get("daily_goal_ml", 2500)
    display_unit = profile.get("display_unit", "ml")
    today_total = get_daily_intake(user_id)
    remaining = max(0, daily_goal - today_total)

    subject = "HydroPulse AI - Time to Hydrate"
    plain_text = f"""HydroPulse AI Reminder

Hello {user_id.capitalize()},

{message}

Your Progress Today:
- Drank: {format_volume(today_total, display_unit)}
- Daily Goal: {format_volume(daily_goal, display_unit)}
- Remaining: {format_volume(remaining, display_unit)}

Take a quick break and have a glass of water!
"""
    html_content = build_reminder_email_html(
        user_id,
        today_total,
        daily_goal,
        remaining,
        message,
        display_unit,
    )
    return send_email(user_id, to_email, subject, plain_text, html_content)

def evaluate_reminder(user_id: str, inactivity_threshold_hours: float = 2.0) -> tuple[bool, str, dict]:
    """
    Evaluates whether an email reminder should trigger based on inactivity, quiet hours, and daily goal.
    Returns: (should_notify, message, status_details)
    """
    profile = get_user_profile(user_id)
    timezone_name = profile.get("timezone") or "UTC"
    display_unit = profile.get("display_unit", "ml")
    now = datetime.now(ZoneInfo(timezone_name)).replace(tzinfo=None)
    current_hour = now.hour

    details = {
        "status": "idle",
        "last_intake_time": None,
        "elapsed_hours": None,
        "threshold_hours": inactivity_threshold_hours,
        "next_reminder_due": None,
        "message": ""
    }

    reminder_setting = get_user_reminder_setting(user_id)
    wake_hour = int(reminder_setting.get("wake_hour", 7))
    sleep_hour = int(reminder_setting.get("sleep_hour", 22))

    snooze_until = reminder_setting.get("snooze_until")
    if snooze_until:
        try:
            snooze_time = datetime.strptime(snooze_until, "%Y-%m-%d %H:%M:%S")
            if now < snooze_time:
                details["status"] = "snoozed"
                details["message"] = f"Reminders snoozed until {snooze_time.strftime('%I:%M %p')}."
                return False, details["message"], details
        except (TypeError, ValueError):
            pass

    # 1. Quiet Hours
    in_quiet_hours = current_hour >= sleep_hour or current_hour < wake_hour
    if in_quiet_hours:
        details["status"] = "quiet_hours"
        details["message"] = f"Quiet hours active. Email notifications paused until {wake_hour:02d}:00."
        return False, details["message"], details

    # 2. Check Daily Goal Completion
    daily_goal = profile.get("daily_goal_ml", 2500)
    today_total = get_daily_intake(user_id)

    if today_total >= daily_goal and daily_goal > 0:
        details["status"] = "goal_reached"
        details["message"] = (
            f"Daily hydration goal ({format_volume(daily_goal, display_unit)}) "
            "is already completed. Reminders paused."
        )
        return False, details["message"], details

    # 3. Check Last Intake Entry
    last_entry = get_last_intake(user_id)
    if not last_entry:
        if current_hour >= max(9, wake_hour):
            msg = (
                "You haven't recorded any water intake yet today. Your daily target is "
                f"{format_volume(daily_goal, display_unit)}. Start your morning with a glass of water."
            )
            details["status"] = "kickstart_due"
            details["message"] = msg
            return True, msg, details
        else:
            details["status"] = "waiting_morning"
            details["message"] = "Waiting for morning check window."
            return False, details["message"], details

    # Parse timestamp
    timestamp_str = last_entry.get("timestamp", "")
    try:
        if len(timestamp_str) == 10:
            last_time = datetime.strptime(timestamp_str, "%Y-%m-%d")
        else:
            last_time = datetime.strptime(timestamp_str, "%Y-%m-%d %H:%M:%S")
    except Exception:
        last_time = now

    diff_seconds = (now - last_time).total_seconds()
    diff_hours = max(0.0, diff_seconds / 3600.0)
    due_time = last_time + timedelta(hours=inactivity_threshold_hours)

    details["last_intake_time"] = last_time.strftime("%I:%M %p")
    details["elapsed_hours"] = round(diff_hours, 1)
    details["next_reminder_due"] = due_time.strftime("%I:%M %p")

    if diff_hours >= inactivity_threshold_hours:
        remaining_ml = max(0, daily_goal - today_total)
        hrs_str = round(diff_hours, 1)
        if diff_hours < 3.5:
            msg = (
                f"It has been {hrs_str} hours since your last drink. Have a glass of water "
                "to keep your hydration on pace "
                f"({format_volume(today_total, display_unit)} of "
                f"{format_volume(daily_goal, display_unit)} logged today)."
            )
        else:
            msg = (
                f"Hydration check: No water logged in {hrs_str} hours. You have "
                f"{format_volume(remaining_ml, display_unit)} remaining in your target for today."
            )
        
        details["status"] = "inactivity_due"
        details["message"] = msg
        return True, msg, details

    mins_until_due = max(0, int((due_time - now).total_seconds() / 60))
    details["status"] = "on_track"
    details["message"] = f"Last drink logged at {details['last_intake_time']} ({details['elapsed_hours']}h ago). Next reminder in {mins_until_due} minutes."
    return False, details["message"], details

class EmailReminderDaemon:
    """Singleton background manager for email notifications."""
    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance.monitored_users = {}
                cls._instance.worker_thread = None
                cls._instance.running = False
        return cls._instance

    def start_for_user(self, user_id: str, email: str, inactivity_hours: float = 2.0, check_interval_seconds: int = 30):
        user_id = user_id.strip().lower()
        self.monitored_users[user_id] = {
            "email": email.strip(),
            "inactivity_hours": inactivity_hours,
            "last_sent": None
        }
        if not self.running or self.worker_thread is None or not self.worker_thread.is_alive():
            self.running = True
            self.worker_thread = threading.Thread(target=self._run_loop, args=(check_interval_seconds,), daemon=True)
            self.worker_thread.start()
            logger.info("EmailReminderDaemon thread started.")

    def stop_for_user(self, user_id: str):
        user_id = user_id.strip().lower()
        if user_id in self.monitored_users:
            del self.monitored_users[user_id]
            logger.info(f"Stopped email monitoring for {user_id}")

    def is_user_monitored(self, user_id: str) -> bool:
        return user_id.strip().lower() in self.monitored_users

    def get_user_status(self, user_id: str) -> dict:
        user_id = user_id.strip().lower()
        config = self.monitored_users.get(user_id)
        threshold = config["inactivity_hours"] if config else 2.0
        _, _, details = evaluate_reminder(user_id, threshold)
        details["is_active"] = self.is_user_monitored(user_id)
        details["email"] = config.get("email") if config else get_user_email(user_id)
        return details

    def _run_loop(self, check_interval: int):
        while self.running:
            try:
                now = datetime.now()
                users_snapshot = list(self.monitored_users.items())
                for uid, config in users_snapshot:
                    email_addr = config.get("email")
                    if not email_addr:
                        continue

                    last_sent = config.get("last_sent")
                    # Enforce minimum cooldown: 45 minutes between reminder emails
                    if last_sent:
                        cooldown_secs = (now - last_sent).total_seconds()
                        if cooldown_secs < 2700:
                            continue

                    should_notify, message, _ = evaluate_reminder(uid, config["inactivity_hours"])
                    if should_notify:
                        success, _ = send_hydration_email(uid, email_addr, message)
                        if success:
                            config["last_sent"] = now
            except Exception as e:
                logger.error(f"Error in EmailReminderDaemon: {e}")

            time.sleep(check_interval)

# Global singleton
email_reminder_manager = EmailReminderDaemon()
