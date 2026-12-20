"""Command-line interface (CLI) for TraceReplay.

Provides terminal inspection, provider environment checks, fixture statistics,
and interactive welcome banners.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path

from tracereplay import __version__
from tracereplay.cli_commands import (
    diff_sessions,
    init_project,
    launch_ui,
    run_script,
    sync_fixtures,
)
from tracereplay.guardrails.pricing import calculate_token_cost
from tracereplay.mcp_server import print_mcp_client_config, serve_mcp_stdio

_ASCII_BANNER = "\n".join(
    [
        r"  _____                     ____            _",
        r" |_   _| __ __ _  ___ ___  |  _ \ ___ _ __ | | __ _ _   _",
        r"   | || '__/ _` |/ __/ _ \ | |_) / _ \ '_ \| |/ _` | | | |",
        r"   | || | | (_| | (_|  __/ |  _ <  __/ |_) | | (_| | |_| |",
        r"   |_||_|  \__,_|\___\___| |_| \_\___| .__/|_|\__,_|\__, |",
        r"                                     |_|            |___/",
    ]
)


def _supports_color() -> bool:
    """Return True if the current terminal output stream supports ANSI color codes."""
    return hasattr(sys.stdout, "isatty") and sys.stdout.isatty()


def _is_sdk_installed(module_name: str) -> bool:
    """Safely check if a Python module or submodule is installed."""
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ModuleNotFoundError, ValueError, AttributeError):
        return False


def print_banner() -> None:
    """Display the TraceReplay ASCII art banner and project summary."""
    cyan = "\033[96m" if _supports_color() else ""
    bold = "\033[1m" if _supports_color() else ""
    reset = "\033[0m" if _supports_color() else ""
    green = "\033[92m" if _supports_color() else ""

    print(f"{cyan}{_ASCII_BANNER}{reset}")
    print(f" {bold}TraceReplay{reset} - Deterministic Testing & Replay for AI Agents & LLMs")
    print(f" Version: {green}v{__version__}{reset} | License: {bold}MIT{reset}")
    print(" https://github.com/rakshithkumar608/TraceReplay\n")


def check_providers() -> None:
    """Inspect and report the status of major AI provider SDKs and environment keys."""
    print_banner()
    bold = "\033[1m" if _supports_color() else ""
    green = "\033[92m" if _supports_color() else ""
    yellow = "\033[93m" if _supports_color() else ""
    red = "\033[91m" if _supports_color() else ""
    reset = "\033[0m" if _supports_color() else ""

    providers = [
        ("OpenAI", "openai", "OPENAI_API_KEY"),
        ("Anthropic Claude", "anthropic", "ANTHROPIC_API_KEY"),
        ("Google Gemini", "google.genai", "GEMINI_API_KEY"),
        ("Groq", "groq", "GROQ_API_KEY"),
        ("Mistral AI", "mistralai", "MISTRAL_API_KEY"),
        ("DeepSeek", "openai", "DEEPSEEK_API_KEY"),
        ("Ollama (Local)", None, "OLLAMA_HOST"),
    ]

    print(f"{bold}Provider SDK & Environment Health Check:{reset}")
    print("-" * 65)
    print(f" {'Provider':<18} | {'SDK Status':<16} | {'API Key Status'}")
    print("-" * 65)

    for name, module_name, env_key in providers:
        if module_name:
            is_installed = _is_sdk_installed(module_name)
            sdk_str = f"{green}Installed{reset}" if is_installed else f"{red}Not Installed{reset}"
        else:
            sdk_str = f"{yellow}Local HTTP{reset}"

        key_set = bool(os.getenv(env_key))
        key_str = f"{green}Detected ({env_key}){reset}" if key_set else f"{yellow}Not Set{reset}"

        print(f" {name:<18} | {sdk_str:<25} | {key_str}")

    print("-" * 65)
    print(f"\n{bold}Tip:{reset} Install missing providers using:")
    print('  pip install "tracereplay[openai]"')
    print('  pip install "tracereplay[all]"\n')


def print_stats(fixtures_dir: str = ".tracereplay/fixtures") -> None:
    """Scan local fixtures directory and print recorded interaction statistics."""
    print_banner()
    bold = "\033[1m" if _supports_color() else ""
    green = "\033[92m" if _supports_color() else ""
    reset = "\033[0m" if _supports_color() else ""

    p = Path(fixtures_dir)
    if not p.exists() or not p.is_dir():
        print(f"No fixtures directory found at '{fixtures_dir}'.")
        print("Record your first test using: pytest --tracereplay-mode=record\n")
        return

    files = list(p.glob("*.json"))
    if not files:
        print(f"Zero fixtures found in '{fixtures_dir}'.")
        return

    total_sessions = len(files)
    total_interactions = 0
    total_tokens = 0
    estimated_usd = 0.0

    for file_path in files:
        try:
            with open(file_path, encoding="utf-8") as f:
                data = json.load(f)
                interactions = data.get("interactions", [])
                total_interactions += len(interactions)
                for item in interactions:
                    req = item.get("request", {})
                    resp = item.get("response", {})
                    model = req.get("model", "gpt-4o")
                    usage = resp.get("usage", {})
                    p_tok = usage.get("prompt_tokens", 0)
                    c_tok = usage.get("completion_tokens", 0)
                    total_tokens += p_tok + c_tok
                    estimated_usd += calculate_token_cost(model, p_tok, c_tok)
        except Exception:
            pass

    print(f"{bold}Recorded Fixture Metrics ({fixtures_dir}):{reset}")
    print("-" * 55)
    print(f"  Total Fixture Files:      {total_sessions:,}")
    print(f"  Total Interactions:       {total_interactions:,}")
    print(f"  Total Tokens Recorded:    {total_tokens:,}")
    print(f"  Estimated Cost Saved:     {green}${estimated_usd:.4f} USD{reset}")
    print("-" * 55)
    print(f"Every replay execution saves {green}${estimated_usd:.4f} USD{reset} in API costs!\n")


def main() -> None:
    """CLI entry point for tracereplay."""
    parser = argparse.ArgumentParser(
        prog="tracereplay",
        description="TraceReplay: Deterministic replay & testing for LLMs & AI agents.",
    )
    parser.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command", help="TraceReplay commands")

    # banner
    subparsers.add_parser("banner", help="Print the TraceReplay ASCII banner")

    # doctor / check
    subparsers.add_parser("check", help="Check installed AI provider SDKs and environment keys")

    # stats
    stats_parser = subparsers.add_parser("stats", help="Display recorded fixture savings & metrics")
    stats_parser.add_argument(
        "--dir",
        default=".tracereplay/fixtures",
        help="Path to fixtures directory (default: .tracereplay/fixtures)",
    )

    # init
    init_parser = subparsers.add_parser(
        "init", help="Initialize a workspace with TraceReplay config and fixtures folder"
    )
    init_parser.add_argument(
        "--dir",
        default=".",
        help="Target project directory (default: current directory)",
    )
    init_parser.add_argument(
        "--fixtures-dir",
        default=".tracereplay/fixtures",
        help="Fixtures directory relative to project root",
    )
    init_parser.add_argument(
        "--mode",
        choices=["auto", "record", "replay", "passthrough"],
        default="auto",
        help="Default TraceReplay mode in .tracereplay.toml",
    )
    init_parser.add_argument(
        "--example",
        action="store_true",
        help="Create a starter pytest file at tests/test_tracereplay_starter.py",
    )
    init_parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing .tracereplay.toml or starter test file",
    )

    # diff
    diff_parser = subparsers.add_parser(
        "diff", help="Compare two recorded sessions (tokens, cost, latency, semantic drift)"
    )
    diff_parser.add_argument("session_a", help="Baseline fixture path or name")
    diff_parser.add_argument("session_b", help="Candidate fixture path or name")
    diff_parser.add_argument(
        "--dir",
        default=".tracereplay/fixtures",
        help="Fixtures directory for resolving names (default: .tracereplay/fixtures)",
    )
    diff_parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output structured JSON diff for CI/scripts",
    )

    # sync
    sync_parser = subparsers.add_parser(
        "sync", help="Upload local fixtures to the TraceReplay Platform backend"
    )
    sync_parser.add_argument(
        "--dir",
        default=".tracereplay/fixtures",
        help="Path to local fixtures directory (default: .tracereplay/fixtures)",
    )
    sync_parser.add_argument(
        "--url",
        default="http://localhost:8000/api/v1",
        help="TraceReplay Platform API base URL (default: http://localhost:8000/api/v1)",
    )
    sync_parser.add_argument(
        "--project",
        default="default-project",
        help="Target project slug (default: default-project)",
    )
    sync_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview what would be synced without sending network requests",
    )

    # ui
    ui_parser = subparsers.add_parser(
        "ui", help="Start the local TraceReplay web dashboard (backend + frontend)"
    )
    ui_parser.add_argument(
        "--backend-port",
        type=int,
        default=8000,
        help="FastAPI backend port (default: 8000)",
    )
    ui_parser.add_argument(
        "--frontend-port",
        type=int,
        default=3000,
        help="Next.js dashboard port (default: 3000)",
    )
    ui_parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not automatically open the browser",
    )
    ui_parser.add_argument(
        "--platform-dir",
        default="platform",
        help="Path to platform/ directory (default: platform)",
    )
    ui_parser.add_argument(
        "--local",
        action="store_true",
        dest="local_only",
        help="Force local filesystem mode (ignore Supabase env credentials)",
    )

    # run (zero-code runner)
    run_parser = subparsers.add_parser(
        "run",
        help="Run any Python script or module with zero-code TraceReplay instrumentation",
    )
    run_parser.add_argument(
        "target",
        help="Path to Python script (e.g. agent.py) or module name with -m",
    )
    run_parser.add_argument(
        "script_args",
        nargs=argparse.REMAINDER,
        help="Optional arguments forwarded to the target script",
    )
    run_parser.add_argument(
        "-m",
        "--module",
        action="store_true",
        dest="is_module",
        help="Run target as a Python module (like `python -m pkg.mod`)",
    )
    run_parser.add_argument(
        "--name",
        default=None,
        help="Session fixture name (defaults to script stem or module name)",
    )
    run_parser.add_argument(
        "--mode",
        choices=["auto", "record", "replay", "passthrough"],
        default=None,
        help="Execution mode (defaults to .tracereplay.toml / env / auto)",
    )
    run_parser.add_argument(
        "--dir",
        default=None,
        help="Custom fixtures directory",
    )
    run_parser.add_argument(
        "--fork-at-step",
        type=int,
        default=None,
        help="Replay steps 0..N-1 from disk, then fork into live recording at step N",
    )
    run_parser.add_argument(
        "--fork-name",
        default=None,
        help="Output session name when --fork-at-step triggers",
    )
    run_parser.add_argument(
        "--max-cost",
        type=float,
        default=None,
        help="Abort execution if estimated cost exceeds this USD budget",
    )
    run_parser.add_argument(
        "--max-tokens",
        type=int,
        default=None,
        help="Abort execution if total tokens exceed this limit",
    )

    # mcp
    mcp_parser = subparsers.add_parser(
        "mcp",
        help="Start the TraceReplay MCP stdio server for AI IDEs (Antigravity, Cursor, Claude)",
    )
    mcp_parser.add_argument(
        "--dir",
        default=".tracereplay/fixtures",
        help="Default fixtures directory served by MCP tools (default: .tracereplay/fixtures)",
    )
    mcp_parser.add_argument(
        "--print-config",
        action="store_true",
        help="Print ready-to-paste MCP server JSON config instead of starting stdio loop",
    )

    args = parser.parse_args()

    if args.command == "banner":
        print_banner()
    elif args.command == "check":
        check_providers()
    elif args.command == "stats":
        print_stats(fixtures_dir=args.dir)
    elif args.command == "init":
        code = init_project(
            project_dir=args.dir,
            fixtures_dir=args.fixtures_dir,
            mode=args.mode,
            with_example=args.example,
            force=args.force,
        )
        if code != 0:
            raise SystemExit(code)
    elif args.command == "diff":
        code = diff_sessions(
            session_a=args.session_a,
            session_b=args.session_b,
            fixtures_dir=args.dir,
            as_json=args.as_json,
        )
        if code != 0:
            raise SystemExit(code)
    elif args.command == "sync":
        code = sync_fixtures(
            fixtures_dir=args.dir,
            api_url=args.url,
            project_slug=args.project,
            dry_run=args.dry_run,
        )
        if code != 0:
            raise SystemExit(code)
    elif args.command == "ui":
        code = launch_ui(
            backend_port=args.backend_port,
            frontend_port=args.frontend_port,
            no_browser=args.no_browser,
            platform_dir=args.platform_dir,
            local_only=args.local_only,
        )
        if code != 0:
            raise SystemExit(code)
    elif args.command == "run":
        code = run_script(
            target=args.target,
            script_args=args.script_args,
            session_name=args.name,
            mode=args.mode,
            fixtures_dir=args.dir,
            is_module=args.is_module,
            fork_at_step=args.fork_at_step,
            fork_session_name=args.fork_name,
            max_cost_usd=args.max_cost,
            max_tokens=args.max_tokens,
        )
        if code != 0:
            raise SystemExit(code)
    elif args.command == "mcp":
        if args.print_config:
            print_mcp_client_config(fixtures_dir=args.dir)
        else:
            serve_mcp_stdio(default_fixtures_dir=args.dir)
    else:
        # Default behavior when invoked without arguments: display banner & quickstart
        print_banner()
        print("Usage:")
        print("  tracereplay run app.py   Run any AI script with zero code changes")
        print("  tracereplay mcp          Start MCP server for AI IDEs (--print-config)")
        print("  tracereplay init         Set up .tracereplay.toml and fixtures folder")
        print("  tracereplay check        Check provider SDKs and environment API keys")
        print("  tracereplay stats        View recorded tokens, interactions, and $ savings")
        print("  tracereplay diff A B     Compare two recorded sessions step-by-step")
        print("  tracereplay sync         Upload local fixtures to the Platform backend")
        print("  tracereplay ui --local   Launch the local visual dashboard")
        print("  tracereplay --help       Show full CLI options")
        print("  pytest -v                Run test suite with deterministic replay\n")


if __name__ == "__main__":
    main()
