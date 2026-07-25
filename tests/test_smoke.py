"""Smoke tests for safeguards that do not call an external LLM service.

QA runs are dashboard-only and require each authenticated user's saved key.
These tests cover the local validation boundaries without requiring a key.
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.pipeline import PipelineConfig, QAPipeline  # noqa: E402
from utils.schemas import Environment  # noqa: E402


def test_llm_never_uses_a_server_environment_key(monkeypatch):
    from core.llm import LLM

    monkeypatch.setenv("OPENAI_API_KEY", "server-key-must-not-be-used")
    assert not LLM().configured


def test_validation_gate_drops_bad_actions():
    from core.llm import LLM
    from agents.test_generator import TestGeneratorAgent

    gen = TestGeneratorAgent(LLM())
    cases = gen.from_dicts(
        [
            {
                "id": "TC-X",
                "module": "M",
                "priority": "High",
                "scenario": "s",
                "steps": [
                    {"action": "navigate", "target": "/", "value": ""},
                    {"action": "hack", "target": "x", "value": ""},  # bogus -> dropped
                ],
                "expected_result": "ok",
            }
        ]
    )
    actions = [s.action for c in cases for s in c.steps]
    assert "hack" not in actions
    assert "navigate" in actions


def test_run_comparison_summary_uses_rate_delta_and_status_counts():
    from backend.services.job_manager import summarize_run_comparison

    left = {
        "job_id": "A",
        "passed": 8,
        "total": 10,
        "token_total": 1200,
        "created_at": 1_700_000_000,
        "finished_at": 1_700_000_600,
        "verdicts_min": [
            {"id": "TC-1", "status": "PASS"},
            {"id": "TC-2", "status": "FAIL"},
        ],
    }
    right = {
        "job_id": "B",
        "passed": 6,
        "total": 10,
        "token_total": 1800,
        "created_at": 1_700_000_900,
        "finished_at": 1_700_001_500,
        "verdicts_min": [
            {"id": "TC-1", "status": "PASS"},
            {"id": "TC-2", "status": "BLOCKED"},
        ],
    }

    result = summarize_run_comparison(left, right)

    assert result["left"]["pass_rate"] == 80.0
    assert result["right"]["pass_rate"] == 60.0
    assert result["delta"]["pass_rate"] == -20.0
    assert result["delta"]["failed"] == 0
    assert result["delta"]["blocked"] == 1
    assert result["trend"] == "worse"


if __name__ == "__main__":
    test_llm_never_uses_a_server_environment_key(
        type("MonkeyPatch", (), {"setenv": staticmethod(os.environ.__setitem__)})()
    )
    test_validation_gate_drops_bad_actions()
    print("smoke tests OK")
