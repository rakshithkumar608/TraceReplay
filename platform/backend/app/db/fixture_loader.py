from __future__ import annotations

import contextlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from .models import InteractionRead, SessionStatusEnum, TestSessionRead

logger = logging.getLogger(__name__)

DEFAULT_LOCAL_PROJECT_ID = UUID("00000000-0000-0000-0000-000000000001")


def stable_uuid(raw_id: Any, fallback_key: str) -> UUID:
    """Return a valid UUID from raw_id, or a deterministic UUIDv5 from fallback_key."""
    if isinstance(raw_id, str) and raw_id.strip():
        try:
            return UUID(raw_id.strip())
        except ValueError:
            return uuid5(NAMESPACE_URL, f"tracereplay:{raw_id.strip()}")
    return uuid5(NAMESPACE_URL, f"tracereplay:{fallback_key}")


def _parse_datetime(raw: Any, fallback_path: Path) -> datetime:
    """Parse an ISO-8601 timestamp or fall back to the fixture file mtime."""
    if isinstance(raw, str) and raw.strip():
        try:
            return datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        except ValueError:
            pass
    try:
        return datetime.fromtimestamp(fallback_path.stat().st_mtime, tz=timezone.utc)
    except OSError:
        return datetime.now(timezone.utc)


def _estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Calculate USD cost using the SDK pricing table when cost isn't stored."""
    if prompt_tokens == 0 and completion_tokens == 0:
        return 0.0
    try:
        from tracereplay.guardrails.pricing import calculate_token_cost

        return float(calculate_token_cost(model, prompt_tokens, completion_tokens))
    except Exception:
        return 0.0


def _parse_interaction(
    inter: dict[str, Any],
    idx: int,
    session_id: UUID,
    session_created_at: datetime,
    fixture_key: str,
) -> InteractionRead:
    """Normalize either an SDK v1.0 or flat interaction dict into InteractionRead."""
    req = inter.get("request")
    req_dict = req if isinstance(req, dict) else {}

    resp = inter.get("response")
    resp_dict = resp if isinstance(resp, dict) else {}

    usage = resp_dict.get("usage")
    usage_dict = usage if isinstance(usage, dict) else {}

    provider = str(inter.get("provider") or req_dict.get("provider") or "unknown")
    model = str(inter.get("model") or req_dict.get("model") or "unknown")

    prompt_tokens = int(inter.get("prompt_tokens") or usage_dict.get("prompt_tokens") or 0)
    completion_tokens = int(
        inter.get("completion_tokens") or usage_dict.get("completion_tokens") or 0
    )

    raw_cost = inter.get("cost_usd")
    if raw_cost is None:
        raw_cost = usage_dict.get("estimated_cost_usd")
    cost_usd = (
        float(raw_cost)
        if raw_cost is not None
        else _estimate_cost(model, prompt_tokens, completion_tokens)
    )

    raw_latency = inter.get("latency_ms")
    if raw_latency is None:
        raw_latency = inter.get("duration_ms")
    latency_ms = float(raw_latency) if raw_latency is not None else 0.0

    raw_step = inter.get("step_index") if "step_index" in inter else inter.get("index", idx)
    step_index = int(raw_step) if raw_step is not None else idx

    raw_ts = inter.get("timestamp") or inter.get("created_at")
    created_at = session_created_at
    if isinstance(raw_ts, str) and raw_ts.strip():
        with contextlib.suppress(ValueError):
            created_at = datetime.fromisoformat(raw_ts.strip().replace("Z", "+00:00"))

    inter_id = stable_uuid(
        inter.get("id") or inter.get("interaction_id"),
        f"{fixture_key}:step:{step_index}",
    )

    return InteractionRead(
        id=inter_id,
        session_id=session_id,
        step_index=step_index,
        provider=provider,
        model=model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=cost_usd,
        latency_ms=latency_ms,
        request_payload=req_dict,
        response_payload=resp_dict,
        created_at=created_at,
    )


def parse_fixture_file(fixture_file: Path) -> tuple[TestSessionRead, list[InteractionRead]] | None:
    """Parse a single local fixture JSON file into session and interaction models."""
    try:
        with open(fixture_file, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as exc:
        logger.warning("Skipping unreadable fixture %s: %s", fixture_file, exc)
        return None

    if not isinstance(data, dict):
        return None

    fixture_key = fixture_file.name
    session_name = str(data.get("session_name") or data.get("name") or fixture_file.stem)
    session_id = stable_uuid(data.get("session_id"), f"fixture:{fixture_key}")
    created_at = _parse_datetime(data.get("created_at"), fixture_file)

    raw_interactions = data.get("interactions")
    interaction_items = raw_interactions if isinstance(raw_interactions, list) else []
    interactions = [
        _parse_interaction(item, idx, session_id, created_at, fixture_key)
        for idx, item in enumerate(interaction_items)
        if isinstance(item, dict)
    ]

    total_tokens = sum(i.prompt_tokens + i.completion_tokens for i in interactions)
    total_cost = round(sum(i.cost_usd for i in interactions), 8)
    total_duration = sum(i.latency_ms for i in interactions)

    raw_status = str(data.get("status") or "").lower()
    if raw_status == SessionStatusEnum.FAILED.value:
        status = SessionStatusEnum.FAILED
    elif raw_status == SessionStatusEnum.DRIFT_DETECTED.value:
        status = SessionStatusEnum.DRIFT_DETECTED
    else:
        status = SessionStatusEnum.PASSED

    raw_mode = data.get("mode")
    metadata = data.get("metadata")
    meta_dict = metadata if isinstance(metadata, dict) else {}
    mode = str(raw_mode or meta_dict.get("mode") or "replay")

    session = TestSessionRead(
        id=session_id,
        project_id=DEFAULT_LOCAL_PROJECT_ID,
        session_name=session_name,
        mode=mode,
        status=status,
        duration_ms=total_duration,
        total_interactions=len(interactions),
        total_tokens=total_tokens,
        total_cost_usd=total_cost,
        fixture_storage_path=str(fixture_file),
        metadata=meta_dict,
        created_at=created_at,
    )
    return session, interactions


def load_local_fixtures(
    fixtures_dir: Path,
) -> list[tuple[TestSessionRead, list[InteractionRead]]]:
    """Load and parse all JSON fixtures from a directory, newest first."""
    if not fixtures_dir.exists() or not fixtures_dir.is_dir():
        return []

    parsed: list[tuple[TestSessionRead, list[InteractionRead]]] = []
    for fixture_file in sorted(fixtures_dir.glob("*.json")):
        result = parse_fixture_file(fixture_file)
        if result is not None:
            parsed.append(result)

    parsed.sort(key=lambda pair: pair[0].created_at, reverse=True)
    return parsed
