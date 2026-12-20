"""Interactions and LLM call timeline API endpoints."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status

from ...config import get_settings
from ...db.client import extract_records, get_supabase_client
from ...db.fixture_loader import load_local_fixtures
from ...db.models import InteractionRead

router = APIRouter(prefix="/interactions", tags=["Interactions"])


@router.get("", response_model=list[InteractionRead], status_code=status.HTTP_200_OK)
def list_interactions(
    session_id: UUID | None = None,
    limit: int = Query(100, ge=1, le=500),  # noqa: B008
    offset: int = Query(0, ge=0),  # noqa: B008
) -> list[InteractionRead]:
    """Retrieve recorded LLM interaction events with request/response payloads."""
    settings = get_settings()

    if settings.is_local_mode:
        fixtures_path = settings.get_resolved_fixtures_dir()
        interactions: list[InteractionRead] = []

        for session, sess_interactions in load_local_fixtures(fixtures_path):
            if session_id and session.id != session_id:
                continue
            interactions.extend(sess_interactions)

        return interactions[offset : offset + limit]

    client = get_supabase_client()
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase client is not available",
        )

    query = client.table("interactions").select("*")
    if session_id:
        query = query.eq("session_id", str(session_id))

    response = query.order("step_index", desc=False).range(offset, offset + limit - 1).execute()
    records = extract_records(response.data)
    return [InteractionRead(**item) for item in records]


@router.get("/{interaction_id}", response_model=InteractionRead, status_code=status.HTTP_200_OK)
def get_interaction(interaction_id: UUID) -> InteractionRead:
    """Retrieve full request and response payloads for a single interaction."""
    settings = get_settings()

    if settings.is_local_mode:
        fixtures_path = settings.get_resolved_fixtures_dir()
        for _, sess_interactions in load_local_fixtures(fixtures_path):
            for inter in sess_interactions:
                if inter.id == interaction_id:
                    return inter
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Interaction '{interaction_id}' not found in local mode",
        )

    client = get_supabase_client()
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase client is not available",
        )

    response = client.table("interactions").select("*").eq("id", str(interaction_id)).execute()
    records = extract_records(response.data)
    if not records:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Interaction with ID '{interaction_id}' not found",
        )

    return InteractionRead(**records[0])
