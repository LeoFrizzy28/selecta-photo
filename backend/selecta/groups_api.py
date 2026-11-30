"""Endpoint dei gruppi (Fase 5): elenco, unione e divisione manuali."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi import Path as PathParam
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from .db import connect
from .evaluation import scene_picks
from .groups import GroupError, ensure_groups, merge_groups, split_group
from .groups import list_groups as _list_groups
from .security import require_same_origin

# Stessi limiti degli id nel percorso (sessions.py): interi positivi entro il massimo di SQLite.
SQLITE_MAX_ID = 2**63 - 1
RowId = Annotated[int, PathParam(ge=1, le=SQLITE_MAX_ID)]
BodyId = Annotated[StrictInt, Field(ge=1, le=SQLITE_MAX_ID)]

MAX_IDS = 10_000

# Come per le sessioni: tutto il router richiede la protezione CSRF (403 se cross-site).
router = APIRouter(prefix="/api/sessions", dependencies=[Depends(require_same_origin)])


class MergeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    group_ids: list[BodyId] = Field(min_length=1, max_length=MAX_IDS)


class SplitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    photo_ids: list[BodyId] = Field(min_length=1, max_length=MAX_IDS)


def list_groups(conn, session_id: int, cfg) -> list[dict]:
    """Gruppi con `ai_pick` e `recommended_photo` secondo `evaluation.scene_picks` (la stessa
    regola di `/decisions`: in Strict mai uno scarto evidente)."""
    return scene_picks(conn, session_id, cfg, _list_groups(conn, session_id))


def _check_session(conn, session_id: int) -> None:
    if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
        raise HTTPException(status_code=404, detail="Session not found")


@router.get("/{session_id}/groups")
def get_groups(session_id: RowId, request: Request) -> list[dict]:
    """Scene della sessione in ordine di orario. I gruppi si calcolano (o si aggiornano)
    solo se i dati o le soglie sono cambiati dall'ultima volta."""
    cfg = request.app.state.config
    conn = connect()
    try:
        _check_session(conn, session_id)
        ensure_groups(conn, session_id, cfg.grouping)
        return list_groups(conn, session_id, cfg)
    finally:
        conn.close()


@router.post("/{session_id}/groups/merge")
def merge(session_id: RowId, body: MergeBody, request: Request) -> list[dict]:
    """Unisce i gruppi indicati nel primo per id. Restituisce l'elenco aggiornato."""
    cfg = request.app.state.config
    conn = connect()
    try:
        _check_session(conn, session_id)
        try:
            merge_groups(conn, session_id, body.group_ids, cfg.grouping)
        except GroupError as e:
            raise HTTPException(status_code=e.status, detail=e.message) from None
        return list_groups(conn, session_id, cfg)
    finally:
        conn.close()


@router.post("/{session_id}/groups/{group_id}/split")
def split(session_id: RowId, group_id: RowId, body: SplitBody, request: Request) -> list[dict]:
    """Sposta le foto indicate in un nuovo gruppo. Restituisce l'elenco aggiornato."""
    cfg = request.app.state.config
    conn = connect()
    try:
        _check_session(conn, session_id)
        try:
            split_group(conn, session_id, group_id, body.photo_ids, cfg.grouping)
        except GroupError as e:
            raise HTTPException(status_code=e.status, detail=e.message) from None
        return list_groups(conn, session_id, cfg)
    finally:
        conn.close()
