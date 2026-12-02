import sys
import json
import os
import math
from pathlib import Path

# Add project root to sys.path
sys.path.append(str(Path(__file__).resolve().parent.parent))

import streamlit as st
import pandas as pd
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, available_timezones
from src.agent import WaterIntakeAgent
from src.database import (
    register_user,
    authenticate_user,
    log_water_intake,
    get_daily_intake,
    get_intake_history,
    get_daily_summary,
    get_user_profile,
    set_user_profile,
    update_user_email,
    is_valid_email,
    get_email_logs,
    get_user_reminder_setting,
    set_user_reminder_setting,
    update_intake_entry,
    delete_intake_entries,
    get_hydration_analytics,
    calculate_personalized_goal,
    import_intake_records,
    export_user_data,
    delete_user_account,
    create_hydration_challenge,
    join_hydration_challenge,
    get_user_challenges,
    get_challenge_progress,
)
from src.notifier import email_reminder_manager
from src.email_scheduler import automated_scheduler
from src.hydration_plan import build_hydration_plan
from src.units import (
    format_volume,
    from_milliliters,
    to_milliliters,
    VALID_DISPLAY_UNITS,
    validate_timezone,
)

APP_NAME = "HydroPulse AI"


def initialize_user_timezone(username: str) -> dict:
    profile = get_user_profile(username)
    if profile.get("timezone"):
        return profile
    detected_timezone = getattr(st.context, "timezone", None) or "UTC"
    try:
        detected_timezone = validate_timezone(detected_timezone)
    except ValueError:
        detected_timezone = "UTC"
    set_user_profile(
        username,
        int(profile.get("daily_goal_ml") or 2500),
        profile.get("weight_kg"),
        profile.get("activity_level") or "Moderate",
        profile.get("age"),
        profile.get("height_cm"),
        profile.get("climate") or "Temperate",
        int(profile.get("exercise_minutes") or 0),
        profile.get("health_notes") or "",
        detected_timezone,
        profile.get("display_unit", "ml"),
    )
    return get_user_profile(username)


st.set_page_config(
    page_title=APP_NAME,
    layout="wide",
    initial_sidebar_state="collapsed",
    page_icon=":material/water_drop:"
)

# Ensure automated background scheduler is active on server startup
if not automated_scheduler.is_running():
    automated_scheduler.start(interval_seconds=60)

# Session State Initialization
if 'authenticated' not in st.session_state:
    st.session_state.authenticated = False

if 'current_user' not in st.session_state:
    st.session_state.current_user = None

if 'agent' not in st.session_state:
    st.session_state.agent = WaterIntakeAgent()

if 'latest_analysis' not in st.session_state:
    st.session_state.latest_analysis = None

# --- AUTHENTICATION SCREEN ---
if not st.session_state.authenticated:
    st.title(APP_NAME)
    st.caption("Intelligent Hydration Tracking and Wellness Analytics")
    st.write("Sign in to your account or register to manage your personal hydration goals and automated email reminders.")

    login_tab, register_tab = st.tabs(["Sign In", "Create Account"])

    with login_tab:
        st.subheader("Account Sign In")
        with st.form("login_form"):
            login_user = st.text_input("Username").strip()
            login_pwd = st.text_input("Password", type="password")
            submitted_login =             st.form_submit_button("Sign In", width="stretch")

            if submitted_login:
                if not login_user or not login_pwd:
                    st.error("Both username and password are required.")
                else:
                    if authenticate_user(login_user, login_pwd):
                        st.session_state.authenticated = True
                        st.session_state.current_user = login_user
                        st.session_state.latest_analysis = None
                        st.success(f"Authenticated as {login_user}.")
                        st.rerun()
                    else:
                        st.error("Invalid credentials. Please verify username and password.")

    with register_tab:
        st.subheader("Register New Account")
        with st.form("register_form"):
            reg_user = st.text_input("Choose Username").strip()
            reg_email = st.text_input("Email Address (for automated reminders)").strip()
            reg_pwd = st.text_input("Choose Password (minimum 4 characters)", type="password")
            
            st.markdown("**Personal Baseline (Optional)**")
            r_col1, r_col2 = st.columns(2)
            with r_col1:
                reg_weight = st.number_input("Weight (kg)", min_value=30.0, max_value=200.0, value=70.0, step=1.0)
            with r_col2:
                reg_activity = st.selectbox("Activity Level", ["Sedentary", "Moderate", "Active", "Very Active"], index=1)

            activity_boost = {"Sedentary": 0, "Moderate": 250, "Active": 500, "Very Active": 800}
            recommended_target = int(reg_weight * 35 + activity_boost.get(reg_activity, 0))
            reg_goal = st.number_input("Target Daily Intake (ml)", min_value=500, max_value=8000, value=recommended_target, step=100)

            submitted_reg =             st.form_submit_button("Create Account", width="stretch")
            if submitted_reg:
                if not reg_user or not reg_pwd:
                    st.error("Username and password are required.")
                elif len(reg_pwd) < 4:
                    st.error("Password must be at least 4 characters long.")
                elif reg_email and not is_valid_email(reg_email):
                    st.error("Please enter a valid email address.")
                else:
                    success, msg = register_user(
                        username=reg_user,
                        password=reg_pwd,
                        email=reg_email,
                        daily_goal_ml=reg_goal,
                        weight_kg=reg_weight,
                        activity_level=reg_activity,
                        timezone_name=getattr(st.context, "timezone", None),
                    )
                    if success:
                        st.session_state.authenticated = True
                        st.session_state.current_user = reg_user
                        st.session_state.latest_analysis = None
                        st.success("Account created successfully.")
                        st.rerun()
                    else:
                        st.error(msg)
    st.stop()

