import os
import logging
import re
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
                num_predict=64,
                timeout=10.0
            )
        except Exception as e:
            logger.warning(f"Could not initialize ChatOllama: {e}")
            _model = None
    return _model

class WaterIntakeAgent:
    _SAFE_MESSAGE_CHARACTERS = re.compile(r"[A-Za-z][A-Za-z ,;'.!?-]*")
    _TRACKING_TERMS = re.compile(
        r"\b(?:log(?:ged|ging)?|track(?:ed|ing)?|record(?:ed|ing)?|intake|check-in)\b",
        re.IGNORECASE,
    )
    _UNSAFE_TERMS = re.compile(
        r"\b(?:"
        r"achiev\w*|ahead|advice|advise|behind|blood|body|calorie|close|condition|"
        r"consum\w*|cure|dehydrat\w*|drink\w*|"
        r"diagnos\w*|disease|doctor|electrolyte|energy|exercise|feel\w*|"
        r"fluid|glass(?:es)?|goal|guarantee|health|heart|help|improv\w*|illness|"
        r"kidney|liter|litre|medic\w*|milliliter|millilitre|ml|must|need|"
        r"ounce|oz|prescri\w*|progress|recommend\w*|reduce|remain\w*|should|"
        r"sip\w*|sleep|succeed\w*|success|suggest\w*|symptom|treat\w*|"
        r"cup|target|wellness|wellbeing|water|weight|will|hydr\w*"
        r")\b",
        re.IGNORECASE,
    )
    _NUMBER_WORDS = re.compile(
        r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|"
        r"eleven|twelve|hundred|thousand|first|second|third|couple|several|dozen)\b",
        re.IGNORECASE,
    )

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

    @classmethod
    def _validate_generated_message(cls, content: object) -> str | None:
        if not isinstance(content, str):
            return None

        message = content.strip()
        words = message.split()
        if (
            not 5 <= len(words) <= 24
            or len(message) > 180
            or cls._SAFE_MESSAGE_CHARACTERS.fullmatch(message) is None
            or re.search(r"\d", message)
            or cls._NUMBER_WORDS.search(message)
            or cls._UNSAFE_TERMS.search(message)
            or cls._TRACKING_TERMS.search(message) is None
            or message.count(".") + message.count("!") > 1
            or not message.endswith((".", "!"))
        ):
            return None
        return message

    def analyze_intake(
        self,
        intake_ml: int,
        total_daily_ml: int = None,
        daily_goal_ml: int = 2500,
        display_unit: str = "ml",
        timezone_name: str = "UTC",
    ) -> str:
        """
        Summarizes verified progress and adds validated, non-medical encouragement.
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

        prompt = f"""Write one natural, friendly sentence encouraging the user to keep tracking their intake.
Verified context for tone only: progress band={progress_band}; local time of day={time_of_day}.
Discuss logging or tracking only. Do not state or infer health conditions, physical effects,
medical facts, quantities, schedules, goals, or advice. Do not include numbers, units, emojis,
lists, markdown, or a second sentence. Return only the sentence.
"""

        model = get_model()
        if model is not None:
            try:
                from langchain_core.messages import HumanMessage
                response = model.invoke([HumanMessage(content=prompt)])
                generated_message = self._validate_generated_message(response.content)
                if generated_message is not None:
                    progress_summary = self._rule_based_fallback(
                        total_daily_ml,
                        daily_goal_ml,
                        display_unit,
                    )
                    analysis = f"{progress_summary} {generated_message}"
                    self.history.append((intake_ml, analysis))
                    return analysis
                logger.warning(
                    "Hydration coach returned an unsafe or out-of-scope response; using deterministic guidance."
                )
            except Exception as e:
                logger.warning(f"Ollama invocation failed ({e}), falling back to deterministic guidance.")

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
