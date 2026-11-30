"""Importazione in background: scansione, EXIF, anteprime in cache, popolamento di `photos`.

Fase 11: anche i RAW (anteprima letta in un processo figlio, vedi `raw.py`) e le coppie
RAW+JPEG (una sola foto, RAW principale e JPEG compagno).

Un solo job alla volta (coda con un worker): memoria e CPU restano prevedibili. Ogni foto è
elaborata e salvata una alla volta; un file corrotto viene saltato e segnalato senza
fermare gli altri. Gli originali sono solo letti.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from . import raw
from .config import RawConfig, data_dir
from .db import connect
from .imaging import (
    PhotoMeta,
    UnreadableImage,
    create_preview,
    preview_key,
    preview_relpath,
    read_meta_from_file,
)
from .scanner import ScanItem, pair_photos, scan_photos

log = logging.getLogger("selecta.importer")

# Avviso (non un errore): RAW con lo stesso nome di altri file nella stessa cartella, non unito.
NOTICE_UNPAIRED = "raw_not_paired"


def _safe_name(path: Path, root: Path) -> str:
    """Percorso relativo alla cartella scelta, sempre scrivibile come testo UTF-8."""
    try:
        rel = path.relative_to(root)
    except ValueError:
        rel = path
    return str(rel).encode("utf-8", "replace").decode("utf-8")


def run_import(
    session_id: int,
    thumb_size: int,
    stop: threading.Event | None = None,
    raw_cfg: RawConfig | None = None,
) -> None:
    """Esegue l'importazione della sessione. Non solleva eccezioni: lo stato resta nel DB."""
    conn = connect()
    try:
        _run(conn, session_id, thumb_size, stop or threading.Event(), raw_cfg or RawConfig())
    except Exception:  # errore imprevisto: la sessione risulta 'failed', il server resta su
        log.exception("Import of session %s failed", session_id)
        conn.rollback()
        conn.execute("UPDATE sessions SET status = 'failed' WHERE id = ?", (session_id,))
        conn.commit()
    finally:
        conn.close()
        raw.shutdown_worker()  # il processo figlio dei RAW non resta acceso tra un import e l'altro


def _cached_meta(conn, key: str) -> tuple[PhotoMeta, str, str] | None:
    """Metadati già letti per la stessa anteprima in cache (stessa chiave = stesso file)."""
    row = conn.execute(
        "SELECT taken_at, camera, lens, shutter, aperture, iso, meta_source, preview_source "
        "FROM photos WHERE file_hash = ? AND kind = 'raw' LIMIT 1",
        (key,),
    ).fetchone()
    if row is None:
        return None
    meta = PhotoMeta(
        row["taken_at"], row["camera"], row["lens"], row["shutter"], row["aperture"], row["iso"]
    )
    return meta, row["meta_source"], row["preview_source"]


def _jpeg_preview(base: Path, path: Path, thumb_size: int) -> tuple[str, str, PhotoMeta]:
    key = preview_key(path, thumb_size)
    rel = preview_relpath(key)
    dest = base / rel
    if dest.is_file() and dest.stat().st_size > 0:
        meta = read_meta_from_file(path)  # anteprima già in cache: non si rifà
    else:
        meta = create_preview(path, dest, thumb_size)
    return key, rel, meta


def _raw_preview(
    conn, base: Path, path: Path, thumb_size: int, cfg: RawConfig, root: Path
) -> tuple[str, str, PhotoMeta, str, str]:
    key = preview_key(path, thumb_size)
    rel = preview_relpath(key)
    dest = base / rel
    if dest.is_file() and dest.stat().st_size > 0:
        cached = _cached_meta(conn, key)
        if cached is not None:  # anteprima e metadati già pronti: il figlio non serve
            return key, rel, *cached
    meta, meta_source, preview_source = raw.create_raw_preview(path, dest, thumb_size, cfg, root)
    return key, rel, meta, meta_source, preview_source


def _process(
    conn, base: Path, item: ScanItem, thumb_size: int, cfg: RawConfig, root: Path
) -> tuple:
    """(chiave, anteprima, metadati, origine dei metadati, origine dell'anteprima).

    Coppia RAW+JPEG: anteprima e metadati dal JPEG compagno (immagine già sviluppata dalla
    fotocamera, EXIF completo, nessun processo figlio); se il JPEG non si legge, dal RAW.
    """
    if item.kind == "jpeg":
        key, rel, meta = _jpeg_preview(base, item.path, thumb_size)
        return key, rel, meta, "exif", "jpeg"
    if item.companion is not None:
        try:
            key, rel, meta = _jpeg_preview(base, item.companion, thumb_size)
            return key, rel, meta, "exif", "companion"
        except (UnreadableImage, OSError, UnicodeError):
            pass  # JPEG compagno illeggibile: si usa il RAW
    return _raw_preview(conn, base, item.path, thumb_size, cfg, root)


def _error_reason(exc: Exception) -> str:
    if isinstance(exc, raw.RawError):
        return exc.code
    return str(exc) if isinstance(exc, UnreadableImage) else "Cannot read file"


