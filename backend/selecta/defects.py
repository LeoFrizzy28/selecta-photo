"""Dalle metriche grezze ai difetti (badge): applica le soglie di `config.toml` alla lettura."""

from __future__ import annotations

import sqlite3
import threading

from .config import MetricsConfig
from .metrics import METRICS_VERSION, SIGNATURE_SIDE, exposure_shares, find_duplicates

# Nomi stabili usati dall'API e dall'interfaccia.
BLURRY, MOTION, CLIPPED, CRUSHED, DUPLICATE = "blurry", "motion", "clipped", "crushed", "duplicate"


def classify(row: sqlite3.Row, duplicate_group: int | None, cfg: MetricsConfig) -> list[dict]:
    """Elenco dei difetti di una foto: `{kind, value, threshold}` (valore e soglia per il tooltip).

    Una foto mossa è quasi sempre anche poco nitida: in quel caso si segnala solo il mosso
    (la causa più specifica), non anche «sfocata».
    """
    out: list[dict] = []
    ratio, agreement = row["motion_ratio"], row["motion_agreement"]
    moving = (
        ratio is not None
        and agreement is not None
        and ratio < cfg.motion_ratio_threshold
        and agreement >= cfg.motion_direction_agreement
    )
    sharp = row["sharpness"]
    if moving:
        out.append(
            {"kind": MOTION, "value": round(ratio, 3), "threshold": cfg.motion_ratio_threshold}
        )
    elif sharp is not None and sharp < cfg.blur_threshold:
        out.append({"kind": BLURRY, "value": round(sharp, 1), "threshold": cfg.blur_threshold})
    if row["histogram"] is not None:
        highlights, shadows = exposure_shares(
            row["histogram"], cfg.highlight_level, cfg.shadow_level
        )
        if highlights > cfg.clipped_fraction:
            out.append(
                {"kind": CLIPPED, "value": round(highlights, 3), "threshold": cfg.clipped_fraction}
            )
        if shadows > cfg.crushed_fraction:
            out.append(
                {"kind": CRUSHED, "value": round(shadows, 3), "threshold": cfg.crushed_fraction}
            )
    if duplicate_group is not None:
        out.append({"kind": DUPLICATE, "value": duplicate_group, "threshold": None})
    return out


# Cache dei gruppi di duplicati: {session_id: (impronta, gruppi)}. L'impronta comprende le
# metriche valide della sessione (quante e quali) e le soglie dei duplicati: se cambia una
# delle due il risultato si ricalcola. L'analisi la invalida anche esplicitamente.
_dup_cache: dict[int, tuple[tuple, dict[int, int]]] = {}
_dup_lock = threading.Lock()


def clear_duplicate_cache() -> None:
    with _dup_lock:
        _dup_cache.clear()


def invalidate_duplicates(session_id: int) -> None:
    with _dup_lock:
        _dup_cache.pop(session_id, None)


def duplicate_groups(
    conn: sqlite3.Connection, session_id: int, cfg: MetricsConfig
) -> dict[int, int]:
    """`{photo_id: gruppo}` per le foto della sessione che hanno un duplicato (in cache)."""
    count, total = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(m.photo_id), 0) FROM photo_metrics m "
        "JOIN photos p ON p.id = m.photo_id WHERE p.session_id = ? AND m.algo_version = ?",
        (session_id, METRICS_VERSION),
    ).fetchone()
    key = (count, total, cfg.duplicate_max_distance, cfg.duplicate_max_pixel_diff)
    with _dup_lock:
        hit = _dup_cache.get(session_id)
        if hit is not None and hit[0] == key:
            return dict(hit[1])
    rows = conn.execute(
        "SELECT m.photo_id, m.phash, m.signature FROM photo_metrics m "
        "JOIN photos p ON p.id = m.photo_id "
        "WHERE p.session_id = ? AND m.algo_version = ? "
        "AND m.phash IS NOT NULL AND m.signature IS NOT NULL ORDER BY m.photo_id",
        (session_id, METRICS_VERSION),
    ).fetchall()
    items = []
    for r in rows:
        try:
            value, sig = int(r["phash"], 16), bytes(r["signature"])
        except (ValueError, TypeError):  # riga con hash non valido: fuori dai duplicati
            continue
        if 0 <= value < 2**64 and len(sig) == SIGNATURE_SIDE**2:
            items.append((r["photo_id"], value, sig))
    groups = find_duplicates(items, cfg.duplicate_max_distance, cfg.duplicate_max_pixel_diff)
    with _dup_lock:
        _dup_cache[session_id] = (key, dict(groups))
    return groups
