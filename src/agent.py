import os
import logging
from datetime import datetime
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from src.units import format_volume

load_dotenv()

# Logger setup
logger = logging.getLogger(__name__)

# Initialize model lazily / safely
_model = None

def get_model():
    global _model
    if _model is None:
        try:
            from langchain_ollama import ChatOllama
            model_name = os.getenv("OLLAMA_MODEL", "qwen2.5:1.5b")
            _model = ChatOllama(
                model=model_name,
                temperature=0.5,
                num_predict=256,
                timeout=10.0
            )
        except Exception as e:
            logger.warning(f"Could not initialize ChatOllama: {e}")
            _model = None
    return _model

class WaterIntakeAgent:
    def __init__(self):
        self.history = []

    def _get_time_of_day(self, hour: int) -> str:
        if 5 <= hour < 12:
            return "morning"
        elif 12 <= hour < 17:
            return "afternoon"
        elif 17 <= hour < 21:
            return "evening"
        else:
            return "night"

    def _rule_based_fallback(
        self,
        intake_ml: int,
        total_daily_ml: int,
        daily_goal_ml: int,
        time_of_day: str,
        beverage_type: str,
        display_unit: str,
    ) -> str:
        """Clinically sound, context-aware rule-based feedback when Ollama is unavailable."""
        pct = round((total_daily_ml / daily_goal_ml) * 100) if daily_goal_ml > 0 else 100
        remaining = max(0, daily_goal_ml - total_daily_ml)

        bev_phrase = (
            f" (+{format_volume(intake_ml, display_unit)} {beverage_type.lower()})"
            if intake_ml > 0
            else ""
        )

        if total_daily_ml >= daily_goal_ml:
            return (
                f"Fantastic achievement!{bev_phrase} You've reached "
                f"{format_volume(total_daily_ml, display_unit)}, hitting "
                f"100% of your {format_volume(daily_goal_ml, display_unit)} daily hydration goal. "
                "Maintain steady sips if you're active!"
            )
        elif pct >= 75:
            return (
                f"Great work!{bev_phrase} You have reached "
                f"{format_volume(total_daily_ml, display_unit)} ({pct}% of your "
                f"{format_volume(daily_goal_ml, display_unit)} target). Just "
                f"{format_volume(remaining, display_unit)} remaining to meet your goal for today."
            )
        elif pct >= 40:
            return (
                f"Steady progress!{bev_phrase} You are at "
                f"{format_volume(total_daily_ml, display_unit)} ({pct}% of "
                f"{format_volume(daily_goal_ml, display_unit)}). "
                f"Keep a water bottle within reach to stay consistent throughout this {time_of_day}."
            )
        else:
            if time_of_day in ("evening", "night"):
                return (
                    f"Heads up!{bev_phrase} You're currently at "
                    f"{format_volume(total_daily_ml, display_unit)} ({pct}% of "
                    f"{format_volume(daily_goal_ml, display_unit)} target). "
                    f"Drink a glass or two now to replenish, but avoid excessive chugging right before sleep to preserve sleep quality."
                )
            else:
                return (
                    f"Good start!{bev_phrase} You have logged "
                    f"{format_volume(total_daily_ml, display_unit)} ({pct}% of "
                    f"{format_volume(daily_goal_ml, display_unit)} target). "
                    f"Try to drink a glass every 1 to 2 hours during the {time_of_day} to stay on track."
                )

    def analyze_intake(
        self,
        intake_ml: int,
        total_daily_ml: int = None,
        daily_goal_ml: int = 2500,
        beverage_type: str = "Water",
        recent_context: str = "",
        health_context: str = "",
        display_unit: str = "ml",
        timezone_name: str = "UTC",
    ) -> str:
        """
        Analyzes hydration status with cumulative daily intake, targets, beverage type, and time-of-day awareness.
        """
        if total_daily_ml is None:
            total_daily_ml = intake_ml

        now = datetime.now(ZoneInfo(timezone_name))
        time_of_day = self._get_time_of_day(now.hour)
        current_time_str = now.strftime('%I:%M %p')
        pct = round((total_daily_ml / daily_goal_ml) * 100) if daily_goal_ml > 0 else 100
        remaining = max(0, daily_goal_ml - total_daily_ml)

        prompt = f"""You are an encouraging, intelligent personal hydration coach.
A user just logged:
- Beverage consumed now: {intake_ml} ml of {beverage_type}
- Total consumed so far today: {total_daily_ml} ml
- Daily target goal: {daily_goal_ml} ml ({pct}% achieved, {remaining} ml remaining)
- Display all amounts as {display_unit}, converting from milliliters as needed.
- Current time: {current_time_str} ({time_of_day})
- Recent hydration context: {recent_context or "Not available"}
- Personal health considerations: {health_context or "None supplied"}

Provide a friendly, personalized 2-to-3 sentence evaluation. 
Evaluate their pace relative to the time of day ({time_of_day}), whether they need to catch up or maintain pace, and give one actionable hydration tip.
Keep your response concise and encouraging. Do not use any emojis or bullet points.
Do not diagnose or prescribe medication. Base advice on general hydration guidance.
"""

        model = get_model()
        if model is not None:
            try:
                from langchain_core.messages import HumanMessage
                messages = [HumanMessage(content=prompt)]
                response = model.invoke(messages)
                content = response.content.strip()
                if content:
                    self.history.append((intake_ml, content))
                    return content
            except Exception as e:
                logger.warning(f"Ollama invocation failed ({e}), falling back to smart rule engine.")

        # Resilient fallback
        analysis = self._rule_based_fallback(
            intake_ml,
            total_daily_ml,
            daily_goal_ml,
            time_of_day,
            beverage_type,
            display_unit,
        )
        self.history.append((intake_ml, analysis))
        return analysis

if __name__ == "__main__":
    agent = WaterIntakeAgent()
    analysis = agent.analyze_intake(
        intake_ml=250,
        total_daily_ml=1500,
        daily_goal_ml=2500,
        beverage_type="Water"
    )
    print("AI Analysis:\n", analysis)
