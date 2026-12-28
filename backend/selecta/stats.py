"""Statistiche della sessione (Fase 8): `GET /api/sessions/{id}/stats`, che è anche il report JSON.

Tutti i valori vengono dai dati della sessione: foto importate, foto tenute (le stesse
dell'esportazione, vedi `decisions.review_state`), motivi di scarto, richieste AI registrate
nella tabella `ai_requests` (spesa e token) e tempo. Il report non contiene mai la chiave né
percorsi: della cartella c'è solo il nome.

Motivi di scarto: ogni foto scartata ha UN motivo, in quest'ordine di priorità, così i
conteggi sommano al totale degli scarti:
`user` (scartata a mano), `blur` (sfocata o mossa), `clipped` (bruciata), `duplicate`
(duplicato), `ai` (non scelta dall'AI o dall'analisi locale nel suo gruppo).
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request

from . import __version__
from .db import connect
from .decisions import fail, review_state
from .defects import BLURRY, CLIPPED, DUPLICATE, MOTION, classify, duplicate_groups
from .evaluation import session_profile_and_rigor
from .metrics import METRICS_VERSION
from .security import require_same_origin
from .sessions import RowId

REASONS = ("user", "blur", "clipped", "duplicate", "ai")

router = APIRouter(prefix="/api/sessions", dependencies=[Depends(require_same_origin)])


def _parse(value: str | None) -> datetime | None:
    try:
        return datetime.strptime(value or "", "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    except ValueError:
        return None


def _discard_reason(kinds: set[str], user_choice: str | None) -> str:
    if user_choice == "reject":
        return "user"
    if kinds & {BLURRY, MOTION}:
        return "blur"
    if CLIPPED in kinds:
        return "clipped"
    if DUPLICATE in kinds:
        return "duplicate"
    return "ai"


def build_stats(conn, session_id: int, cfg) -> dict | None:
    s = conn.execute(
        "SELECT folder, genre, strictness, created_at, updated_at, eval_provider, eval_model, "
        "eval_local FROM sessions WHERE id = ?",
        (session_id,),
    ).fetchone()
    if s is None:
        return None
    state = review_state(conn, session_id, cfg)
    profile, rigor = session_profile_and_rigor(conn, session_id)
    kept = {k["photo_id"] for k in state["kept"]}
    rows = conn.execute(
        "SELECT p.id, m.sharpness, m.exposure, m.motion_ratio, m.motion_agreement, m.histogram "
        "FROM photos p LEFT JOIN photo_metrics m "
        "ON m.photo_id = p.id AND m.algo_version = ? "
        "WHERE p.session_id = ? AND p.preview_path IS NOT NULL",
        (METRICS_VERSION, session_id),
    ).fetchall()
    dups = duplicate_groups(conn, session_id, cfg.metrics)
    reasons = dict.fromkeys(REASONS, 0)
    for r in rows:
        if r["id"] in kept:
            continue
        kinds = (
            {d["kind"] for d in classify(r, dups.get(r["id"]), cfg.metrics)}
            if (r["sharpness"] is not None)
            else set()
        )
        reasons[_discard_reason(kinds, state["user"].get(r["id"]))] += 1
    total = len(rows)
    selected = len([r for r in rows if r["id"] in kept])
    req = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(tokens_in), 0) AS tin, COALESCE(SUM(tokens_out), 0) "
        "AS tout, COALESCE(SUM(cost), 0) AS cost, MAX(created_at) AS last, "
        "SUM(CASE WHEN local = 1 OR provider = 'ollama' THEN 1 ELSE 0 END) AS local "
        "FROM ai_requests WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    ai_done = conn.execute(
        "SELECT COUNT(DISTINCT a.photo_id) FROM ai_results a JOIN photos p ON p.id = a.photo_id "
        "WHERE p.session_id = ? AND a.status = 'ok'",
        (session_id,),
    ).fetchone()[0]
    last_decision = conn.execute(
        "SELECT MAX(created_at) FROM decisions WHERE session_id = ?", (session_id,)
    ).fetchone()[0]
    start = _parse(s["created_at"])
    # Ultima attività: importazione, analisi, valutazione (aggiornano `updated_at`), richieste AI,
    # correzioni ed esportazioni.
    marks = (s["updated_at"], req["last"], last_decision)
    end = max((t for t in map(_parse, marks) if t), default=start)
    elapsed = max(0, round((end - start).total_seconds())) if start and end else 0
    return {
        "version": __version__,
        "session_id": session_id,
        "folder_name": os.path.basename(s["folder"].replace("\\", "/").rstrip("/")),
        "genre": s["genre"],
        "strictness": s["strictness"],
        # Fase 9: profilo e rigore normalizzati (sessioni vecchie: generico e Standard). Solo
        # l'id del profilo: il nome (es. «Aviation / Spotting») lo mostra l'interfaccia da
        # GET /api/profiles, così il report resta senza barre come un percorso.
        "profile": profile.id,
        "rigor": rigor,
        "total": total,
        "selected": selected,
        "discarded": total - selected,
        "discard_reasons": reasons,
        "reviewed_groups": state["reviewed_groups"],
        "total_groups": len(state["groups"]),
        "elapsed_seconds": elapsed,
        "ai": {
            "evaluated": ai_done,
            "provider": s["eval_provider"] or None,
            "model": s["eval_model"] or None,
            "requests": req["n"],
            "tokens_in": req["tin"],
            "tokens_out": req["tout"],
            "cost": round(req["cost"], 6),
            # Senza richieste (tutto dalla cache) vale il provider della sessione.
            "local": (req["local"] == req["n"])
            if req["n"]
            else s["eval_provider"] == "ollama"
            or (s["eval_provider"] == "custom" and bool(s["eval_local"])),
        },
    }


@router.get("/{session_id}/stats")
def stats(session_id: RowId, request: Request) -> dict:
    conn = connect()
    try:
        out = build_stats(conn, session_id, request.app.state.config)
    finally:
        conn.close()
    if out is None:
        raise fail(404, "session_not_found")
    return out
