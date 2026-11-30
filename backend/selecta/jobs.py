"""Coda dei job in background: un solo worker, così le sessioni si elaborano una alla volta.

Ogni job importa la cartella (Fase 2) e, se l'importazione è andata a buon fine, passa subito
all'analisi locale (Fase 4) e poi al raggruppamento per scene (Fase 5), nello stesso worker.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from . import raw
from .analysis import run_analysis
from .config import GroupingConfig, MetricsConfig, RawConfig
from .db import connect
from .groups import regroup_session
from .importer import run_import

log = logging.getLogger("selecta.jobs")


def _import_status(session_id: int) -> str | None:
    conn = connect()
    try:
        row = conn.execute("SELECT status FROM sessions WHERE id = ?", (session_id,)).fetchone()
    finally:
        conn.close()
    return row["status"] if row else None


class ImportJobs:
    def __init__(
        self,
        thumb_size: int,
        metrics: MetricsConfig | None = None,
        grouping: GroupingConfig | None = None,
        raw_cfg: RawConfig | None = None,
    ) -> None:
        self._thumb_size = thumb_size
        self._metrics = metrics or MetricsConfig()
        self._grouping = grouping or GroupingConfig()
        self._raw = raw_cfg or RawConfig()
        self._stop = threading.Event()
        # Fase 12: job in coda o in corso (la chiusura automatica aspetta che finiscano).
        self._pending = 0
        self._pending_lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="selecta-import")

    def _import_then_analyze(self, session_id: int) -> None:
        run_import(session_id, self._thumb_size, self._stop, self._raw)
        if _import_status(session_id) == "done":
            self._analyze_then_group(session_id)

    def _analyze_then_group(self, session_id: int) -> None:
        run_analysis(session_id, self._metrics, self._stop)
        if self._stop.is_set():
            return
        try:  # i gruppi si preparano subito; un errore qui non ferma il worker
            regroup_session(session_id, self._grouping)
        except Exception:
            log.exception("Grouping of session %s failed", session_id)

    def _counted(self, fn, session_id: int) -> None:
        try:
            fn(session_id)
        finally:
            with self._pending_lock:
                self._pending -= 1

    def _submit(self, fn, session_id: int) -> None:
        with self._pending_lock:
            self._pending += 1
        try:
            self._pool.submit(self._counted, fn, session_id)
        except BaseException:
            with self._pending_lock:
                self._pending -= 1
            raise

    def busy(self) -> bool:
        """Un'importazione o un'analisi è in coda o in corso?"""
        with self._pending_lock:
            return self._pending > 0

    def submit(self, session_id: int) -> None:
        self._submit(self._import_then_analyze, session_id)

    def submit_analysis(self, session_id: int) -> None:
        """Riprende l'analisi di una sessione già importata (solo le foto senza metriche)."""
        self._submit(self._analyze_then_group, session_id)

    def stop(self) -> None:
        """Primo passo dell'arresto (anche dal pulsante Quit): ferma il job e il figlio dei RAW."""
        self._stop.set()  # il job in corso si ferma alla prossima foto
        # Prima di aspettare il job: se il figlio dei RAW è bloccato su un file, il job
        # aspetterebbe fino a `[raw] timeout_seconds` (C3 Fase 11, O2).
        raw.kill_worker()

    def shutdown(self) -> None:
        self.stop()
        self._pool.shutdown(wait=True, cancel_futures=True)
        raw.shutdown_worker()