# --- AUTHENTICATED WORKSPACE ---
current_user = st.session_state.current_user
user_profile = initialize_user_timezone(current_user)
user_email = user_profile.get("email", "")

with st.sidebar:
    st.title(APP_NAME)
    st.caption(f"Signed in as {current_user}")
    if user_email:
        st.caption(user_email)
    else:
        st.caption("Add an email address in settings to receive reminders.")

    if st.button("Sign out", width="stretch"):
        st.session_state.authenticated = False
        st.session_state.current_user = None
        st.session_state.latest_analysis = None
        st.rerun()

st.title("Hydration dashboard")
st.caption("Track today's intake, review your progress, and manage preferences.")
current_view = st.segmented_control(
    "Dashboard section",
    ["Today", "History and trends", "Challenges", "Settings"],
    default="Today",
    key="dashboard_section",
)

profile = user_profile
user_timezone = ZoneInfo(profile.get("timezone") or "UTC")
display_unit = profile.get("display_unit", "ml")
local_now = datetime.now(user_timezone)
daily_goal = int(profile.get("daily_goal_ml") or 2500)
today_date = local_now.strftime("%Y-%m-%d")
today_intake = get_daily_intake(current_user, date_str=today_date)
progress_ratio = min(1.0, today_intake / daily_goal) if daily_goal > 0 else 0.0
pct = round((today_intake / daily_goal) * 100) if daily_goal > 0 else 0
remaining = max(0, daily_goal - today_intake)

