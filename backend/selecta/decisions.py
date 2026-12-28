"""Decisioni di revisione (Fase 8): scelta dell'AI e correzione dell'utente, distinte.

Tabella `decisions` (una riga per foto e origine):
- `source = 'user'`: correzione dell'utente (`keep` o `reject`); vince sempre sull'AI;
- `source = 'ai'`: istantanea della scelta dell'AI (la foto consigliata del gruppo) salvata la
  prima volta che l'utente corregge quel gruppo, così il confronto resta anche se i punteggi
  cambiano. Dalla Fase 10 ogni decisione diversa dalla proposta dell'AI aggiorna anche il
  registro delle correzioni (`learning.py`), che punta a questa tabella senza copiarne la scelta.

Senza correzione, in ogni gruppo vale la foto scelta dall'AI (o, senza valutazione AI, quella
consigliata dall'analisi locale). «Your pick» SOSTITUISCE la scelta dell'AI: se in un gruppo
l'utente tiene almeno una foto, si tengono solo le foto che ha tenuto lui (la scelta dell'AI resta
solo se l'utente la conferma). Uno scarto da solo toglie la foto e basta.

Le decisioni non dipendono dall'id del gruppo (`group_id` è solo informativo): sopravvivono a
unioni e divisioni.

`PUT /api/decisions` riceve la sessione nel corpo: foto e gruppi devono appartenere a quella
sessione, altrimenti 422 senza modificare nulla.
"""

from __future__ import annotations

import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from .db import connect, touch_session
from .evaluation import scene_picks, session_results
from .groups import ensure_groups
from .groups import list_groups as _list_groups
from .learning import update_correction
from .security import require_same_origin
from .sessions import RowId

SQLITE_MAX_ID = 2**63 - 1
BodyId = Annotated[StrictInt, Field(ge=1, le=SQLITE_MAX_ID)]
Choice = Literal["keep", "reject", "clear"]  # clear = torna alla scelta dell'AI

router = APIRouter(dependencies=[Depends(require_same_origin)])


class DecisionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    photo_id: BodyId
    group_id: BodyId | None = None
    choice: Choice


class DecisionsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: BodyId
    decisions: list[DecisionItem] = Field(min_length=1, max_length=100_000)


def fail(status: int, kind: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"error": kind})


def review_state(conn: sqlite3.Connection, session_id: int, cfg, *, ensure: bool = True) -> dict:
    """Stato della revisione: gruppi, scelte dell'AI, correzioni e foto tenute (effettive).

    `kept` ha una riga per ogni foto tenuta, nell'ordine delle scene: `{photo_id, group_index}`
    (`group_index` parte da 1). Lo usano l'esportazione, le statistiche e l'interfaccia, così
    il conto è lo stesso ovunque.

    Proposta di ogni scena: `evaluation.scene_picks`, la stessa regola di `/groups` (in Strict
    la migliore foto pulita, mai uno scarto evidente; nessuna se la scena ha solo scarti).
    L'utente può sempre tenere una foto a mano.
    """
    if ensure:
        ensure_groups(conn, session_id, cfg.grouping)
    groups = scene_picks(conn, session_id, cfg, _list_groups(conn, session_id))
    user = {
        r["photo_id"]: r["choice"]
        for r in conn.execute(
            "SELECT photo_id, choice FROM decisions "
            "WHERE session_id = ? AND source = 'user' AND photo_id IS NOT NULL",
            (session_id,),
        )
    }
    kept: list[dict] = []
    reviewed = 0
    for g in groups:
        default = g["ai_pick"] if g["ai_pick"] is not None else g["recommended_photo"]
        if any(pid in user for pid in g["photo_ids"]):
            reviewed += 1
        # «Your pick» sostituisce la scelta dell'AI: con una foto tenuta dall'utente nel gruppo,
        # la scelta predefinita non vale più (resta solo se l'utente la tiene esplicitamente).
        if any(user.get(pid) == "keep" for pid in g["photo_ids"]):
            default = None
        for pid in g["photo_ids"]:
            choice = user.get(pid)
            if choice == "keep" or (choice is None and pid == default):
                kept.append({"photo_id": pid, "group_index": g["index"], "group_id": g["id"]})
    return {"groups": groups, "user": user, "kept": kept, "reviewed_groups": reviewed}


def selected_count(conn: sqlite3.Connection, session_id: int, cfg) -> int:
    """Foto tenute di una sessione, per l'elenco delle sessioni. Non ricalcola i gruppi."""
    return len(review_state(conn, session_id, cfg, ensure=False)["kept"])


@router.put("/api/decisions")
def put_decisions(body: DecisionsBody, request: Request) -> dict:
    cfg = request.app.state.config
    if len(body.decisions) > cfg.export.max_decisions_per_request:
        raise fail(422, "too_many_decisions")
    conn = connect()
    try:
        if (
            conn.execute("SELECT 1 FROM sessions WHERE id = ?", (body.session_id,)).fetchone()
            is None
        ):
            raise fail(404, "session_not_found")
        sid = body.session_id
        ensure_groups(conn, sid, cfg.grouping)
        photo_ids = {d.photo_id for d in body.decisions}
        group_ids = {d.group_id for d in body.decisions if d.group_id is not None}
        owned = _owned_photos(conn, sid, photo_ids)
        if owned != photo_ids:
            raise fail(422, "photo_not_in_session")
        member = _memberships(conn, sid, group_ids)
        for d in body.decisions:
            if d.group_id is not None and (d.group_id, d.photo_id) not in member:
                raise fail(422, "group_not_in_session")
        groups = scene_picks(conn, sid, cfg, _list_groups(conn, sid))
        picks = {g["id"]: g["ai_pick"] or g["recommended_photo"] for g in groups}
        learn = _LearningContext(conn, sid, groups)
        conn.execute("BEGIN IMMEDIATE")
        try:
            # L'interruttore si legge DENTRO la transazione (S1 del controllo C3): «Turn off»
            # aggiorna `app.state.config` prima di cancellare lo storico, e la cancellazione
            # aspetta questa transazione. Quindi o si legge «spento» e non si registra nulla,
            # o la correzione salvata qui viene cancellata subito dopo.
            learn.enabled = request.app.state.config.learning.enabled
            for d in body.decisions:
                _apply(conn, sid, d, picks)
                learn.record(d)
            touch_session(conn, sid)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        return {"saved": len(body.decisions)}
    finally:
        conn.close()


