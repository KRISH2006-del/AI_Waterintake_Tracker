from datetime import datetime, timedelta


def build_hydration_plan(
    daily_goal_ml: int,
    intake_ml: int,
    wake_hour: int,
    sleep_hour: int,
    now: datetime | None = None,
) -> dict:
    if daily_goal_ml <= 0:
        raise ValueError("Daily goal must be positive.")
    if not 0 <= wake_hour <= 23 or not 0 <= sleep_hour <= 23 or wake_hour == sleep_hour:
        raise ValueError("Wake-up and sleep hours must define a valid daily window.")

    current_time = now or datetime.now()
    start = current_time.replace(hour=wake_hour, minute=0, second=0, microsecond=0)
    end = current_time.replace(hour=sleep_hour, minute=0, second=0, microsecond=0)
    if sleep_hour < wake_hour:
        end += timedelta(days=1)
        if current_time.hour < wake_hour:
            start -= timedelta(days=1)

    if current_time < start:
        elapsed_ratio = 0.0
        status = "before_wake"
    elif current_time >= end:
        elapsed_ratio = 1.0
        status = "window_complete"
    else:
        elapsed_ratio = (current_time - start).total_seconds() / (end - start).total_seconds()
        status = "on_track"

    expected_by_now_ml = round(daily_goal_ml * elapsed_ratio)
    pace_difference_ml = expected_by_now_ml - max(0, intake_ml)
    tolerance_ml = max(100, round(daily_goal_ml * 0.05))
    if status == "on_track":
        if pace_difference_ml > tolerance_ml:
            status = "behind"
        elif pace_difference_ml < -tolerance_ml:
            status = "ahead"

    next_checkpoint = start
    while next_checkpoint <= current_time and next_checkpoint < end:
        next_checkpoint += timedelta(hours=1)
    if next_checkpoint > end:
        next_checkpoint = end

    return {
        "status": status,
        "expected_by_now_ml": expected_by_now_ml,
        "next_checkpoint": next_checkpoint,
        "hours_awake": round((end - start).total_seconds() / 3600, 1),
        "even_pacing_ml_per_hour": round(daily_goal_ml / ((end - start).total_seconds() / 3600)),
    }
