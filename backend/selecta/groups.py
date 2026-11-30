"""Raggruppamento per scene (Fase 5): gruppi automatici, unione e divisione manuali.

Il raggruppamento usa solo dati già presenti nel database: orario EXIF (`photos.taken_at`) e
metriche della Fase 4 (`photo_metrics`: hash percettivo, istogramma, nitidezza). Non rilegge
gli originali né le anteprime. Le foto si esaminano una alla volta in ordine di orario e si
confrontano con la precedente: memoria costante (si tiene solo l'ultima foto).

I gruppi stanno nelle tabelle `groups` e `group_photos`, che fanno anche da cache. Il risultato
si ricalcola quando cambiano i dati (foto o metriche) o le soglie di `[grouping]`: l'impronta
è in `sessions.groups_key`. Dopo una modifica manuale (`groups_manual = 1`) o se esistono
decisioni sui gruppi i gruppi non si ricalcolano più da soli: il lavoro dell'utente non si perde.
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from .config import GroupingConfig
from .metrics import METRICS_VERSION

# Da incrementare se cambia l'algoritmo: i gruppi automatici si ricalcolano.
GROUPING_VERSION = 1
HISTOGRAM_BYTES = 256 * 4
_CHUNK = 500  # lunghezza massima delle liste IN (...) nelle query

# Una sola scrittura sui gruppi alla volta (job in background e richieste API).
_lock = threading.RLock()


class GroupError(Exception):
    """Errore di richiesta sui gruppi: `status` è il codice HTTP, `message` è in inglese."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class Shot:
    """Dati minimi di una foto per il raggruppamento."""

    id: int
    taken: float | None  # secondi (da data EXIF); None = senza EXIF
    phash: int | None
    histogram: np.ndarray | None  # distribuzione normalizzata (somma 1)
    sharpness: float | None


