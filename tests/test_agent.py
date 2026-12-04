from types import SimpleNamespace

import pytest

import src.agent as agent_module
from src.agent import WaterIntakeAgent


class StubModel:
    def __init__(self, content):
        self.content = content
        self.prompt = None

    def invoke(self, messages):
        self.prompt = messages[0].content
        if isinstance(self.content, Exception):
            raise self.content
        return SimpleNamespace(content=self.content)


def test_coach_uses_only_allowlisted_message_and_verified_progress(monkeypatch):
    model = StubModel("encouraging")
    monkeypatch.setattr(agent_module, "get_model", lambda: model)

    result = WaterIntakeAgent().analyze_intake(
        intake_ml=250,
        total_daily_ml=500,
        daily_goal_ml=2000,
    )

    assert result == (
        "You've recorded 500 ml, 25% of your personal daily target of 2,000 ml; "
        "1,500 ml remains. Nice work keeping track of your intake today."
    )
    assert "progress band=getting_started" in model.prompt
    assert "500" not in model.prompt
    assert "health advice" in model.prompt


@pytest.mark.parametrize(
    "model_output",
    [
        "You should drink 2,000 ml immediately.",
        "You are dehydrated.",
        "Here is an encouraging response.",
        "",
        None,
    ],
)
def test_unapproved_model_output_uses_deterministic_fallback(monkeypatch, model_output):
    monkeypatch.setattr(agent_module, "get_model", lambda: StubModel(model_output))

    result = WaterIntakeAgent().analyze_intake(
        intake_ml=250,
        total_daily_ml=500,
        daily_goal_ml=2000,
    )

    assert result == (
        "You've recorded 500 ml, 25% of your personal daily target of 2,000 ml; "
        "1,500 ml remains."
    )
    assert "dehydrated" not in result
    assert "immediately" not in result


def test_model_failure_uses_deterministic_fallback(monkeypatch):
    monkeypatch.setattr(
        agent_module,
        "get_model",
        lambda: StubModel(RuntimeError("model unavailable")),
    )

    result = WaterIntakeAgent().analyze_intake(
        intake_ml=250,
        total_daily_ml=2500,
        daily_goal_ml=2000,
    )

    assert result == "You've met your personal daily target: 2,500 ml recorded against 2,000 ml."
