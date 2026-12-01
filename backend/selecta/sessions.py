"""Endpoint delle sessioni: creazione (importazione cartella) e avanzamento."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi import Path as PathParam
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .config import data_dir
from .db import connect
from .defects import classify, duplicate_groups, invalidate_duplicates
from .evaluation import rigor_of, session_results
from .metrics import METRICS_VERSION
from .profiles import DEFAULT_ID, GENERIC_ID, PROFILE_ID, load_profiles, resolve_profile
from .raw import rawpy_available
from .security import require_same_origin

Strictness = Literal["lenient", "standard", "strict"]

MAX_ERRORS_LISTED = 200

# Id nel percorso: interi positivi entro il massimo di SQLite (64 bit con segno). Fuori
# dall'intervallo FastAPI risponde 422 (senza ripetere l'input) invece di un 500 per
# OverflowError del driver.
SQLITE_MAX_ID = 2**63 - 1
RowId = Annotated[int, PathParam(ge=1, le=SQLITE_MAX_ID)]

_SESSION_FIELDS = (
    "id, name, folder, genre, strictness, status, total, processed, skipped, "
    "analysis_status, analyzed, created_at"
)

# Tutti gli endpoint di questo router toccano il filesystem o il database dell'utente:
# richiedono la protezione CSRF.
router = APIRouter(prefix="/api/sessions", dependencies=[Depends(require_same_origin)])


class SessionCreate(BaseModel):
    name: str = Field(default="", max_length=120)
    folder: str = Field(max_length=4096)
    # Id di un profilo (Fase 9): solo il formato qui; deve poi essere tra i profili caricati.
    genre: str = Field(default=DEFAULT_ID, max_length=40, pattern=PROFILE_ID.pattern)
    strictness: Strictness = "standard"
    recursive: bool = True


def validate_folder(value: str) -> Path:
    """Cartella assoluta, esistente e leggibile; altrimenti 400 con messaggio generico."""
    bad = HTTPException(status_code=400, detail="Folder is not valid")
    if not value or "\x00" in value:
        raise bad
    try:
        value.encode("utf-8")  # niente surrogati isolati: SQLite non saprebbe salvarli
        path = Path(value)
        if not path.is_absolute():
            raise bad
        resolved = Path(os.path.realpath(path))
        if not resolved.is_dir() or not os.access(resolved, os.R_OK | os.X_OK):
            raise bad
        with os.scandir(resolved):  # verifica reale di lettura
            pass
    except HTTPException:
        raise
    except (OSError, ValueError):  # nome troppo lungo, permessi, byte non validi, ...
        raise bad from None
    return resolved


def with_profile(item: dict, profiles: dict | None = None) -> dict:
    """Aggiunge `profile` (id e nome) e `rigor` normalizzati: sessioni vecchie senza valori
    (genere vuoto, rigore 'normal') valgono profilo generico e rigore Standard."""
    p = resolve_profile(item.get("genre"), profiles)
    item["profile"] = {"id": p.id, "name": p.name}
    item["rigor"] = rigor_of(item.get("strictness"))
    return item


@router.post("", status_code=201)
def create_session(body: SessionCreate, request: Request) -> dict:
    # L'id arriva dalla richiesta ma si usa solo come chiave nell'elenco dei profili caricati
    # (nomi dei file trovati): mai per costruire un percorso.
    profiles = load_profiles()
    if body.genre == GENERIC_ID or body.genre not in profiles:
        raise HTTPException(status_code=422, detail={"error": "unknown_profile"})
    folder = validate_folder(body.folder)
    name = body.name.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise HTTPException(status_code=400, detail="Name is not valid")
    try:
        name.encode("utf-8")
    except UnicodeError:
        raise HTTPException(status_code=400, detail="Name is not valid") from None
    if not name:
        name = folder.name or str(folder)
    try:
        folder_text = str(folder)
        folder_text.encode("utf-8")
    except UnicodeError:
        raise HTTPException(status_code=400, detail="Folder is not valid") from None
    conn = connect()
    try:
        cur = conn.execute(
            "INSERT INTO sessions (name, folder, genre, strictness, status, recursive) "
            "VALUES (?, ?, ?, ?, 'processing', ?)",
            (name, folder_text, body.genre, body.strictness, int(body.recursive)),
        )
        conn.commit()
        session_id = cur.lastrowid
    finally:
        conn.close()
    request.app.state.jobs.submit(session_id)
    return with_profile(
        {
            "id": session_id,
            "name": name,
            "folder": folder_text,
            "genre": body.genre,
            "strictness": body.strictness,
            "recursive": body.recursive,
            "status": "processing",
        },
        profiles,
    )


@router.get("")
def list_sessions(request: Request) -> list[dict]:
    """Elenco delle sessioni; `selected` = foto tenute (stessa regola dell'esportazione)."""
    from .decisions import selected_count

    conn = connect()
    try:
        rows = conn.execute(f"SELECT {_SESSION_FIELDS} FROM sessions ORDER BY id DESC").fetchall()
        profiles = load_profiles()
        out = []
        for r in rows:
            item = with_profile(dict(r), profiles)
            item["selected"] = (
                selected_count(conn, r["id"], request.app.state.config)
                if r["status"] == "done"
                else 0
            )
            out.append(item)
    finally:
        conn.close()
    return out


@router.get("/{session_id}")
def get_session(session_id: RowId) -> dict:
    conn = connect()
    try:
        row = conn.execute(
            f"SELECT {_SESSION_FIELDS} FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return with_profile(dict(row))


def _busy(conn, request: Request, session_id: int, row) -> str | None:
    """Tipo di attività in corso per la sessione (None se è ferma)."""
    from .export import active_exports  # import locale: export importa da sessions

    if row["status"] in ("new", "processing"):
        return "import_running"
    if row["analysis_status"] in ("queued", "running"):
        return "analysis_running"
    if row["eval_status"] == "running" or request.app.state.eval_jobs.running_session() == (
        session_id
    ):
        return "evaluation_running"
    if session_id in active_exports():
        return "export_running"
    return None


def _inside_previews(rel: str) -> Path | None:
    """Anteprima in cache da cancellare, o None se il percorso non è sicuro.

    Deve stare dentro `<dati app>/cache/previews`, essere un file regolare e non un collegamento
    simbolico (un collegamento non si segue e non si tocca)."""
    base = (data_dir() / "cache" / "previews").resolve()
    candidate = data_dir() / rel
    try:
        if candidate.is_symlink() or not candidate.is_file():
            return None
        return candidate if candidate.resolve().is_relative_to(base) else None
    except (OSError, ValueError):
        return None


@router.delete("/{session_id}")
def delete_session(session_id: RowId, request: Request) -> dict:
    """Toglie la sessione dal programma: righe del database e anteprime in cache.

    Non tocca mai le foto originali, la cartella di esportazione (`scanner.EXPORT_DIR_NAME`) né
    quelle delle versioni di prova (`LEGACY_EXPORT_DIR_NAMES`): il codice non apre nemmeno la
    cartella dell'utente. Rifiuta (409) se per la sessione c'è un'attività in corso."""
    from .export import ExportError, session_reserved  # import locale: export importa sessions

    conn = connect()
    try:
        row = conn.execute(
            "SELECT status, analysis_status, eval_status FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail={"error": "session_not_found"})
        busy = _busy(conn, request, session_id, row)
        if busy:
            raise HTTPException(status_code=409, detail={"error": busy})
        previews = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT preview_path FROM photos "
                "WHERE session_id = ? AND preview_path IS NOT NULL",
                (session_id,),
            )
        ]
        # La sessione resta riservata fino al commit: un'esportazione che parte tra il controllo
        # e l'eliminazione riceve 409 invece di lavorare su una sessione che sparisce.
        try:
            with session_reserved(session_id):
                conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))  # a cascata
                conn.commit()
        except ExportError:
            raise HTTPException(status_code=409, detail={"error": "export_running"}) from None
        # Le anteprime sono condivise tra sessioni della stessa cartella: si tolgono solo
        # quelle che nessun'altra sessione usa più.
        orphans = []
        for rel in previews:
            used = conn.execute(
                "SELECT 1 FROM photos WHERE preview_path = ? LIMIT 1", (rel,)
            ).fetchone()
            if used is None:
                orphans.append(rel)
    finally:
        conn.close()
    invalidate_duplicates(session_id)
    removed = 0
    for rel in orphans:
        target = _inside_previews(rel)
        if target is None:
            continue
        try:
            target.unlink()
            removed += 1
        except OSError:
            pass
    return {"deleted": session_id, "previews_removed": removed}