if current_view == "Today":
    st.subheader(f"Welcome, {current_user.capitalize()}")
    st.caption(local_now.strftime("%A, %B %d"))
    public_api_url = os.getenv("PUBLIC_API_BASE_URL", "http://localhost:8000").rstrip("/")
    st.link_button(
        "Open offline logging app",
        f"{public_api_url}/mobile/",
        icon=":material/smartphone:",
    )

    with st.grid(4, min_column_width=240, gap="medium"):
        st.metric("Today's intake", format_volume(today_intake, display_unit), border=True)
        st.metric("Daily goal", format_volume(daily_goal, display_unit), border=True)
        st.metric("Remaining", format_volume(remaining, display_unit), border=True)
        st.metric("Goal progress", f"{pct}%", border=True)

    st.progress(progress_ratio, text=f"{pct}% of your daily goal")
    if today_intake >= daily_goal:
        st.success("Daily goal reached", icon=":material/check_circle:")
    elif pct >= 60:
        st.info("Your intake is progressing toward today's goal.", icon=":material/info:")
    else:
        st.caption("Log drinks as you go to keep your progress up to date.")

    reminder_preferences = get_user_reminder_setting(current_user)
    pacing_plan = build_hydration_plan(
        daily_goal,
        today_intake,
        int(reminder_preferences.get("wake_hour", 7)),
        int(reminder_preferences.get("sleep_hour", 22)),
        local_now,
    )
    with st.container(border=True):
        st.subheader("Today's pacing plan")
        st.caption(
            f"An even pace is about "
            f"{format_volume(pacing_plan['even_pacing_ml_per_hour'], display_unit)} "
            "per waking hour. This is a guide, not a medical recommendation."
        )
        if pacing_plan["status"] == "before_wake":
            st.info(
                f"Your plan starts at {pacing_plan['next_checkpoint'].strftime('%I:%M %p').lstrip('0')}."
            )
        elif pacing_plan["status"] == "window_complete":
            st.caption("Your planned waking window has ended.")
        elif pacing_plan["status"] == "behind":
            st.info(
                "Your intake is below an even pace for this point in the day. "
                "Continue at a comfortable pace; do not try to make up missed amounts quickly."
            )
        elif pacing_plan["status"] == "ahead":
            st.caption("Your intake is ahead of an even pace for this point in the day.")
        else:
            st.caption("Your intake is close to an even pace for this point in the day.")
        if pacing_plan["status"] not in ("before_wake", "window_complete"):
            st.caption(
                f"Expected by now: {format_volume(pacing_plan['expected_by_now_ml'], display_unit)}. "
                f"Next check-in: {pacing_plan['next_checkpoint'].strftime('%I:%M %p').lstrip('0')}."
            )

    reminder_status = email_reminder_manager.get_user_status(current_user)
    if reminder_status.get("status") in ("inactivity_due", "kickstart_due"):
        st.warning(reminder_status.get("message", "It may be time for a drink."))

    log_col, coach_col = st.columns([3, 2], vertical_alignment="top")
    with log_col:
        with st.container(border=True):
            st.subheader("Log a drink")
            st.caption("Choose a quick water amount or enter a custom beverage.")
            with st.container(horizontal=True):
                for amount, label in [
                    (150, "Small glass"),
                    (250, "Glass"),
                    (500, "Bottle"),
                    (750, "Large bottle"),
                ]:
                    if st.button(
                        f"{format_volume(amount, display_unit)}\n{label}",
                        key=f"quick_log_{amount}",
                        width="stretch",
                    ):
                        log_water_intake(current_user, amount, beverage_type="Water")
                        updated_total = get_daily_intake(current_user, date_str=today_date)
                        st.session_state.latest_analysis = st.session_state.agent.analyze_intake(
                            intake_ml=amount,
                            total_daily_ml=updated_total,
                            daily_goal_ml=daily_goal,
                            beverage_type="Water",
                            recent_context=f"Today's intake is {updated_total} ml.",
                            health_context=profile.get("health_notes", ""),
                            display_unit=display_unit,
                            timezone_name=profile.get("timezone", "UTC"),
                        )
                        st.rerun()

            with st.form("custom_entry_form", clear_on_submit=True):
                st.markdown("**Custom drink**")
                input_col, beverage_col = st.columns(2)
                with input_col:
                    input_step = max(0.1, from_milliliters(50, display_unit))
                    custom_ml = st.number_input(
                        f"Amount ({display_unit})",
                        min_value=round(from_milliliters(50, display_unit), 1),
                        max_value=round(from_milliliters(2500, display_unit), 1),
                        value=round(from_milliliters(250, display_unit), 1),
                        step=round(input_step, 1),
                    )
                with beverage_col:
                    beverage_choice = st.selectbox(
                        "Beverage",
                        [
                            "Water",
                            "Electrolyte Solution",
                            "Green Tea",
                            "Black Tea / Coffee",
                            "Juice",
                            "Smoothie",
                            "Other",
                        ],
                    )
                submit_custom = st.form_submit_button(
                    "Record drink",
                    width="stretch",
                )
                if submit_custom:
                    custom_intake_ml = to_milliliters(custom_ml, display_unit)
                    log_water_intake(
                        current_user,
                        custom_intake_ml,
                        beverage_type=beverage_choice,
                    )
                    updated_total = get_daily_intake(current_user, date_str=today_date)
                    st.session_state.latest_analysis = st.session_state.agent.analyze_intake(
                        intake_ml=custom_intake_ml,
                        total_daily_ml=updated_total,
                        daily_goal_ml=daily_goal,
                        beverage_type=beverage_choice,
                        recent_context=f"Today's intake is {updated_total} ml.",
                        health_context=profile.get("health_notes", ""),
                        display_unit=display_unit,
                        timezone_name=profile.get("timezone", "UTC"),
                    )
                    st.rerun()

    with coach_col:
        with st.container(border=True):
            st.subheader("Hydration coach")
            if st.session_state.latest_analysis:
                st.info(
                    st.session_state.latest_analysis,
                    title="Personalized guidance",
                    icon=":material/lightbulb:",
                )
            else:
                st.info(
                    "Log a drink to receive personalized guidance based on your progress.",
                    title="Your hydration coach",
                    icon=":material/lightbulb:",
                )
            coach_button_label = (
                "Refresh guidance"
                if st.session_state.latest_analysis
                else "Get coach guidance"
            )
            if st.button(coach_button_label, width="stretch"):
                st.session_state.latest_analysis = st.session_state.agent.analyze_intake(
                    intake_ml=0,
                    total_daily_ml=today_intake,
                    daily_goal_ml=daily_goal,
                    beverage_type="Water",
                    recent_context=f"Today's intake is {today_intake} ml.",
                    health_context=profile.get("health_notes", ""),
                    display_unit=display_unit,
                    timezone_name=profile.get("timezone", "UTC"),
                )
                st.rerun()

    recent_records = get_intake_history(current_user, limit=5)
    with st.container(border=True):
        st.subheader("Recent drinks")
        if recent_records:
            recent_df = pd.DataFrame(
                recent_records,
                columns=["Entry ID", "Amount (ml)", "Beverage", "Date and time"],
            )
            recent_df["Date and time"] = pd.to_datetime(
                recent_df["Date and time"],
                errors="coerce",
            )
            amount_column = f"Amount ({display_unit})"
            recent_df[amount_column] = recent_df["Amount (ml)"].map(
                lambda value: from_milliliters(value, display_unit)
            )
            st.dataframe(
                recent_df[["Date and time", "Beverage", amount_column]],
                column_config={
                    "Date and time": st.column_config.DatetimeColumn(
                        "Date and time",
                        format="MMM D, YYYY h:mm a",
                    ),
                    amount_column: st.column_config.NumberColumn(
                        "Amount",
                        format="%d" if display_unit == "ml" else "%.1f",
                    ),
                },
                hide_index=True,
                alt="Your five most recently logged drinks",
            )
        else:
            st.caption("No drinks logged yet today. Use the controls above to add one.")

