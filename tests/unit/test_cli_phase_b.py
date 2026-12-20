"""Unit tests for Phase B CLI commands: init, diff, sync, and ui."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tracereplay.cli import main
from tracereplay.cli_commands import diff_sessions, init_project, launch_ui, sync_fixtures


def _write_sdk_fixture(
    path: Path,
    name: str,
    model: str,
    content: str,
    prompt_tokens: int,
    completion_tokens: int,
    duration_ms: float,
    cost_usd: float,
) -> None:
    payload = {
        "schema_version": "1.0",
        "session_id": f"sess_{name}",
        "name": name,
        "interactions": [
            {
                "index": 0,
                "duration_ms": duration_ms,
                "request": {
                    "provider": "openai",
                    "model": model,
                    "messages": [{"role": "user", "content": "Hello"}],
                },
                "response": {
                    "content": content,
                    "usage": {
                        "prompt_tokens": prompt_tokens,
                        "completion_tokens": completion_tokens,
                        "total_tokens": prompt_tokens + completion_tokens,
                        "estimated_cost_usd": cost_usd,
                    },
                },
            }
        ],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_init_project_creates_config_and_example(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = init_project(project_dir=str(tmp_path), mode="auto", with_example=True)
    assert code == 0

    assert (tmp_path / ".tracereplay" / "fixtures").is_dir()
    config_file = tmp_path / ".tracereplay.toml"
    assert config_file.exists()
    assert 'mode = "auto"' in config_file.read_text(encoding="utf-8")
    starter = tmp_path / "tests" / "test_tracereplay_starter.py"
    assert starter.exists()
    assert "@record_tool" in starter.read_text(encoding="utf-8")

    out = capsys.readouterr().out
    assert "TraceReplay Workspace Initialization" in out
    assert "pytest -v --tracereplay-mode=record" in out


def test_init_project_preserves_existing_config(tmp_path: Path) -> None:
    config_file = tmp_path / ".tracereplay.toml"
    config_file.write_text("# custom config\n", encoding="utf-8")

    code = init_project(project_dir=str(tmp_path), force=False)
    assert code == 0
    assert config_file.read_text(encoding="utf-8") == "# custom config\n"


def test_diff_sessions_text_and_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_sdk_fixture(
        tmp_path / "baseline.json",
        name="baseline",
        model="gpt-4o",
        content="The capital of France is Paris.",
        prompt_tokens=10,
        completion_tokens=8,
        duration_ms=500.0,
        cost_usd=0.001,
    )
    _write_sdk_fixture(
        tmp_path / "candidate.json",
        name="candidate",
        model="gpt-4o-mini",
        content="Paris is the capital of France.",
        prompt_tokens=10,
        completion_tokens=7,
        duration_ms=250.0,
        cost_usd=0.0002,
    )

    code = diff_sessions("baseline", "candidate", fixtures_dir=str(tmp_path), as_json=False)
    assert code == 0
    text_out = capsys.readouterr().out
    assert "TraceReplay Session Diff" in text_out
    assert "gpt-4o -> gpt-4o-mini" in text_out
    assert "similarity" in text_out

    code_json = diff_sessions("baseline", "candidate", fixtures_dir=str(tmp_path), as_json=True)
    assert code_json == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["deltas"]["tokens"] == -1
    assert parsed["deltas"]["cost_usd"] == pytest.approx(-0.0008)
    assert parsed["deltas"]["latency_ms"] == pytest.approx(-250.0)
    assert parsed["step_diffs"][0]["model_changed"] is True


def test_diff_sessions_missing_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = diff_sessions("missing_a", "missing_b", fixtures_dir=str(tmp_path))
    assert code == 1
    assert "fixture not found" in capsys.readouterr().err


def test_sync_fixtures_dry_run_and_missing_dir(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert sync_fixtures(fixtures_dir=str(tmp_path / "nope")) == 1

    fixtures_dir = tmp_path / "fixtures"
    fixtures_dir.mkdir()
    _write_sdk_fixture(
        fixtures_dir / "one.json",
        name="one",
        model="gpt-4o",
        content="ok",
        prompt_tokens=5,
        completion_tokens=2,
        duration_ms=100.0,
        cost_usd=0.0001,
    )
    code = sync_fixtures(fixtures_dir=str(fixtures_dir), project_slug="my-app", dry_run=True)
    assert code == 0
    out = capsys.readouterr().out
    assert "[Dry Run]" in out
    assert "1 session(s) (1 interactions)" in out
    assert "my-app" in out


def test_launch_ui_missing_platform_dir(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = launch_ui(platform_dir=str(tmp_path / "missing_platform"))
    assert code == 1
    assert "not found" in capsys.readouterr().err


def test_main_dispatches_init_and_diff(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with patch("sys.argv", ["tracereplay", "init", "--dir", str(tmp_path)]):
        main()
    assert (tmp_path / ".tracereplay.toml").exists()
    capsys.readouterr()

    fixtures = tmp_path / ".tracereplay" / "fixtures"
    _write_sdk_fixture(fixtures / "a.json", "a", "gpt-4o", "hello", 5, 5, 100.0, 0.001)
    _write_sdk_fixture(fixtures / "b.json", "b", "gpt-4o", "hello", 5, 5, 120.0, 0.001)
    with patch("sys.argv", ["tracereplay", "diff", "a", "b", "--dir", str(fixtures), "--json"]):
        main()
    data = json.loads(capsys.readouterr().out)
    assert data["deltas"]["latency_ms"] == pytest.approx(20.0)