def _run(conn, session_id: int, thumb_size: int, stop: threading.Event, cfg: RawConfig) -> None:
    row = conn.execute(
        "SELECT folder, recursive FROM sessions WHERE id = ?", (session_id,)
    ).fetchone()
    if row is None:
        return
    root = Path(row["folder"])
    # Senza rawpy i RAW si elencano lo stesso (per segnalarli come non supportati), ma non si
    # accoppiano: il JPEG con lo stesso nome resta una foto normale, come prima della Fase 11.
    with_raw = raw.rawpy_available()
    paths = list(scan_photos(root, bool(row["recursive"])))  # solo i percorsi, non le immagini
    unsupported = [] if with_raw else [p for p in paths if raw.is_raw_name(p.name)]
    if unsupported:
        paths = [p for p in paths if not raw.is_raw_name(p.name)]
    items = pair_photos(paths)
    conn.execute(
        "UPDATE sessions SET status = 'processing', total = ?, processed = 0, skipped = ? "
        "WHERE id = ?",
        (len(items) + len(unsupported), len(unsupported), session_id),
    )
    conn.execute("DELETE FROM import_errors WHERE session_id = ?", (session_id,))
    for p in unsupported:
        conn.execute(
            "INSERT INTO import_errors (session_id, path, reason) VALUES (?,?,?)",
            (session_id, _safe_name(p, root), raw.RAW_UNSUPPORTED),
        )
    for item in items:
        if item.unpaired:
            conn.execute(
                "INSERT INTO import_errors (session_id, path, reason, kind) "
                "VALUES (?,?,?,'notice')",
                (session_id, _safe_name(item.path, root), NOTICE_UNPAIRED),
            )
    conn.commit()

    base = data_dir()
    processed, skipped = 0, len(unsupported)
    for item in items:
        if stop.is_set():
            conn.execute("UPDATE sessions SET status = 'interrupted' WHERE id = ?", (session_id,))
            conn.commit()
            return
        path = item.path
        try:
            key, rel, meta, meta_source, preview_source = _process(
                conn, base, item, thumb_size, cfg, root
            )
            companion = str(item.companion) if item.companion is not None else None
            if companion is not None:
                # Una ripresa dopo l'installazione di rawpy: il JPEG importato da solo in
                # precedenza ora è il compagno del RAW (una foto per coppia).
                conn.execute(
                    "DELETE FROM photos WHERE session_id = ? AND path = ?", (session_id, companion)
                )
            conn.execute(
                "INSERT INTO photos (session_id, path, file_hash, taken_at, camera, lens, "
                "shutter, aperture, iso, preview_path, kind, companion_path, meta_source, "
                "preview_source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(session_id, path) DO UPDATE SET file_hash=excluded.file_hash, "
                "taken_at=excluded.taken_at, camera=excluded.camera, lens=excluded.lens, "
                "shutter=excluded.shutter, aperture=excluded.aperture, iso=excluded.iso, "
                "preview_path=excluded.preview_path, kind=excluded.kind, "
                "companion_path=excluded.companion_path, meta_source=excluded.meta_source, "
                "preview_source=excluded.preview_source",
                (
                    session_id, str(path), key, meta.taken_at, meta.camera, meta.lens,
                    meta.shutter, meta.aperture, meta.iso, rel, item.kind, companion,
                    meta_source, preview_source,
                ),
            )  # fmt: skip
            processed += 1
        except (UnreadableImage, OSError, UnicodeError) as exc:
            if stop.is_set():  # arresto del server durante la lettura: la foto si rifà alla ripresa
                conn.execute(
                    "UPDATE sessions SET status = 'interrupted' WHERE id = ?", (session_id,)
                )
                conn.commit()
                return
            skipped += 1
            conn.execute(
                "INSERT INTO import_errors (session_id, path, reason) VALUES (?,?,?)",
                (session_id, _safe_name(path, root), _error_reason(exc)),
            )
        conn.execute(
            "UPDATE sessions SET processed = ?, skipped = ?, updated_at = datetime('now') "
            "WHERE id = ?",
            (processed, skipped, session_id),
        )
        conn.commit()
    conn.execute("UPDATE sessions SET status = 'done' WHERE id = ?", (session_id,))
    conn.commit()


def mark_interrupted() -> None:
    """All'avvio: le sessioni rimaste a metà non hanno più un job in esecuzione."""
    conn = connect()
    try:
        conn.execute(
            "UPDATE sessions SET status = 'interrupted' WHERE status IN ('new', 'processing')"
        )
        conn.execute(
            "UPDATE sessions SET analysis_status = 'interrupted' "
            "WHERE analysis_status IN ('queued', 'running') "
            "OR (analysis_status = 'pending' AND status = 'done')"
        )
        # Valutazione AI (Fase 7): i lotti già salvati restano, il resto si riprende a mano.
        conn.execute(
            "UPDATE sessions SET eval_status = 'interrupted' WHERE eval_status = 'running'"
        )
        conn.commit()
    finally:
        conn.close()