elif current_view == "History and trends":
    st.subheader("History and trends")
    period = st.segmented_control(
        "Show data for",
        ["7 days", "30 days", "90 days"],
        default="7 days",
        key="analytics_period",
    )
    period_days = {"7 days": 7, "30 days": 30, "90 days": 90}.get(period, 7)
    analytics = get_hydration_analytics(current_user, days=period_days)
    daily_summary = get_daily_summary(current_user, days=period_days)

    with st.grid(4, min_column_width=240, gap="medium"):
        st.metric(
            "Current goal streak",
            f"{analytics['current_streak']} days",
            border=True,
        )
        st.metric(
            "Longest streak",
            f"{analytics['longest_streak']} days",
            border=True,
        )
        st.metric(
            "Average on logged days",
            format_volume(analytics["average_ml"], display_unit),
            border=True,
        )
        st.metric(
            "Days at goal",
            str(analytics["goal_completion_days"]),
            border=True,
        )

    with st.container(border=True):
        st.subheader("Daily intake")
        if daily_summary:
            trend_df = pd.DataFrame(
                daily_summary,
                columns=["Date", "Intake (ml)"],
            )
            intake_column = f"Intake ({display_unit})"
            trend_df[intake_column] = trend_df.pop("Intake (ml)").map(
                lambda value: from_milliliters(value, display_unit)
            )
            st.bar_chart(
                trend_df,
                x="Date",
                y=intake_column,
                alt="Daily hydration intake over the selected period",
            )
            st.caption(
                f"Your daily goal is {format_volume(daily_goal, display_unit)}."
            )
        else:
            st.caption("No intake data is available for this period.")

    chart_col, beverage_col = st.columns(2, vertical_alignment="top")
    with chart_col:
        with st.container(border=True):
            st.subheader("Intake by hour")
            if analytics["hourly"]:
                hourly_df = pd.DataFrame(analytics["hourly"]).rename(
                    columns={"hour": "Hour", "total_ml": "Intake (ml)"}
                )
                intake_column = f"Intake ({display_unit})"
                hourly_df[intake_column] = hourly_df.pop("Intake (ml)").map(
                    lambda value: from_milliliters(value, display_unit)
                )
                hourly_df["Hour"] = hourly_df["Hour"].map(
                    lambda hour: datetime.strptime(
                        f"{int(hour):02d}:00",
                        "%H:%M",
                    ).strftime("%I %p").lstrip("0")
                )
                st.bar_chart(
                    hourly_df,
                    x="Hour",
                    y=intake_column,
                    alt="Logged beverage volume by hour of day",
                )
            else:
                st.caption("Hourly trends will appear after you log drinks.")

    with beverage_col:
        with st.container(border=True):
            st.subheader("Beverages")
            if analytics["beverages"]:
                beverage_df = pd.DataFrame(analytics["beverages"]).rename(
                    columns={
                        "beverage": "Beverage",
                        "total_ml": "Intake (ml)",
                    }
                )
                intake_column = f"Intake ({display_unit})"
                beverage_df[intake_column] = beverage_df.pop("Intake (ml)").map(
                    lambda value: from_milliliters(value, display_unit)
                )
                st.bar_chart(
                    beverage_df,
                    x="Beverage",
                    y=intake_column,
                    horizontal=True,
                    alt="Total logged volume by beverage type",
                )
            else:
                st.caption("Beverage breakdowns will appear after you log drinks.")

    achievements = []
    if today_intake >= daily_goal:
        achievements.append("Daily goal reached")
    if analytics["current_streak"] >= 3:
        achievements.append("Three-day streak")
    if analytics["current_streak"] >= 7:
        achievements.append("Seven-day streak")
    if analytics["goal_completion_days"] >= 10:
        achievements.append("Ten goal days")
    with st.container(border=True):
        st.subheader("Milestones")
        if achievements:
            st.caption("  |  ".join(achievements))
        else:
            st.caption("Reach your daily goal to start building milestones.")

    weekly_rows = get_daily_summary(current_user, days=14)
    if weekly_rows:
        weekly_totals = {date: int(total) for date, total in weekly_rows}
        current_week_dates = [
            (local_now.date() - timedelta(days=offset)).isoformat()
            for offset in range(6, -1, -1)
        ]
        previous_week_dates = [
            (local_now.date() - timedelta(days=offset)).isoformat()
            for offset in range(13, 6, -1)
        ]
        current_week = [weekly_totals.get(date, 0) for date in current_week_dates]
        previous_week = [weekly_totals.get(date, 0) for date in previous_week_dates]
        completed_days = sum(total >= daily_goal for total in current_week)
        average_ml = round(sum(current_week) / len(current_week))
        previous_average_ml = sum(previous_week) / len(previous_week)
        average_change = (
            round((average_ml - previous_average_ml) / previous_average_ml * 100)
            if previous_average_ml
            else None
        )
        best_day = max(current_week_dates, key=lambda date: weekly_totals.get(date, 0))
        report_text = (
            f"HydroPulse weekly summary for {current_week_dates[0]} to "
            f"{current_week_dates[-1]}\n"
            f"Days at your goal: {completed_days} of 7\n"
            f"Average daily intake: {format_volume(average_ml, display_unit)}\n"
            f"Best day: {best_day} "
            f"({format_volume(weekly_totals.get(best_day, 0), display_unit)})\n"
        )
        if average_change is not None:
            report_text += (
                f"Average versus the previous week: {average_change:+d}%\n"
            )
        with st.container(border=True):
            st.subheader("Weekly insights")
            st.write(
                f"You reached your goal on {completed_days} of the last 7 days. "
                f"Your average intake was {format_volume(average_ml, display_unit)} per day."
            )
            st.caption(
                f"Your highest logged day was {best_day} with "
                f"{format_volume(weekly_totals.get(best_day, 0), display_unit)}."
            )
            if average_change is not None:
                st.caption(
                    f"Your 7-day average changed by {average_change:+d}% "
                    "compared with the previous 7 days."
                )
            st.download_button(
                "Download weekly summary",
                report_text.encode("utf-8"),
                file_name="hydropulse-weekly-summary.txt",
                mime="text/plain",
            )

    with st.container(border=True):
        st.subheader("Hydration history")
        history_records = get_intake_history(current_user, limit=100)
        if history_records:
            history_df = pd.DataFrame(
                history_records,
                columns=["Entry ID", "Amount (ml)", "Beverage", "Date and time"],
            )
            amount_column = f"Amount ({display_unit})"
            export_df = history_df[["Date and time", "Beverage", "Amount (ml)"]].copy()
            export_df["Amount (ml)"] = export_df["Amount (ml)"].map(
                lambda value: from_milliliters(value, display_unit)
            )
            export_df = export_df.rename(columns={"Amount (ml)": amount_column})
            st.download_button(
                "Download history as CSV",
                export_df.to_csv(index=False).encode("utf-8"),
                file_name=f"{current_user}_hydration_history.csv",
                mime="text/csv",
                width="content",
            )

            editor_df = pd.DataFrame(
                {
                    "Entry ID": history_df["Entry ID"].astype("int64"),
                    "Date and time": pd.to_datetime(
                        history_df["Date and time"],
                        errors="coerce",
                    ),
                    "Beverage": history_df["Beverage"].astype("string"),
                    amount_column: history_df["Amount (ml)"].map(
                        lambda value: from_milliliters(value, display_unit)
                    ),
                    "Delete": pd.Series(False, index=history_df.index, dtype="bool"),
                }
            )
            edited_df = st.data_editor(
                editor_df,
                key="hydration_history_editor",
                num_rows="fixed",
                hide_index=True,
                disabled=["Entry ID"],
                column_config={
                    "Entry ID": None,
                    "Date and time": st.column_config.DatetimeColumn(
                        "Date and time",
                        format="MMM D, YYYY h:mm a",
                    ),
                    "Beverage": st.column_config.TextColumn("Beverage"),
                    amount_column: st.column_config.NumberColumn(
                        amount_column,
                        min_value=round(from_milliliters(1, display_unit), 1),
                        max_value=round(from_milliliters(10000, display_unit), 1),
                        step=max(0.1, round(from_milliliters(50, display_unit), 1)),
                    ),
                    "Delete": st.column_config.CheckboxColumn("Delete"),
                },
                alt="Edit beverage, amount, or timestamp, or mark entries for deletion",
            )

            if st.button("Save history changes", width="stretch"):
                originals = {
                    int(row["Entry ID"]): row
                    for _, row in history_df.iterrows()
                }
                delete_ids = []
                updates = []
                changed_count = 0
                try:
                    for _, edited_row in edited_df.iterrows():
                        entry_id = int(edited_row["Entry ID"])
                        original = originals[entry_id]
                        if bool(edited_row["Delete"]):
                            delete_ids.append(entry_id)
                            continue

                        edited_timestamp = edited_row["Date and time"]
                        if pd.isna(edited_timestamp):
                            raise ValueError("A date and time value is missing.")
                        timestamp_text = edited_timestamp.strftime("%Y-%m-%d %H:%M:%S")
                        volume = to_milliliters(
                            edited_row[amount_column],
                            display_unit,
                        )
                        beverage = str(edited_row["Beverage"]).strip()
                        if volume <= 0 or not beverage:
                            raise ValueError("Volume must be positive and beverage cannot be empty.")

                        original_timestamp = pd.to_datetime(
                            original["Date and time"],
                            errors="coerce",
                        )
                        original_timestamp_text = (
                            original_timestamp.strftime("%Y-%m-%d %H:%M:%S")
                            if not pd.isna(original_timestamp)
                            else ""
                        )
                        if (
                            volume != int(original["Amount (ml)"])
                            or beverage != str(original["Beverage"])
                            or timestamp_text != original_timestamp_text
                        ):
                            updates.append(
                                (entry_id, volume, beverage, timestamp_text)
                            )

                    for entry_id, volume, beverage, timestamp_text in updates:
                        if update_intake_entry(
                            entry_id,
                            current_user,
                            volume,
                            beverage,
                            timestamp_text,
                        ):
                            changed_count += 1
                    deleted_count = delete_intake_entries(delete_ids, current_user)
                except (KeyError, TypeError, ValueError) as exc:
                    st.error(f"Could not save history changes: {exc}")
                else:
                    st.success(
                        f"Saved {changed_count} change(s) and removed {deleted_count} entry(ies)."
                    )
                    st.rerun()
        else:
            st.caption("Your logged drinks will appear here.")

