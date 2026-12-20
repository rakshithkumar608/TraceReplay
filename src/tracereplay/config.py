"""Configuration manager for TraceReplay.

Supports settings via defaults, `.tracereplay.toml` (or `[tool.tracereplay]` in
`pyproject.toml`), environment variables (`TRACEREPLAY_*`), and programmatic
overrides via `configure(...)`.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from tracereplay.exceptions import ConfigurationError
from tracereplay.models import ReplayMode


def _get_env_bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("true", "1", "yes", "on")


def _get_env_list(name: str, default: list[str]) -> list[str]:
    val = os.getenv(name)
    if not val:
        return default
    return [item.strip().lower() for item in val.split(",") if item.strip()]


def _parse_toml_bytes(raw_bytes: bytes) -> dict[str, Any]:
    """Parse TOML bytes using stdlib tomllib (3.11+) or a minimal fallback for 3.10."""
    if sys.version_info >= (3, 11):
        import tomllib

        loaded = tomllib.loads(raw_bytes.decode("utf-8"))
        return loaded if isinstance(loaded, dict) else {}

    # Python 3.10 fallback for simple [section] + key = value pairs
    result: dict[str, Any] = {}
    current: dict[str, Any] = result
    for raw_line in raw_bytes.decode("utf-8").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            target = result
            for part in section.split("."):
                part = part.strip()
                nxt = target.get(part)
                if not isinstance(nxt, dict):
                    nxt = {}
                    target[part] = nxt
                target = nxt
            current = target
            continue
        if "=" in line:
            key, raw_val = line.split("=", 1)
            key = key.strip()
            val_str = raw_val.strip()
            if (val_str.startswith('"') and val_str.endswith('"')) or (
                val_str.startswith("'") and val_str.endswith("'")
            ):
                current[key] = val_str[1:-1]
            elif val_str.lower() in ("true", "false"):
                current[key] = val_str.lower() == "true"
            else:
                try:
                    current[key] = int(val_str) if "." not in val_str else float(val_str)
                except ValueError:
                    current[key] = val_str
    return result


def _discover_toml_settings(start_dir: Path | None = None) -> dict[str, Any]:
    """Search upward for `.tracereplay.toml` or `[tool.tracereplay]` in `pyproject.toml`."""
    current = (start_dir or Path.cwd()).resolve()
    for directory in (current, *current.parents):
        dot_file = directory / ".tracereplay.toml"
        if dot_file.is_file():
            try:
                parsed = _parse_toml_bytes(dot_file.read_bytes())
                section = parsed.get("tracereplay", parsed)
                return dict(section) if isinstance(section, dict) else {}
            except Exception:
                return {}

        pyproject = directory / "pyproject.toml"
        if pyproject.is_file():
            try:
                parsed = _parse_toml_bytes(pyproject.read_bytes())
                tool = parsed.get("tool")
                if isinstance(tool, dict) and isinstance(tool.get("tracereplay"), dict):
                    return dict(tool["tracereplay"])
            except Exception:
                return {}
    return {}


class TraceReplayConfig(BaseModel):
    # Global configuration settings for TraceReplay.

    mode: ReplayMode = Field(default=ReplayMode.AUTO)
    fixtures_dir: Path = Field(default=Path(".tracereplay/fixtures"))
    redact_keys: list[str] = Field(
        default_factory=lambda: [
            "authorization",
            "api-key",
            "x-api-key",
            "openai-api-key",
            "anthropic-api-key",
            "gemini-api-key",
        ]
    )

    redact_patterns: list[str] = Field(default_factory=list)
    simulate_latency: bool = Field(default=False)
    match_parameters: bool = Field(default=True)
    ignored_parameters: list[str] = Field(
        default_factory=lambda: ["seed", "user", "request_id", "timestamp"]
    )
    strict_ordering: bool = Field(default=True)
    allow_streaming: bool = Field(default=True)
    max_fixture_size_mb: float = Field(default=50.0, ge=1.0)
    semantic_matching: bool = Field(default=False)
    semantic_threshold: float = Field(default=0.85, ge=0.0, le=1.0)
    semantic_action: str = Field(default="accept")
    freeze_time: bool | str | None = Field(default=None)

    @classmethod
    def from_env(cls, start_dir: Path | None = None) -> TraceReplayConfig:
        """Create configuration populated from `.tracereplay.toml` then env overrides."""
        file_cfg = _discover_toml_settings(start_dir=start_dir)

        raw_mode = os.getenv("TRACEREPLAY_MODE")
        if raw_mode is None:
            raw_mode = str(file_cfg.get("mode", "auto"))
        raw_mode = raw_mode.lower()
        try:
            mode = ReplayMode(raw_mode)
        except ValueError as err:
            valid_modes = [m.value for m in ReplayMode]
            raise ConfigurationError(
                f"Invalid TRACEREPLAY_MODE '{raw_mode}'. Valid modes: {valid_modes}"
            ) from err

        raw_fixtures_dir = os.getenv("TRACEREPLAY_DIR") or file_cfg.get("fixtures_dir")
        fixtures_dir = (
            Path(str(raw_fixtures_dir)) if raw_fixtures_dir else Path(".tracereplay/fixtures")
        )

        default_redact = [
            "authorization",
            "api-key",
            "x-api-key",
            "openai-api-key",
            "anthropic-api-key",
            "gemini-api-key",
        ]
        if isinstance(file_cfg.get("redact_keys"), list):
            default_redact = [str(k).strip().lower() for k in file_cfg["redact_keys"]]
        redact_keys = _get_env_list("TRACEREPLAY_REDACT_KEYS", default=default_redact)

        default_ignored = ["seed", "user", "request_id", "timestamp"]
        if isinstance(file_cfg.get("ignored_parameters"), list):
            default_ignored = [str(p).strip().lower() for p in file_cfg["ignored_parameters"]]
        ignored_params = _get_env_list("TRACEREPLAY_IGNORED_PARAMS", default=default_ignored)

        raw_freeze = os.getenv("TRACEREPLAY_FREEZE_TIME")
        freeze_time_val: bool | str | None = file_cfg.get("freeze_time")
        if raw_freeze is not None:
            if raw_freeze.strip().lower() in ("true", "1", "yes"):
                freeze_time_val = True
            elif raw_freeze.strip().lower() in ("false", "0", "no"):
                freeze_time_val = False
            else:
                freeze_time_val = raw_freeze.strip()

        raw_threshold = os.getenv("TRACEREPLAY_SEMANTIC_THRESHOLD")
        semantic_threshold = (
            float(raw_threshold)
            if raw_threshold is not None
            else float(file_cfg.get("semantic_threshold", 0.85))
        )

        semantic_action = (
            os.getenv("TRACEREPLAY_SEMANTIC_ACTION")
            or str(file_cfg.get("semantic_action", "accept"))
        ).lower()

        return cls(
            mode=mode,
            fixtures_dir=fixtures_dir,
            redact_keys=redact_keys,
            ignored_parameters=ignored_params,
            simulate_latency=_get_env_bool(
                "TRACEREPLAY_SIMULATE_LATENCY", bool(file_cfg.get("simulate_latency", False))
            ),
            match_parameters=_get_env_bool(
                "TRACEREPLAY_MATCH_PARAMETERS", bool(file_cfg.get("match_parameters", True))
            ),
            strict_ordering=_get_env_bool(
                "TRACEREPLAY_STRICT_ORDERING", bool(file_cfg.get("strict_ordering", True))
            ),
            allow_streaming=_get_env_bool(
                "TRACEREPLAY_ALLOW_STREAMING", bool(file_cfg.get("allow_streaming", True))
            ),
            semantic_matching=_get_env_bool(
                "TRACEREPLAY_SEMANTIC_MATCHING", bool(file_cfg.get("semantic_matching", False))
            ),
            semantic_threshold=semantic_threshold,
            semantic_action=semantic_action,
            freeze_time=freeze_time_val,
        )


# Global singleton configuration instance
_GLOBAL_CONFIG: TraceReplayConfig | None = None


def get_config() -> TraceReplayConfig:
    """Retrieve the current active TraceReplay configuration."""
    global _GLOBAL_CONFIG
    if _GLOBAL_CONFIG is None:
        _GLOBAL_CONFIG = TraceReplayConfig.from_env()
    return _GLOBAL_CONFIG


def configure(**kwargs: Any) -> TraceReplayConfig:
    """Update global configuration parameters programmatically."""
    global _GLOBAL_CONFIG
    current = get_config().model_dump()
    current.update(kwargs)
    _GLOBAL_CONFIG = TraceReplayConfig(**current)
    return _GLOBAL_CONFIG


def reset_config() -> None:
    """Reset the global configuration to environment/default settings."""
    global _GLOBAL_CONFIG
    _GLOBAL_CONFIG = None
