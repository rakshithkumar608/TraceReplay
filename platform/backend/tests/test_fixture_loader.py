"""Unit tests for the shared local fixture loader (SDK v1.0 and flat formats)."""

from __future__ import annotations

import json
from pathlib import Path

from app.api.v1.analytics import _calculate_local_analytics
from app.db.fixture_loader import load_local_fixtures


def test_parse_sdk_v1_fixture_and_deterministic_ids(tmp_path: Path) -> None:
    """SDK v1.0 fixtures parse nested request/response/usage with stable UUIDs."""
    fixture = {
        "schema_version": "1.0",
        "session_id": "sess_abc123456789",
        "name": "support_bot_run",
        "created_at": "2026-11-07T10:00:00Z",
        "interactions": [
            {
                "interaction_id": "int_001",
                "index": 0,
                "timestamp": "2026-11-07T10:00:01Z",
                "duration_ms": 420.5,
                "status": "success",
                "request": {
                    "provider": "openai",
                    "model": "gpt-4o",
                    "messages": [{"role": "user", "content": "Hello"}],
                },
                "response": {
                    "content": "Hi there!",
                    "usage": {
                        "prompt_tokens": 10,
                        "completion_tokens": 5,
                        "total_tokens": 15,
                        "estimated_cost_usd": 0.00025,
                    },
                },
            }
        ],
        "metadata": {"mode": "replay"},
    }
    (tmp_path / "support_bot_run.json").write_text(json.dumps(fixture), encoding="utf-8")

    first = load_local_fixtures(tmp_path)
    second = load_local_fixtures(tmp_path)

    assert len(first) == 1
    session, interactions = first[0]
    assert session.session_name == "support_bot_run"
    assert session.mode == "replay"
    assert session.total_interactions == 1
    assert session.total_tokens == 15
    assert session.total_cost_usd == 0.00025
    assert session.duration_ms == 420.5

    # Deterministic IDs across repeated loads
    assert session.id == second[0][0].id
    assert interactions[0].id == second[0][1][0].id
    assert interactions[0].provider == "openai"
    assert interactions[0].model == "gpt-4o"
    assert interactions[0].prompt_tokens == 10
    assert interactions[0].completion_tokens == 5
    assert interactions[0].latency_ms == 420.5


def test_parse_flat_fixture_and_analytics(tmp_path: Path) -> None:
    """Flat sync fixtures parse cleanly and aggregate accurately in analytics."""
    fixture = {
        "session_name": "flat_replay_run",
        "mode": "replay",
        "created_at": "2026-11-08T12:00:00Z",
        "interactions": [
            {
                "step_index": 0,
                "provider": "groq",
                "model": "llama-3.3-70b-versatile",
                "prompt_tokens": 100,
                "completion_tokens": 50,
                "cost_usd": 0.001,
                "latency_ms": 200.0,
                "request": {"messages": [{"role": "user", "content": "Ping"}]},
                "response": {"content": "Pong"},
            }
        ],
        "metadata": {},
    }
    (tmp_path / "flat_replay_run.json").write_text(json.dumps(fixture), encoding="utf-8")

    overview = _calculate_local_analytics(tmp_path)
    assert overview.total_sessions == 1
    assert overview.total_interactions == 1
    assert overview.total_replays == 1
    assert overview.total_tokens_recorded == 150
    assert overview.estimated_cost_saved_usd == 0.001
    assert overview.average_latency_ms == 200.0
    assert len(overview.top_models) == 1
    assert overview.top_models[0].model == "llama-3.3-70b-versatile"
    assert overview.top_models[0].provider == "groq"
    assert overview.top_models[0].total_calls == 1


def test_ignores_corrupt_fixture_json(tmp_path: Path) -> None:
    """Unreadable JSON fixtures are skipped safely without crashing."""
    (tmp_path / "broken.json").write_text("{not valid json", encoding="utf-8")
    assert load_local_fixtures(tmp_path) == []