elif current_view == "Challenges":
    st.subheader("Private hydration challenges")
    st.caption(
        "Join with a private invite code. Members see only display names and "
        "goal-progress percentages, never drink amounts or profile details."
    )
    with st.container(border=True):
        st.markdown("#### Create a challenge")
        with st.form("create_challenge_form"):
            challenge_name = st.text_input("Challenge name", max_chars=60)
            challenge_display_name = st.text_input(
                "Your display name",
                value=current_user.capitalize(),
                max_chars=24,
            )
            challenge_duration = st.selectbox(
                "Duration",
                [7, 14, 30],
                format_func=lambda days: f"{days} days",
            )
            create_challenge = st.form_submit_button(
                "Create private challenge",
                width="stretch",
            )
            if create_challenge:
                try:
                    created_challenge = create_hydration_challenge(
                        current_user,
                        challenge_name,
                        challenge_display_name,
                        challenge_duration,
                    )
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.session_state["created_challenge_invite"] = created_challenge["invite_code"]
                    st.success("Challenge created. Share its invite code with people you trust.")
                    st.rerun()

        if st.session_state.get("created_challenge_invite"):
            st.code(st.session_state["created_challenge_invite"], language=None)

    with st.container(border=True):
        st.markdown("#### Join a challenge")
        with st.form("join_challenge_form"):
            invite_code = st.text_input("Invite code", max_chars=32)
            join_display_name = st.text_input(
                "Your challenge display name",
                value=current_user.capitalize(),
                max_chars=24,
            )
            join_challenge = st.form_submit_button(
                "Join private challenge",
                width="stretch",
            )
            if join_challenge:
                try:
                    joined = join_hydration_challenge(
                        current_user,
                        invite_code,
                        join_display_name,
                    )
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    if joined:
                        st.success("You joined the challenge.")
                        st.rerun()
                    else:
                        st.error("That invite code is invalid or the challenge has ended.")

    user_challenges = get_user_challenges(current_user)
    if user_challenges:
        for challenge in user_challenges:
            with st.container(border=True):
                st.markdown(f"#### {challenge['name']}")
                st.caption(
                    f"{challenge['start_date']} to {challenge['end_date']} · "
                    f"{'Active' if challenge['active'] else 'Completed'} · "
                    f"Invite code: {challenge['invite_code']}"
                )
                progress = get_challenge_progress(current_user, challenge["id"])
                progress_df = pd.DataFrame(progress)
                if not progress_df.empty:
                    st.dataframe(
                        progress_df.rename(
                            columns={
                                "display_name": "Display name",
                                "goal_progress_pct": "Goal progress (%)",
                            }
                        ),
                        column_config={
                            "Goal progress (%)": st.column_config.ProgressColumn(
                                "Goal progress",
                                min_value=0,
                                max_value=100,
                                format="%.1f%%",
                            )
                        },
                        hide_index=True,
                        alt="Private challenge progress by participant",
                    )
    else:
        st.caption("Create a challenge or enter an invite code to get started.")

