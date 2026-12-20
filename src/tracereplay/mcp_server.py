"""Zero-dependency Model Context Protocol (MCP) stdio server for TraceReplay.

Allows AI coding assistants (Antigravity, Cursor, Claude Code, VS Code Copilot)
to inspect recorded sessions, step payloads, cost breakdowns, and semantic diffs
directly inside the developer's editor.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from typing import Any, TextIO

from tracereplay import __version__
from tracereplay.cli_commands import (
    compute_diff_payload,
    load_session_summary,
    resolve_fixture_path,
)

MCP_PROTOCOL_VERSION = "2024-11-05"

_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "list_sessions",
        "description": (
            "List recorded TraceReplay sessions in a fixtures directory with step counts, "
            "tokens, cost (USD), and latency."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "dir": {
                    "type": "string",
                    "description": "Path to fixtures directory (defaults to server default).",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 200,
                    "description": "Maximum number of sessions to return (default 50).",
                },
            },
        },
    },
    {
        "name": "inspect_session",
        "description": (
            "Inspect a specific TraceReplay session step-by-step, including models, tokens, "
            "cost, latency, tool calls, and optional request/response payloads."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": {
                    "type": "string",
                    "description": "Session fixture name or path to JSON file.",
                },
                "dir": {
                    "type": "string",
                    "description": "Path to fixtures directory (defaults to server default).",
                },
                "include_payloads": {
                    "type": "boolean",
                    "description": "Include raw request and response payloads for each step.",
                },
            },
            "required": ["session"],
        },
    },
    {
        "name": "diff_sessions",
        "description": (
            "Compare two recorded TraceReplay sessions (baseline A vs candidate B) for "
            "token, cost, latency, model, tool-call, and semantic similarity deltas."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_a": {"type": "string", "description": "Baseline fixture name or path."},
                "session_b": {"type": "string", "description": "Candidate fixture name or path."},
                "dir": {
                    "type": "string",
                    "description": "Path to fixtures directory (defaults to server default).",
                },
            },
            "required": ["session_a", "session_b"],
        },
    },
    {
        "name": "get_cost_report",
        "description": (
            "Summarize total tokens, estimated USD cost, model breakdown, and most expensive "
            "sessions across recorded fixtures."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "dir": {
                    "type": "string",
                    "description": "Path to fixtures directory (defaults to server default).",
                },
            },
        },
    },
    {
        "name": "check_providers",
        "description": (
            "Check which AI provider Python SDKs are installed and which API key environment "
            "variables are currently set (without exposing key values)."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _tool_list_sessions(args: dict[str, Any], default_dir: str) -> dict[str, Any]:
    fixtures_dir = Path(str(args.get("dir") or default_dir))
    limit = int(args.get("limit") or 50)
    if not fixtures_dir.exists() or not fixtures_dir.is_dir():
        return {"fixtures_dir": str(fixtures_dir), "sessions": [], "exists": False}

    sessions: list[dict[str, Any]] = []
    files = sorted(fixtures_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for file_path in files[:limit]:
        try:
            summary = load_session_summary(file_path)
            sessions.append(
                {
                    "name": summary.name,
                    "path": summary.path,
                    "steps": summary.total_steps,
                    "tokens": summary.total_tokens,
                    "cost_usd": summary.total_cost_usd,
                    "latency_ms": summary.total_latency_ms,
                    "models": sorted({s.model for s in summary.steps}),
                }
            )
        except Exception:
            continue
    return {"fixtures_dir": str(fixtures_dir), "sessions": sessions, "exists": True}


def _tool_inspect_session(args: dict[str, Any], default_dir: str) -> dict[str, Any]:
    session_ref = str(args.get("session") or "").strip()
    if not session_ref:
        raise ValueError("'session' parameter is required")
    fixtures_dir = str(args.get("dir") or default_dir)
    include_payloads = bool(args.get("include_payloads", False))

    path = resolve_fixture_path(session_ref, fixtures_dir)
    if path is None:
        raise FileNotFoundError(f"Fixture not found: {session_ref}")

    summary = load_session_summary(path)
    result: dict[str, Any] = {
        "name": summary.name,
        "path": summary.path,
        "total_steps": summary.total_steps,
        "total_tokens": summary.total_tokens,
        "total_cost_usd": summary.total_cost_usd,
        "total_latency_ms": summary.total_latency_ms,
        "steps": [asdict(step) for step in summary.steps],
    }

    if include_payloads:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            result["raw_interactions"] = raw.get("interactions", [])
            result["tool_executions"] = raw.get("tool_executions", [])
    return result


def _tool_diff_sessions(args: dict[str, Any], default_dir: str) -> dict[str, Any]:
    session_a = str(args.get("session_a") or "").strip()
    session_b = str(args.get("session_b") or "").strip()
    if not session_a or not session_b:
        raise ValueError("Both 'session_a' and 'session_b' parameters are required")
    fixtures_dir = str(args.get("dir") or default_dir)
    return compute_diff_payload(session_a, session_b, fixtures_dir=fixtures_dir)


def _tool_get_cost_report(args: dict[str, Any], default_dir: str) -> dict[str, Any]:
    fixtures_dir = Path(str(args.get("dir") or default_dir))
    if not fixtures_dir.exists() or not fixtures_dir.is_dir():
        return {
            "fixtures_dir": str(fixtures_dir),
            "total_sessions": 0,
            "total_tokens": 0,
            "total_cost_usd": 0.0,
            "models": [],
            "top_sessions": [],
        }

    total_tokens = 0
    total_cost = 0.0
    model_totals: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"calls": 0, "tokens": 0, "cost_usd": 0.0}
    )
    session_costs: list[dict[str, Any]] = []

    for file_path in sorted(fixtures_dir.glob("*.json")):
        try:
            summary = load_session_summary(file_path)
        except Exception:
            continue
        total_tokens += summary.total_tokens
        total_cost += summary.total_cost_usd
        session_costs.append(
            {
                "name": summary.name,
                "steps": summary.total_steps,
                "tokens": summary.total_tokens,
                "cost_usd": summary.total_cost_usd,
            }
        )
        for step in summary.steps:
            entry = model_totals[step.model]
            entry["calls"] += 1
            entry["tokens"] += step.prompt_tokens + step.completion_tokens
            entry["cost_usd"] += step.cost_usd

    session_costs.sort(key=lambda item: float(item["cost_usd"]), reverse=True)
    models = [
        {
            "model": model,
            "calls": data["calls"],
            "tokens": data["tokens"],
            "cost_usd": round(float(data["cost_usd"]), 6),
        }
        for model, data in sorted(
            model_totals.items(), key=lambda kv: float(kv[1]["cost_usd"]), reverse=True
        )
    ]
    return {
        "fixtures_dir": str(fixtures_dir),
        "total_sessions": len(session_costs),
        "total_tokens": total_tokens,
        "total_cost_usd": round(total_cost, 6),
        "models": models,
        "top_sessions": session_costs[:10],
    }


def _tool_check_providers() -> dict[str, Any]:
    specs = (
        ("OpenAI", "openai", "OPENAI_API_KEY"),
        ("Anthropic Claude", "anthropic", "ANTHROPIC_API_KEY"),
        ("Google Gemini", "google.genai", "GEMINI_API_KEY"),
        ("Groq", "groq", "GROQ_API_KEY"),
        ("Mistral AI", "mistralai", "MISTRAL_API_KEY"),
        ("DeepSeek", "openai", "DEEPSEEK_API_KEY"),
    )
    providers: list[dict[str, Any]] = []
    for name, mod, env_var in specs:
        try:
            installed = importlib.util.find_spec(mod) is not None
        except (ModuleNotFoundError, ValueError, AttributeError):
            installed = False
        providers.append(
            {
                "provider": name,
                "sdk_installed": installed,
                "env_var": env_var,
                "api_key_set": bool(os.getenv(env_var)),
            }
        )
    return {"providers": providers}


def call_mcp_tool(
    name: str,
    arguments: dict[str, Any] | None = None,
    default_fixtures_dir: str = ".tracereplay/fixtures",
) -> dict[str, Any]:
    """Execute a TraceReplay MCP tool and return an MCP `tools/call` result dict."""
    args = arguments or {}
    try:
        if name == "list_sessions":
            data = _tool_list_sessions(args, default_fixtures_dir)
        elif name == "inspect_session":
            data = _tool_inspect_session(args, default_fixtures_dir)
        elif name == "diff_sessions":
            data = _tool_diff_sessions(args, default_fixtures_dir)
        elif name == "get_cost_report":
            data = _tool_get_cost_report(args, default_fixtures_dir)
        elif name == "check_providers":
            data = _tool_check_providers()
        else:
            return {
                "content": [{"type": "text", "text": f"Unknown tool: {name}"}],
                "isError": True,
            }
        return {
            "content": [{"type": "text", "text": json.dumps(data, indent=2)}],
            "isError": False,
        }
    except Exception as exc:
        return {
            "content": [{"type": "text", "text": f"Error executing {name}: {exc}"}],
            "isError": True,
        }


def process_jsonrpc_message(
    message: dict[str, Any],
    default_fixtures_dir: str = ".tracereplay/fixtures",
) -> dict[str, Any] | None:
    """Handle one parsed JSON-RPC 2.0 request/notification and return a response or None."""
    msg_id = message.get("id")
    method = message.get("method")
    params = message.get("params")
    param_dict = params if isinstance(params, dict) else {}

    if not isinstance(method, str):
        if msg_id is None:
            return None
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32600, "message": "Invalid Request: missing method"},
        }

    # Notifications have no `id` and expect no reply.
    if method.startswith("notifications/") or msg_id is None:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "tracereplay", "version": __version__},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": _TOOL_DEFINITIONS}}

    if method == "tools/call":
        tool_name = str(param_dict.get("name") or "")
        raw_args = param_dict.get("arguments")
        args_dict = raw_args if isinstance(raw_args, dict) else {}
        result = call_mcp_tool(
            tool_name,
            arguments=args_dict,
            default_fixtures_dir=default_fixtures_dir,
        )
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_mcp_stdio(
    default_fixtures_dir: str = ".tracereplay/fixtures",
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> int:
    """Run the line-delimited JSON-RPC 2.0 MCP server over stdin/stdout."""
    in_stream = stdin or sys.stdin
    out_stream = stdout or sys.stdout

    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            out_stream.write(json.dumps(err_resp) + "\n")
            out_stream.flush()
            continue

        if not isinstance(message, dict):
            continue

        response = process_jsonrpc_message(message, default_fixtures_dir=default_fixtures_dir)
        if response is not None:
            out_stream.write(json.dumps(response) + "\n")
            out_stream.flush()
    return 0


def print_mcp_client_config(fixtures_dir: str = ".tracereplay/fixtures") -> int:
    """Print ready-to-paste MCP client JSON config for Antigravity, Cursor, or Claude Code."""
    snippet = {
        "mcpServers": {
            "tracereplay": {
                "command": sys.executable,
                "args": ["-m", "tracereplay", "mcp", "--dir", fixtures_dir],
            }
        }
    }
    print(json.dumps(snippet, indent=2))
    return 0