def parse_taken(value: str | None) -> float | None:
    """`2024-05-01T10:20:30` -> secondi; qualunque valore non valido = senza EXIF."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _histogram(blob) -> np.ndarray | None:
    if blob is None or len(blob) != HISTOGRAM_BYTES:
        return None
    h = np.frombuffer(bytes(blob), dtype="<u4").astype(np.float64)
    total = h.sum()
    return h / total if total > 0 else None


def _phash(text) -> int | None:
    try:
        value = int(text, 16)
    except (ValueError, TypeError):
        return None
    return value if 0 <= value < 2**64 else None


def visually_similar(a: Shot, b: Shot, cfg: GroupingConfig) -> bool | None:
    """Aspetto simile (hash vicino **oppure** istogrammi simili); None = dato mancante."""
    known = False
    if a.phash is not None and b.phash is not None:
        known = True
        if (a.phash ^ b.phash).bit_count() <= cfg.phash_max_distance:
            return True
    if a.histogram is not None and b.histogram is not None:
        known = True
        if float(np.minimum(a.histogram, b.histogram).sum()) >= cfg.histogram_min_similarity:
            return True
    return False if known else None


def same_scene(prev: Shot, cur: Shot, cfg: GroupingConfig) -> bool:
    """Due scatti consecutivi (in ordine di orario) appartengono alla stessa scena?

    - Entrambi con orario: devono distare al massimo `time_gap_seconds`; se hanno dati visivi
      devono anche somigliarsi, altrimenti basta l'orario.
    - Almeno uno senza orario: decide solo l'aspetto (senza dati visivi restano separati).
    """
    similar = visually_similar(prev, cur, cfg)
    if prev.taken is not None and cur.taken is not None:
        if cur.taken - prev.taken > cfg.time_gap_seconds:
            return False
        return similar is not False
    return similar is True


def group_shots(shots: Iterable[Shot], cfg: GroupingConfig) -> Iterator[list[Shot]]:
    """Gruppi di scatti consecutivi; `shots` va fornito in ordine di orario (poi senza orario)."""
    current: list[Shot] = []
    for shot in shots:
        if current and not same_scene(current[-1], shot, cfg):
            yield current
            current = []
        current.append(shot)
    if current:
        yield current


def recommended(shots: Iterable[Shot]) -> int | None:
    """La più nitida; a parità (o senza metriche) la prima in ordine di orario."""
    best: Shot | None = None
    for s in shots:
        if best is None or (
            s.sharpness is not None and (best.sharpness is None or s.sharpness > best.sharpness)
        ):
            best = s
    return best.id if best else None


# ---------- lettura e scrittura nel database ----------

_ORDER = "(p.taken_at IS NULL), p.taken_at, p.path, p.id"


def _fingerprint(conn: sqlite3.Connection, session_id: int, cfg: GroupingConfig) -> str:
    """Impronta di dati e soglie: se cambia, i gruppi automatici sono da ricalcolare."""
    n, sum_ids, n_met, sum_met = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(p.id), 0), COUNT(m.photo_id), COALESCE(SUM(m.photo_id), 0) "
        "FROM photos p LEFT JOIN photo_metrics m ON m.photo_id = p.id AND m.algo_version = ? "
        "WHERE p.session_id = ? AND p.preview_path IS NOT NULL",
        (METRICS_VERSION, session_id),
    ).fetchone()
    text = (
        f"{GROUPING_VERSION}|{cfg.time_gap_seconds!r}|{cfg.phash_max_distance}|"
        f"{cfg.histogram_min_similarity!r}|{n}|{sum_ids}|{n_met}|{sum_met}"
    )
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def _stream_shots(conn: sqlite3.Connection, session_id: int) -> Iterator[Shot]:
    cur = conn.execute(
        "SELECT p.id, p.taken_at, m.phash, m.histogram, m.sharpness FROM photos p "
        "LEFT JOIN photo_metrics m ON m.photo_id = p.id AND m.algo_version = ? "
        f"WHERE p.session_id = ? AND p.preview_path IS NOT NULL ORDER BY {_ORDER}",
        (METRICS_VERSION, session_id),
    )
    for r in cur:
        yield Shot(
            r["id"],
            parse_taken(r["taken_at"]),
            _phash(r["phash"]),
            _histogram(r["histogram"]),
            r["sharpness"],
        )


def _is_locked(conn: sqlite3.Connection, session_id: int) -> bool:
    row = conn.execute("SELECT groups_manual FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if row is not None and row["groups_manual"]:
        return True
    return (
        conn.execute(
            "SELECT 1 FROM decisions WHERE session_id = ? LIMIT 1", (session_id,)
        ).fetchone()
        is not None
    )


def _rebuild(conn: sqlite3.Connection, session_id: int, cfg: GroupingConfig, key: str) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM groups WHERE session_id = ?", (session_id,))
        for members in group_shots(_stream_shots(conn, session_id), cfg):
            gid = conn.execute(
                "INSERT INTO groups (session_id, label, recommended_photo) VALUES (?, '', ?)",
                (session_id, recommended(members)),
            ).lastrowid
            conn.executemany(
                "INSERT INTO group_photos (group_id, photo_id) VALUES (?, ?)",
                [(gid, s.id) for s in members],
            )
        conn.execute("UPDATE sessions SET groups_key = ? WHERE id = ?", (key, session_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _adopt_orphans(conn: sqlite3.Connection, session_id: int) -> None:
    """Gruppi modificati a mano: toglie i gruppi vuoti e dà un gruppo alle foto arrivate dopo."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "DELETE FROM groups WHERE session_id = ? "
            "AND NOT EXISTS (SELECT 1 FROM group_photos gp WHERE gp.group_id = groups.id)",
            (session_id,),
        )
        orphans = conn.execute(
            "SELECT p.id FROM photos p WHERE p.session_id = ? AND p.preview_path IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM group_photos gp WHERE gp.photo_id = p.id) "
            f"ORDER BY {_ORDER}",
            (session_id,),
        ).fetchall()
        for r in orphans:
            gid = conn.execute(
                "INSERT INTO groups (session_id, label, recommended_photo) VALUES (?, '', ?)",
                (session_id, r["id"]),
            ).lastrowid
            conn.execute(
                "INSERT INTO group_photos (group_id, photo_id) VALUES (?, ?)", (gid, r["id"])
            )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def ensure_groups(conn: sqlite3.Connection, session_id: int, cfg: GroupingConfig) -> None:
    """Porta i gruppi della sessione allo stato attuale dei dati (ricalcolo solo se serve)."""
    with _lock:
        if _is_locked(conn, session_id):
            _adopt_orphans(conn, session_id)
            return
        key = _fingerprint(conn, session_id, cfg)
        stored = conn.execute(
            "SELECT groups_key FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if stored is not None and stored["groups_key"] == key:
            return  # nulla è cambiato (con zero foto i gruppi sono vuoti e la chiave è valida)
        _rebuild(conn, session_id, cfg, key)


def regroup_session(session_id: int, cfg: GroupingConfig) -> None:
    """Per i job in background: apre una connessione propria e allinea i gruppi."""
    from .db import connect

    conn = connect()
    try:
        if (
            conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone()
            is not None
        ):
            ensure_groups(conn, session_id, cfg)
    finally:
        conn.close()


def list_groups(conn: sqlite3.Connection, session_id: int) -> list[dict]:
    """Gruppi in ordine di orario: id, index, start, end, count, recommended_photo, photo_ids."""
    rows = conn.execute(
        "SELECT g.id AS gid, g.recommended_photo AS rec, p.id AS pid, p.taken_at AS taken "
        "FROM groups g JOIN group_photos gp ON gp.group_id = g.id "
        "JOIN photos p ON p.id = gp.photo_id "
        f"WHERE g.session_id = ? AND p.preview_path IS NOT NULL ORDER BY {_ORDER}",
        (session_id,),
    )
    by_id: dict[int, dict] = {}
    for r in rows:
        g = by_id.get(r["gid"])
        if g is None:
            g = by_id[r["gid"]] = {
                "id": r["gid"],
                "index": len(by_id) + 1,
                "start": None,
                "end": None,
                "count": 0,
                "recommended_photo": r["rec"],
                "photo_ids": [],
            }
        g["photo_ids"].append(r["pid"])
        g["count"] += 1
        if r["taken"]:
            g["start"] = g["start"] or r["taken"]
            g["end"] = r["taken"]
    return list(by_id.values())


# ---------- modifiche manuali ----------


def _recommend_in_db(conn: sqlite3.Connection, group_id: int) -> None:
    row = conn.execute(
        "SELECT p.id FROM group_photos gp JOIN photos p ON p.id = gp.photo_id "
        "LEFT JOIN photo_metrics m ON m.photo_id = p.id AND m.algo_version = ? "
        f"WHERE gp.group_id = ? ORDER BY (m.sharpness IS NULL), m.sharpness DESC, {_ORDER} LIMIT 1",
        (METRICS_VERSION, group_id),
    ).fetchone()
    conn.execute(
        "UPDATE groups SET recommended_photo = ? WHERE id = ?",
        (row["id"] if row else None, group_id),
    )


def _own_groups(conn: sqlite3.Connection, session_id: int, group_ids: list[int]) -> None:
    marks = ",".join("?" * len(group_ids))
    found = conn.execute(
        f"SELECT COUNT(*) FROM groups WHERE session_id = ? AND id IN ({marks})",
        (session_id, *group_ids),
    ).fetchone()[0]
    if found != len(group_ids):
        raise GroupError(404, "Group not found")


def merge_groups(
    conn: sqlite3.Connection, session_id: int, group_ids: list[int], cfg: GroupingConfig
) -> None:
    """Unisce due o più gruppi della sessione in quello con id più basso."""
    ids = sorted(set(group_ids))
    if len(ids) < 2:
        raise GroupError(400, "Choose at least two different groups to merge")
    with _lock:
        ensure_groups(conn, session_id, cfg)  # la modifica parte da gruppi aggiornati
        conn.execute("BEGIN IMMEDIATE")
        try:
            _own_groups(conn, session_id, ids)
            keep, others = ids[0], ids[1:]
            marks = ",".join("?" * len(others))
            conn.execute(
                f"UPDATE group_photos SET group_id = ? WHERE group_id IN ({marks})", (keep, *others)
            )
            conn.execute(
                f"UPDATE decisions SET group_id = ? WHERE group_id IN ({marks})", (keep, *others)
            )
            conn.execute(f"DELETE FROM groups WHERE id IN ({marks})", others)
            _recommend_in_db(conn, keep)
            conn.execute("UPDATE sessions SET groups_manual = 1 WHERE id = ?", (session_id,))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


def split_group(
    conn: sqlite3.Connection,
    session_id: int,
    group_id: int,
    photo_ids: list[int],
    cfg: GroupingConfig,
) -> None:
    """Sposta le foto indicate in un nuovo gruppo; devono essere del gruppo, non tutte."""
    chosen = sorted(set(photo_ids))
    if not chosen:
        raise GroupError(400, "Choose at least one photo to split off")
    with _lock:
        ensure_groups(conn, session_id, cfg)
        conn.execute("BEGIN IMMEDIATE")
        try:
            _own_groups(conn, session_id, [group_id])
            members = {
                r[0]
                for r in conn.execute(
                    "SELECT photo_id FROM group_photos WHERE group_id = ?", (group_id,)
                )
            }
            if not set(chosen) <= members:
                raise GroupError(400, "Some photos are not in this group")
            if len(chosen) >= len(members):
                raise GroupError(400, "A group cannot be split into an empty group")
            new_id = conn.execute(
                "INSERT INTO groups (session_id, label) VALUES (?, '')", (session_id,)
            ).lastrowid
            for i in range(0, len(chosen), _CHUNK):
                part = chosen[i : i + _CHUNK]
                conn.execute(
                    f"UPDATE group_photos SET group_id = ? WHERE group_id = ? "
                    f"AND photo_id IN ({','.join('?' * len(part))})",
                    (new_id, group_id, *part),
                )
            _recommend_in_db(conn, group_id)
            _recommend_in_db(conn, new_id)
            conn.execute("UPDATE sessions SET groups_manual = 1 WHERE id = ?", (session_id,))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
