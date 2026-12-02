from datetime import datetime

import pytest

from src.hydration_plan import build_hydration_plan
from src.units import format_volume, from_milliliters, to_milliliters, validate_timezone


def test_plan_reports_expected_intake_and_next_checkpoint():
    plan = build_hydration_plan(
        daily_goal_ml=2400,
        intake_ml=600,
        wake_hour=6,
        sleep_hour=22,
        now=datetime(2026, 12, 1, 10, 30),
    )

    assert plan["expected_by_now_ml"] == 675
    assert plan["status"] == "on_track"
    assert plan["next_checkpoint"] == datetime(2026, 12, 1, 11)


def test_plan_does_not_recommend_catching_up_quickly():
    plan = build_hydration_plan(
        daily_goal_ml=2400,
        intake_ml=0,
        wake_hour=6,
        sleep_hour=22,
        now=datetime(2026, 12, 1, 14),
    )

    assert plan["status"] == "behind"
    assert plan["expected_by_now_ml"] == 1200


def test_volume_conversions_and_timezone_validation():
    assert to_milliliters(8, "oz") == 237
    assert from_milliliters(1000, "L") == 1
    assert format_volume(1500, "L") == "1.5 L"
    assert validate_timezone("Asia/Kolkata") == "Asia/Kolkata"
    with pytest.raises(ValueError):
        validate_timezone("Not/A_Timezone")
