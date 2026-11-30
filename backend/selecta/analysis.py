"""Analisi locale in background: calcola le metriche sulle anteprime e le salva in `photo_metrics`.

Legge solo le anteprime in cache (mai gli originali, mai la rete). Una foto alla volta, memoria
costante; un'anteprima illeggibile viene saltata senza fermare le altre.
"""

from __future__ import annotations

import logging
import threading

from .config import MetricsConfig, data_dir
from .db import connect
from .defects import invalidate_duplicates
from .metrics import METRICS_VERSION, UnreadablePreview, compute, load_gray

log = logging.getLogger("selecta.analysis")


def run_analysis(session_id: int, cfg: MetricsConfig, stop: threading.Event | None = None) -> None:
    """Analizza le foto della sessione che non hanno ancora metriche. Non solleva eccezioni."""
    conn = connect()
    try:
        _run(conn, session_id, cfg, stop or threading.Event())
    except Exception:  # errore imprevisto: lo stato resta nel DB, il server resta su
        log.exception("Analysis of session %s failed", session_id)
        conn.rollback()
        conn.execute("UPDATE sessions SET analysis_status = 'failed' WHERE id = ?", (session_id,))
        conn.commit()
    finally:
        conn.close()


def _run(conn, session_id: int, cfg: MetricsConfig, stop: threading.Event) -> None:
    if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
        return
    todo = conn.execute(
        "SELECT p.id, p.preview_path FROM photos p "
        "LEFT JOIN photo_metrics m ON m.photo_id = p.id "
        "WHERE p.session_id = ? AND p.preview_path IS NOT NULL AND m.photo_id IS NULL "
        "ORDER BY p.id",
        (session_id,),
    ).fetchall()
    done_before = conn.execute(
        "SELECT COUNT(*) FROM photo_metrics m JOIN photos p ON p.id = m.photo_id "
        "WHERE p.session_id = ?",
        (session_id,),
    ).fetchone()[0]
    conn.execute(
        "UPDATE sessions SET analysis_status = 'running', analyzed = ? WHERE id = ?",
        (done_before, session_id),
    )
    conn.commit()

    base = data_dir()
    analyzed = done_before
    for row in todo:
        if stop.is_set():
            conn.execute(
                "UPDATE sessions SET analysis_status = 'interrupted' WHERE id = ?", (session_id,)
            )
            conn.commit()
            return
        try:
            gray = load_gray(base / row["preview_path"], cfg.analysis_size)
            m = compute(gray, cfg)
        except UnreadablePreview:
            m = None
        if m is not None:
            conn.execute(
                "INSERT OR REPLACE INTO photo_metrics (photo_id, sharpness, exposure, phash, "
                "motion_ratio, motion_agreement, histogram, signature, algo_version) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    row["id"], m.sharpness, m.mean_luma, f"{m.phash:016x}", m.motion_ratio,
                    m.motion_agreement, m.histogram, m.signature, METRICS_VERSION,
                ),
            )  # fmt: skip
            analyzed += 1
        conn.execute("UPDATE sessions SET analyzed = ? WHERE id = ?", (analyzed, session_id))
        conn.commit()
        invalidate_duplicates(session_id)
    conn.execute(
        "UPDATE sessions SET analysis_status = 'done', updated_at = datetime('now') WHERE id = ?",
        (session_id,),
    )
    conn.commit()
