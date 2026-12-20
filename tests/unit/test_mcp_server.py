"""Unit tests for the zero-dependency TraceReplay MCP stdio server."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

from tracereplay.cli import main
from tracereplay.mcp_server import (
    MCP_PROTOCOL_VERSION,
    process_jsonrpc_message,
    serve_mcp_stdio,
)


def _write_fixture(
    path: Path,
    name: str,
    model: str,
    content: str,
    tokens_in: int,
    tokens_out: int,
    cost: float,
) -> None:
    payload = {
        "schema_version": "1.0",
        "session_id": f"sess_{name}",
        "name": name,
        "interactions": [
            {
                "index": 0,
                "duration_ms": 200.0,
                "request": {
                    "provider": "openai",
                    "model": model,
                    "messages": [{"role": "user", "content": "Hi"}],
                },
                "response": {
                    "content": content,
                    "usage": {
                        "prompt_tokens": tokens_in,
                        "completion_tokens": tokens_out,
                        "total_tokens": tokens_in + tokens_out,
                        "estimated_cost_usd": cost,
                    },
                },
            }
        ],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_mcp_initialize_ping_and_tools_list() -> None:
    init_resp = process_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init_resp is not None
    assert init_resp["result"]["protocolVersion"] == MCP_PROTOCOL_VERSION
    assert init_resp["result"]["serverInfo"]["name"] == "tracereplay"

    assert (
        process_jsonrpc_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    )

    ping_resp = process_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert ping_resp == {"jsonrpc": "2.0", "id": 2, "result": {}}

    list_resp = process_jsonrpc_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert list_resp is not None
    tool_names = {t["name"] for t in list_resp["result"]["tools"]}
    assert tool_names == {
        "list_sessions",
        "inspect_session",
        "diff_sessions",
        "get_cost_report",
        "check_providers",
    }


def test_mcp_tools_call_end_to_end(tmp_path: Path) -> None:
    _write_fixture(tmp_path / "run_a.json", "run_a", "gpt-4o", "Answer A", 10, 10, 0.002)
    _write_fixture(tmp_path / "run_b.json", "run_b", "gpt-4o-mini", "Answer B", 10, 8, 0.0004)

    # list_sessions
    res_list = process_jsonrpc_message(
        {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "list_sessions"}},
        default_fixtures_dir=str(tmp_path),
    )
    assert res_list is not None
    listed = json.loads(res_list["result"]["content"][0]["text"])
    assert len(listed["sessions"]) == 2

    # inspect_session with payloads
    res_inspect = process_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "inspect_session",
                "arguments": {"session": "run_a", "include_payloads": True},
            },
        },
        default_fixtures_dir=str(tmp_path),
    )
    assert res_inspect is not None
    inspected = json.loads(res_inspect["result"]["content"][0]["text"])
    assert inspected["name"] == "run_a"
    assert inspected["total_tokens"] == 20
    assert len(inspected["raw_interactions"]) == 1

    # diff_sessions
    res_diff = process_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {
                "name": "diff_sessions",
                "arguments": {"session_a": "run_a", "session_b": "run_b"},
            },
        },
        default_fixtures_dir=str(tmp_path),
    )
    assert res_diff is not None
    diffed = json.loads(res_diff["result"]["content"][0]["text"])
    assert diffed["deltas"]["tokens"] == -2
    assert diffed["step_diffs"][0]["model_changed"] is True

    # get_cost_report
    res_cost = process_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 13,
            "method": "tools/call",
            "params": {"name": "get_cost_report"},
        },
        default_fixtures_dir=str(tmp_path),
    )
    assert res_cost is not None
    report = json.loads(res_cost["result"]["content"][0]["text"])
    assert report["total_sessions"] == 2
    assert report["total_tokens"] == 38

    # check_providers
    res_prov = process_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 14,
            "method": "tools/call",
            "params": {"name": "check_providers"},
        },
        default_fixtures_dir=str(tmp_path),
    )
    assert res_prov is not None
    prov = json.loads(res_prov["result"]["content"][0]["text"])
    assert any(p["provider"] == "OpenAI" for p in prov["providers"])


def test_mcp_serve_stdio_loop_and_error_handling(tmp_path: Path) -> None:
    lines = "\n".join(
        [
            "{not-json",
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "unknown/method"}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "nonexistent_tool"},
                }
            ),
        ]
    )
    stdin = io.StringIO(lines + "\n")
    stdout = io.StringIO()

    code = serve_mcp_stdio(default_fixtures_dir=str(tmp_path), stdin=stdin, stdout=stdout)
    assert code == 0

    responses = [json.loads(line) for line in stdout.getvalue().strip().splitlines()]
    assert len(responses) == 4
    assert responses[0]["error"]["code"] == -32700
    assert responses[1]["result"]["serverInfo"]["name"] == "tracereplay"
    assert responses[2]["error"]["code"] == -32601
    assert responses[3]["result"]["isError"] is True


def test_cli_mcp_print_config(capsys: object) -> None:
    with patch.object(
        sys, "argv", ["tracereplay", "mcp", "--dir", "my_fixtures", "--print-config"]
    ):
        main()
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    parsed = json.loads(captured.out)
    srv = parsed["mcpServers"]["tracereplay"]
    assert srv["args"] == ["-m", "tracereplay", "mcp", "--dir", "my_fixtures"]