@router.get("/{session_id}/photos")
def list_photos(session_id: RowId, request: Request) -> list[dict]:
    """Elenco compatto delle foto (senza percorsi dell'originale): la griglia carica le
    anteprime una per una da `/photos/{id}/preview`.

    Ogni foto ha `metrics` (valori grezzi, `null` se non ancora analizzata), `defects`
    (difetti oltre le soglie di `config.toml`, con valore e soglia per il tooltip) e `ai`
    (risultato della valutazione AI corrente, `null` se la foto non è stata valutata).
    """
    cfg = request.app.state.config.metrics
    conn = connect()
    try:
        if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="Session not found")
        rows = conn.execute(
            "SELECT p.id, p.path, p.taken_at, p.camera, p.lens, p.shutter, p.aperture, p.iso, "
            "p.kind, p.companion_path, p.meta_source, p.preview_source, "
            "m.photo_id AS analyzed, m.sharpness, m.exposure, m.motion_ratio, "
            "m.motion_agreement, m.histogram FROM photos p "
            "LEFT JOIN photo_metrics m ON m.photo_id = p.id AND m.algo_version = ? "
            "WHERE p.session_id = ? AND p.preview_path IS NOT NULL "
            "ORDER BY COALESCE(p.taken_at, ''), p.path",
            (METRICS_VERSION, session_id),
        ).fetchall()
        dups = duplicate_groups(conn, session_id, cfg)
        ai = session_results(conn, session_id)
    finally:
        conn.close()
    return [
        {
            "id": r["id"],
            "name": r["path"].replace("\\", "/").rsplit("/", 1)[-1],
            "taken_at": r["taken_at"],
            "camera": r["camera"],
            "lens": r["lens"],
            "shutter": r["shutter"],
            "aperture": r["aperture"],
            "iso": r["iso"],
            # Fase 11: «raw» con l'eventuale JPEG compagno (solo il nome, mai il percorso).
            "kind": r["kind"],
            "companion": (
                None
                if not r["companion_path"]
                else r["companion_path"].replace("\\", "/").rsplit("/", 1)[-1]
            ),
            "date_from_file": r["meta_source"] == "file_date",
            "preview_source": r["preview_source"],
            "metrics": (
                None
                if r["analyzed"] is None
                else {"sharpness": round(r["sharpness"], 1), "exposure": round(r["exposure"], 3)}
            ),
            "defects": [] if r["analyzed"] is None else classify(r, dups.get(r["id"]), cfg),
            # Valutazione AI corrente (Fase 7): punteggio, motivazione, difetti; null se assente.
            "ai": ai.get(r["id"]),
        }
        for r in rows
    ]


