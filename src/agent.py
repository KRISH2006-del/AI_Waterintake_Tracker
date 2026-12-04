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
                temperature=0.1,
                num_predict=16,
                timeout=10.0
            )
        except Exception as e:
            logger.warning(f"Could not initialize ChatOllama: {e}")
            _model = None
    return _model

class WaterIntakeAgent:
    _APPROVED_MESSAGES = {
        "encouraging": "Nice work keeping track of your intake today.",
        "neutral": "Thanks for checking in and recording your intake.",
        "gentle": "Keep logging at a pace that feels comfortable.",
    }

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
        total_daily_ml: int,
        daily_goal_ml: int,
        display_unit: str,
    ) -> str:
        """Return deterministic progress information without medical advice."""
        pct = round((total_daily_ml / daily_goal_ml) * 100) if daily_goal_ml > 0 else 100
        remaining = max(0, daily_goal_ml - total_daily_ml)
        total = format_volume(total_daily_ml, display_unit)
        goal = format_volume(daily_goal_ml, display_unit)
        if total_daily_ml >= daily_goal_ml:
            return f"You've met your personal daily target: {total} recorded against {goal}."
        return (
            f"You've recorded {total}, {pct}% of your personal daily target "
            f"of {goal}; {format_volume(remaining, display_unit)} remains."
        )

    def analyze_intake(
        self,
        intake_ml: int,
        total_daily_ml: int = None,
        daily_goal_ml: int = 2500,
        display_unit: str = "ml",
        timezone_name: str = "UTC",
    ) -> str:
        """
        Summarizes verified progress and adds an allowlisted supportive acknowledgment.
        """
        if total_daily_ml is None:
            total_daily_ml = intake_ml

        now = datetime.now(ZoneInfo(timezone_name))
        time_of_day = self._get_time_of_day(now.hour)
        pct = round((total_daily_ml / daily_goal_ml) * 100) if daily_goal_ml > 0 else 100
        progress_band = (
            "goal_met" if total_daily_ml >= daily_goal_ml
            else "close_to_goal" if pct >= 75
            else "making_progress" if pct >= 40
            else "getting_started"
        )

        prompt = f"""Choose the best tone for a brief hydration-tracking acknowledgment.
Verified context: progress band={progress_band}; local time of day={time_of_day}.
Return exactly one key from this allowlist: encouraging, neutral, gentle.
Do not return prose, numbers, health advice, diagnoses, targets, or any other content.
"""

        model = get_model()
        if model is not None:
            try:
                from langchain_core.messages import HumanMessage
                response = model.invoke([HumanMessage(content=prompt)])
                content = response.content
                if isinstance(content, str):
                    message_key = content.strip().lower()
                    if message_key in self._APPROVED_MESSAGES:
                        progress_summary = self._rule_based_fallback(
                            total_daily_ml,
                            daily_goal_ml,
                            display_unit,
                        )
                        analysis = f"{progress_summary} {self._APPROVED_MESSAGES[message_key]}"
                        self.history.append((intake_ml, analysis))
                        return analysis
                logger.warning(
                    "Hydration coach returned an unapproved response; using deterministic guidance."
                )
            except Exception as e:
                logger.warning(f"Ollama invocation failed ({e}), falling back to smart rule engine.")

        analysis = self._rule_based_fallback(
            total_daily_ml,
            daily_goal_ml,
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
    )
    print("AI Analysis:\n", analysis)