class _LearningContext:
    """Dati per il registro delle correzioni (Fase 10, `learning.update_correction`).

    La proposta dell'AI di una foto è la scelta dell'AI della sua scena (`ai_pick`, solo con
    risultati AI: la proposta dell'analisi locale non conta); l'istantanea viene dal risultato
    AI corrente della foto (provider e modello dell'ultima valutazione della sessione).
    """

    def __init__(self, conn: sqlite3.Connection, session_id: int, groups):
        self.conn = conn
        self.session_id = session_id
        self.enabled = False  # impostato dentro la transazione (`put_decisions`)
        self.ai_pick_of: dict[int, int | None] = {}
        for g in groups:
            for pid in g["photo_ids"]:
                self.ai_pick_of[pid] = g.get("ai_pick")
        self.results = session_results(conn, session_id)
        row = conn.execute(
            "SELECT eval_provider, eval_model, eval_local FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        self.provider = row["eval_provider"] if row else ""
        self.model = row["eval_model"] if row else ""
        self.local = bool(row["eval_local"]) if row else False

    def record(self, d: DecisionItem) -> None:
        if d.choice == "clear":
            return  # la decisione è stata tolta: la correzione se ne va con lei (CASCADE)
        row = self.conn.execute(
            "SELECT id FROM decisions WHERE session_id = ? AND photo_id = ? AND source = 'user'",
            (self.session_id, d.photo_id),
        ).fetchone()
        if row is None:
            return
        update_correction(
            self.conn,
            row["id"],
            d.choice,
            d.photo_id,
            self.ai_pick_of.get(d.photo_id),
            self.results.get(d.photo_id),
            self.provider,
            self.model,
            self.enabled,
            local=self.local or self.provider == "ollama",
        )


def _owned_photos(conn: sqlite3.Connection, session_id: int, ids: set[int]) -> set[int]:
    found: set[int] = set()
    chunk = sorted(ids)
    for i in range(0, len(chunk), 500):
        part = chunk[i : i + 500]
        marks = ",".join("?" * len(part))
        found.update(
            r[0]
            for r in conn.execute(
                f"SELECT id FROM photos WHERE session_id = ? AND id IN ({marks})",
                (session_id, *part),
            )
        )
    return found


def _memberships(conn: sqlite3.Connection, session_id: int, group_ids: set[int]) -> set:
    """Coppie (gruppo, foto) dei gruppi indicati, solo se il gruppo è della sessione."""
    out: set = set()
    chunk = sorted(group_ids)
    for i in range(0, len(chunk), 500):
        part = chunk[i : i + 500]
        marks = ",".join("?" * len(part))
        out.update(
            (r[0], r[1])
            for r in conn.execute(
                "SELECT gp.group_id, gp.photo_id FROM group_photos gp "
                "JOIN groups g ON g.id = gp.group_id "
                f"WHERE g.session_id = ? AND gp.group_id IN ({marks})",
                (session_id, *part),
            )
        )
    return out


def _apply(conn: sqlite3.Connection, session_id: int, d: DecisionItem, picks: dict) -> None:
    if d.choice == "clear":
        conn.execute(
            "DELETE FROM decisions WHERE session_id = ? AND photo_id = ? AND source = 'user'",
            (session_id, d.photo_id),
        )
        return
    conn.execute(
        "INSERT INTO decisions (session_id, photo_id, group_id, choice, source) "
        "VALUES (?, ?, ?, ?, 'user') "
        "ON CONFLICT(session_id, photo_id, source) DO UPDATE SET "
        "choice = excluded.choice, group_id = excluded.group_id, created_at = datetime('now')",
        (session_id, d.photo_id, d.group_id, d.choice),
    )
    ai_photo = picks.get(d.group_id) if d.group_id is not None else None
    if (
        ai_photo is not None
    ):  # istantanea della scelta dell'AI (o dell'analisi): solo la prima volta
        conn.execute(
            "INSERT OR IGNORE INTO decisions (session_id, photo_id, group_id, choice, source) "
            "VALUES (?, ?, ?, 'keep', 'ai')",
            (session_id, ai_photo, d.group_id),
        )


@router.get("/api/sessions/{session_id}/decisions")
def get_decisions(session_id: RowId, request: Request) -> dict:
    conn = connect()
    try:
        if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
            raise fail(404, "session_not_found")
        state = review_state(conn, session_id, request.app.state.config)
    finally:
        conn.close()
    return {
        "user": [{"photo_id": pid, "choice": c} for pid, c in sorted(state["user"].items())],
        "kept": [k["photo_id"] for k in state["kept"]],
        "reviewed_groups": state["reviewed_groups"],
        "total_groups": len(state["groups"]),
    }
