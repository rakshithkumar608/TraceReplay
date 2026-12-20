"""Unit tests for zero-code auto-patching (`auto_patch.py`) and `tracereplay run`."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch as mock_patch

import pytest

from tracereplay import session
from tracereplay.auto_patch import patch_client_class, uninstall_auto_patch
from tracereplay.cli import main
from tracereplay.cli_commands import run_script


class _DummyCompletions:
    def __init__(self, calls: list[str]) -> None:
        self._calls = calls

    def create(self, **kwargs: Any) -> Any:
        self._calls.append(kwargs["model"])
        return SimpleNamespace(
            id="chatcmpl_1",
            model=kwargs["model"],
            choices=[
                SimpleNamespace(
                    index=0,
                    message=SimpleNamespace(
                        role="assistant", content="Zero-code response!", tool_calls=None
                    ),
                    finish_reason="stop",
                )
            ],
            usage=SimpleNamespace(prompt_tokens=12, completion_tokens=6, total_tokens=18),
        )


class _DummyOpenAIClient:
    """Minimal OpenAI-shaped client requiring an api_key unless auto_patch injects replay key."""

    live_calls: list[str] = []

    def __init__(self, api_key: str | None = None) -> None:
        if not api_key:
            raise RuntimeError("Missing API key")
        self.api_key = api_key
        self.chat = SimpleNamespace(completions=_DummyCompletions(self.live_calls))


def test_patch_client_class_records_and_replays_without_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _DummyOpenAIClient.live_calls = []
    monkeypatch.setenv("TRACEREPLAY_DIR", str(tmp_path))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    assert patch_client_class(
        _DummyOpenAIClient, provider="openai", offline_env_key="OPENAI_API_KEY"
    )
    try:
        # Run 1 (record with live key)
        with session("zero_code_demo", mode="record"):
            client = _DummyOpenAIClient(api_key="sk-live-test-key")
            resp1 = client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": "Hello"}],
            )
        assert resp1.choices[0].message.content == "Zero-code response!"
        assert len(_DummyOpenAIClient.live_calls) == 1

        # Run 2 (replay with NO api_key argument and NO OPENAI_API_KEY env var)
        with session("zero_code_demo", mode="replay"):
            replay_client = _DummyOpenAIClient()
            resp2 = replay_client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": "Hello"}],
            )
        assert resp2.choices[0].message.content == "Zero-code response!"
        assert len(_DummyOpenAIClient.live_calls) == 1
    finally:
        uninstall_auto_patch()


def test_run_script_executes_script_passes_args_and_writes_fixture(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fixtures_dir = tmp_path / "fixtures"
    script = tmp_path / "my_agent.py"
    out_file = tmp_path / "script_ran.json"
    script.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "from tracereplay import record_tool\n"
        "@record_tool\n"
        "def echo_step(val: str) -> str:\n"
        "    return f'echo:{val}'\n"
        "res = echo_step(sys.argv[1] if len(sys.argv) > 1 else 'none')\n"
        f"payload = json.dumps({{'argv': sys.argv[1:], 'res': res}})\n"
        f"Path({str(out_file)!r}).write_text(payload, encoding='utf-8')\n",
        encoding="utf-8",
    )

    code = run_script(
        target=str(script),
        script_args=["--", "hello_world"],
        session_name="agent_run_test",
        mode="record",
        fixtures_dir=str(fixtures_dir),
    )
    assert code == 0
    assert json.loads(out_file.read_text(encoding="utf-8")) == {
        "argv": ["hello_world"],
        "res": "echo:hello_world",
    }
    assert (fixtures_dir / "agent_run_test.json").exists()

    stdout = capsys.readouterr().out
    assert "TraceReplay Flight Recorder Summary" in stdout
    assert "agent_run_test (mode=record)" in stdout


def test_run_script_missing_file_returns_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = run_script(target=str(tmp_path / "missing.py"))
    assert code == 1
    assert "script not found" in capsys.readouterr().err


def test_cli_main_run_dispatch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = tmp_path / "hello.py"
    script.write_text("print('ran cleanly')\n", encoding="utf-8")
    fixtures_dir = tmp_path / "fixtures"

    with mock_patch.object(
        sys, "argv", ["tracereplay", "run", str(script), "--dir", str(fixtures_dir)]
    ):
        main()
    out = capsys.readouterr().out
    assert "ran cleanly" in out
    assert "TraceReplay Flight Recorder Summary" in out