@router.post("/{session_id}/analyze", status_code=202)
def analyze(session_id: RowId, request: Request) -> dict:
    """Riprende l'analisi locale (solo le foto ancora senza metriche), ad esempio dopo un
    arresto del server. Non rifà le anteprime né tocca gli originali."""
    conn = connect()
    try:
        row = conn.execute(
            "SELECT status, analysis_status FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Session not found")
        if row["status"] != "done":
            raise HTTPException(status_code=409, detail="Import is not finished")
        if row["analysis_status"] in ("queued", "running"):
            return {"analysis_status": row["analysis_status"]}  # già in coda o in corso
        # «queued» finché il worker non lo prende: diventa «running» quando parte davvero.
        conn.execute("UPDATE sessions SET analysis_status = 'queued' WHERE id = ?", (session_id,))
        conn.commit()
    finally:
        conn.close()
    request.app.state.jobs.submit_analysis(session_id)
    return {"analysis_status": "queued"}


@router.get("/{session_id}/photos/{photo_id}/preview")
def photo_preview(session_id: RowId, photo_id: RowId) -> FileResponse:
    """Serve solo l'anteprima in cache, mai l'originale."""
    conn = connect()
    try:
        row = conn.execute(
            "SELECT preview_path FROM photos WHERE id = ? AND session_id = ?",
            (photo_id, session_id),
        ).fetchone()
    finally:
        conn.close()
    if row is None or not row["preview_path"]:
        raise HTTPException(status_code=404, detail="Preview not found")
    base = (data_dir() / "cache" / "previews").resolve()
    try:
        target = (data_dir() / row["preview_path"]).resolve()
        ok = target.is_file() and target.is_relative_to(base)
    except (OSError, ValueError):
        ok = False
    if not ok:
        raise HTTPException(status_code=404, detail="Preview not found")
    return FileResponse(
        target, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"}
    )


@router.get("/{session_id}/progress")
def progress(session_id: RowId) -> dict:
    conn = connect()
    try:
        row = conn.execute(
            "SELECT status, total, processed, skipped, analysis_status, analyzed "
            "FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Session not found")
        errors = conn.execute(
            "SELECT path, reason FROM import_errors WHERE session_id = ? AND kind = 'error' "
            "ORDER BY id LIMIT ?",
            (session_id, MAX_ERRORS_LISTED),
        ).fetchall()
        # Fase 11: avvisi che non tolgono foto (RAW con lo stesso nome di altri file).
        notices = conn.execute(
            "SELECT path, reason FROM import_errors WHERE session_id = ? AND kind = 'notice' "
            "ORDER BY id LIMIT ?",
            (session_id, MAX_ERRORS_LISTED),
        ).fetchall()
    finally:
        conn.close()
    return {
        "status": row["status"],
        "total": row["total"],
        "processed": row["processed"],
        "skipped": row["skipped"],
        "analysis": {
            "status": row["analysis_status"],
            "analyzed": row["analyzed"],
            "total": row["processed"],
        },
        "errors": [{"path": e["path"], "reason": e["reason"]} for e in errors],
        "notices": [{"path": e["path"], "reason": e["reason"]} for e in notices],
        # Fase 11: rawpy installato? Senza, i RAW risultano non supportati.
        "raw_supported": rawpy_available(),
    }