else:
    st.subheader("Settings")
    st.caption("Manage your profile, hydration target, and reminder schedule.")
    profile_col, reminder_col = st.columns(2, vertical_alignment="top")

    with profile_col:
        with st.container(border=True):
            st.markdown("#### Regional display")
            timezone_options = sorted(available_timezones())
            current_timezone = profile.get("timezone", "UTC")
            timezone_index = (
                timezone_options.index(current_timezone)
                if current_timezone in timezone_options
                else timezone_options.index("UTC")
            )
            current_unit = profile.get("display_unit", "ml")
            unit_index = (
                VALID_DISPLAY_UNITS.index(current_unit)
                if current_unit in VALID_DISPLAY_UNITS
                else 0
            )
            with st.form("regional_settings_form"):
                new_timezone = st.selectbox(
                    "Time zone",
                    timezone_options,
                    index=timezone_index,
                    help="Used for daily summaries and scheduled reminder quiet hours.",
                )
                new_display_unit = st.selectbox(
                    "Volume display unit",
                    VALID_DISPLAY_UNITS,
                    index=unit_index,
                )
                save_regional = st.form_submit_button(
                    "Save regional settings",
                    width="stretch",
                )
                if save_regional:
                    set_user_profile(
                        current_user,
                        int(profile.get("daily_goal_ml") or 2500),
                        profile.get("weight_kg"),
                        profile.get("activity_level") or "Moderate",
                        profile.get("age"),
                        profile.get("height_cm"),
                        profile.get("climate") or "Temperate",
                        int(profile.get("exercise_minutes") or 0),
                        profile.get("health_notes") or "",
                        new_timezone,
                        new_display_unit,
                    )
                    st.success("Regional settings saved.")
                    st.rerun()

        with st.container(border=True):
            st.markdown("#### Profile and daily goal")
            activity_levels = ["Sedentary", "Moderate", "Active", "Very Active"]
            current_activity = profile.get("activity_level") or "Moderate"
            activity_index = (
                activity_levels.index(current_activity)
                if current_activity in activity_levels
                else 1
            )
            climate_options = ["Temperate", "Hot", "Very Hot", "Cold"]
            current_climate = profile.get("climate") or "Temperate"
            climate_index = (
                climate_options.index(current_climate)
                if current_climate in climate_options
                else 0
            )

            with st.form("profile_settings_form"):
                new_email = st.text_input("Reminder email", value=user_email).strip()
                new_weight = st.number_input(
                    "Weight (kg)",
                    min_value=30.0,
                    max_value=200.0,
                    value=float(profile.get("weight_kg") or 70.0),
                    step=1.0,
                )
                new_activity = st.selectbox(
                    "Activity level",
                    activity_levels,
                    index=activity_index,
                )
                age = st.number_input(
                    "Age",
                    min_value=12,
                    max_value=100,
                    value=int(profile.get("age") or 30),
                )
                height_cm = st.number_input(
                    "Height (cm)",
                    min_value=120.0,
                    max_value=220.0,
                    value=float(profile.get("height_cm") or 170.0),
                    step=1.0,
                )
                climate = st.selectbox(
                    "Climate",
                    climate_options,
                    index=climate_index,
                )
                exercise_minutes = st.number_input(
                    "Daily exercise (minutes)",
                    min_value=0,
                    max_value=300,
                    value=int(profile.get("exercise_minutes") or 0),
                    step=10,
                )
                health_notes = st.text_area(
                    "Health considerations",
                    value=profile.get("health_notes") or "",
                )
                suggested_goal = calculate_personalized_goal(
                    new_weight,
                    new_activity,
                    climate,
                    exercise_minutes,
                )
                st.caption(
                    f"Suggested starting target: "
                    f"{format_volume(suggested_goal, display_unit)}/day. "
                    "Adjust with your healthcare professional if you have medical restrictions."
                )
                new_goal = st.number_input(
                    f"Daily goal ({display_unit})",
                    min_value=round(from_milliliters(500, display_unit), 1),
                    max_value=round(from_milliliters(8000, display_unit), 1),
                    value=round(
                        from_milliliters(
                            int(profile.get("daily_goal_ml") or 2500),
                            display_unit,
                        ),
                        1,
                    ),
                    step=max(0.1, round(from_milliliters(100, display_unit), 1)),
                )
                save_profile = st.form_submit_button(
                    "Save profile",
                    width="stretch",
                )
                if save_profile:
                    if new_email and not is_valid_email(new_email):
                        st.error("Enter a valid email address.")
                    else:
                        set_user_profile(
                            current_user,
                            to_milliliters(new_goal, display_unit),
                            float(new_weight),
                            new_activity,
                            int(age),
                            float(height_cm),
                            climate,
                            int(exercise_minutes),
                            health_notes.strip(),
                            profile.get("timezone", "UTC"),
                            display_unit,
                        )
                        if new_email != user_email:
                            update_user_email(current_user, new_email)
                        st.success("Profile saved.")
                        st.rerun()

    with reminder_col:
        with st.container(border=True):
            st.markdown("#### Email reminders")
            reminder_settings = get_user_reminder_setting(current_user)
            if not user_email:
                st.info(
                    "Add a reminder email in your profile to receive scheduled emails.",
                    title="Email address required",
                )
            with st.form("reminder_settings_form"):
                if user_email:
                    reminder_enabled = st.checkbox(
                        "Enable automated reminders",
                        value=bool(reminder_settings.get("enabled", True)),
                    )
                else:
                    reminder_enabled = bool(reminder_settings.get("enabled", True))
                    st.caption(
                        "Reminder preferences will take effect after an email address is added."
                    )
                inactivity_hours = st.select_slider(
                    "Remind after inactivity",
                    options=[0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0],
                    value=float(reminder_settings.get("inactivity_hours", 2.0)),
                    format_func=lambda value: f"{value:g} hours",
                )
                wake_hour = st.slider(
                    "Wake-up time",
                    min_value=4,
                    max_value=12,
                    value=int(reminder_settings.get("wake_hour", 7)),
                    format="%d:00",
                )
                sleep_hour = st.slider(
                    "Quiet hours start",
                    min_value=19,
                    max_value=23,
                    value=int(reminder_settings.get("sleep_hour", 22)),
                    format="%d:00",
                )
                travel_mode = st.checkbox(
                    "Travel mode",
                    value=bool(reminder_settings.get("travel_mode", False)),
                )
                save_reminders = st.form_submit_button(
                    "Save reminder settings",
                    width="stretch",
                )
                if save_reminders:
                    set_user_reminder_setting(
                        current_user,
                        reminder_enabled,
                        inactivity_hours,
                        wake_hour,
                        sleep_hour,
                        reminder_settings.get("weekday_start", ""),
                        reminder_settings.get("weekday_end", ""),
                        reminder_settings.get("snooze_until"),
                        travel_mode,
                    )
                    st.success("Reminder settings saved.")

            with st.form("reminder_snooze_form"):
                snooze_minutes = st.selectbox(
                    "Pause reminders",
                    [0, 30, 60, 120, 240],
                    format_func=lambda value: (
                        "Clear pause" if value == 0 else f"{value} minutes"
                    ),
                )
                save_snooze = st.form_submit_button(
                    "Update pause",
                    width="stretch",
                )
                if save_snooze:
                    snooze_until = (
                        (
                            datetime.now(user_timezone)
                            + timedelta(minutes=snooze_minutes)
                        ).replace(tzinfo=None).strftime(
                            "%Y-%m-%d %H:%M:%S"
                        )
                        if snooze_minutes
                        else None
                    )
                    set_user_reminder_setting(
                        current_user,
                        bool(reminder_settings.get("enabled", True)),
                        float(reminder_settings.get("inactivity_hours", 2.0)),
                        int(reminder_settings.get("wake_hour", 7)),
                        int(reminder_settings.get("sleep_hour", 22)),
                        reminder_settings.get("weekday_start", ""),
                        reminder_settings.get("weekday_end", ""),
                        snooze_until,
                        bool(reminder_settings.get("travel_mode", False)),
                    )
                    st.success("Reminder pause updated.")
                    st.rerun()

            reminder_status = email_reminder_manager.get_user_status(current_user)
            if reminder_settings.get("enabled", True) and user_email:
                st.caption(f"Recipient: {user_email}")
                if reminder_status.get("next_reminder_due"):
                    st.caption(
                        f"Next reminder due: {reminder_status['next_reminder_due']}"
                    )
            elif not reminder_settings.get("enabled", True):
                st.caption("Automated reminders are paused.")

    with st.container(border=True):
        st.subheader("Import health records")
        st.caption(
            "Import a CSV exported from Apple Health or Google Health. "
            "Choose the matching columns before importing; exact duplicate entries are skipped."
        )
        health_provider = st.selectbox(
            "CSV source",
            ["Apple Health export", "Google Health export", "Other CSV"],
            key="health_csv_provider",
        )
        health_file = st.file_uploader(
            "Choose a health export CSV",
            type=["csv"],
            key="health_csv_file",
        )
        if health_file is not None:
            if health_file.size > 10 * 1024 * 1024:
                st.error("The CSV must be 10 MB or smaller.")
            else:
                try:
                    import_df = pd.read_csv(health_file)
                except (pd.errors.ParserError, UnicodeDecodeError, ValueError) as exc:
                    st.error(f"Could not read the CSV: {exc}")
                    import_df = pd.DataFrame()
                if not import_df.empty:
                    if len(import_df) > 5000:
                        st.error("Import up to 5,000 rows at a time.")
                    else:
                        csv_columns = [str(column) for column in import_df.columns]

                        def suggested_column(terms: tuple[str, ...]) -> int:
                            return next(
                                (
                                    index
                                    for index, column in enumerate(csv_columns)
                                    if any(term in column.lower() for term in terms)
                                ),
                                0,
                            )

                        with st.form("health_csv_import_form"):
                            timestamp_column = st.selectbox(
                                "Date and time column",
                                csv_columns,
                                index=suggested_column(("time", "date")),
                            )
                            amount_column = st.selectbox(
                                "Volume column",
                                csv_columns,
                                index=suggested_column(("amount", "volume", "intake", "water")),
                            )
                            beverage_options = ["Use Water"] + csv_columns
                            beverage_column = st.selectbox(
                                "Beverage column",
                                beverage_options,
                                index=(
                                    1 + suggested_column(("beverage", "drink", "type"))
                                    if any(
                                        term in csv_columns[
                                            suggested_column(("beverage", "drink", "type"))
                                        ].lower()
                                        for term in ("beverage", "drink", "type")
                                    )
                                    else 0
                                ),
                            )
                            import_unit = st.selectbox(
                                "Volume unit in this file",
                                VALID_DISPLAY_UNITS,
                                index=0,
                            )
                            submit_import = st.form_submit_button(
                                "Import records",
                                width="stretch",
                            )
                            if submit_import:
                                records = []
                                invalid_rows = []
                                for row_index, row in import_df.iterrows():
                                    amount = pd.to_numeric(
                                        row[amount_column],
                                        errors="coerce",
                                    )
                                    timestamp_value = pd.to_datetime(
                                        row[timestamp_column],
                                        errors="coerce",
                                    )
                                    if (
                                        pd.isna(amount)
                                        or not math.isfinite(float(amount))
                                        or pd.isna(timestamp_value)
                                    ):
                                        invalid_rows.append(int(row_index) + 2)
                                        continue
                                    intake_ml = to_milliliters(float(amount), import_unit)
                                    if not 0 < intake_ml <= 10000:
                                        invalid_rows.append(int(row_index) + 2)
                                        continue
                                    beverage = (
                                        "Water"
                                        if beverage_column == "Use Water"
                                        else str(row[beverage_column]).strip()
                                    )
                                    if not beverage or beverage.lower() == "nan":
                                        beverage = "Water"
                                    records.append(
                                        {
                                            "intake_ml": intake_ml,
                                            "beverage_type": beverage,
                                            "timestamp": timestamp_value.isoformat(),
                                        }
                                    )
                                if invalid_rows:
                                    preview = ", ".join(map(str, invalid_rows[:5]))
                                    st.error(
                                        f"Import cancelled: {len(invalid_rows)} row(s) "
                                        f"have invalid values (CSV rows {preview})."
                                    )
                                elif not records:
                                    st.error("The CSV does not contain any valid intake rows.")
                                else:
                                    provider_key = {
                                        "Apple Health export": "apple_health",
                                        "Google Health export": "google_health",
                                        "Other CSV": "csv",
                                    }[health_provider]
                                    result = import_intake_records(current_user, records)
                                    st.success(
                                        f"Imported {result['imported']} record(s) from "
                                        f"{provider_key.replace('_', ' ')}; "
                                        f"skipped {result['skipped']} duplicate(s)."
                                    )
                                    st.rerun()

    with st.container(border=True):
        st.subheader("Your data")
        st.caption(
            "Download a copy of your profile, intake history, reminder settings, "
            "email delivery history, and challenge memberships."
        )
        data_export = export_user_data(current_user)
        st.download_button(
            "Download all account data",
            json.dumps(data_export, indent=2, ensure_ascii=False).encode("utf-8"),
            file_name=f"{current_user}-hydropulse-data.json",
            mime="application/json",
        )
        with st.form("delete_account_form"):
            deletion_password = st.text_input(
                "Password confirmation",
                type="password",
            )
            confirm_deletion = st.checkbox(
                "I understand this permanently deletes my account and associated data."
            )
            delete_account = st.form_submit_button(
                "Delete account and data",
                type="primary",
            )
            if delete_account:
                if not confirm_deletion:
                    st.error("Confirm the permanent deletion before continuing.")
                elif not authenticate_user(current_user, deletion_password):
                    st.error("Password confirmation failed.")
                elif delete_user_account(current_user):
                    st.session_state.authenticated = False
                    st.session_state.current_user = None
                    st.session_state.latest_analysis = None
                    st.success("Your account and associated data were deleted.")
                    st.rerun()
                else:
                    st.error("The account could not be found.")

    with st.expander("Reminder delivery history"):
        logs = get_email_logs(current_user, limit=10)
        if logs:
            log_df = pd.DataFrame(
                [
                    {
                        "Date and time": row[6],
                        "Recipient": row[1],
                        "Subject": row[2],
                        "Status": row[4],
                        "Details": row[5] or "",
                    }
                    for row in logs
                ]
            )
            st.dataframe(
                log_df,
                hide_index=True,
                alt="Recent email reminder delivery attempts",
            )
        else:
            st.caption("No reminder emails have been logged yet.")
