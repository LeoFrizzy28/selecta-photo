"""Processo «server» finto per i test sul figlio dei RAW (Fase 11, correzioni del controllo C3).

Non è un file di test: lo avviano `test_fase11_correzioni.py` con `subprocess`, perché le prove
richiedono un padre da uccidere o una misura pulita della memoria del padre.

    python figlio_prove.py orfano <cartella>   # figlio bloccato: stampa il suo pid e aspetta
    python figlio_prove.py grande <cartella>   # figlio che manda 400 MB: esito e memoria (JSON)
    python figlio_prove.py guardia <cartella>  # Fase 12: figlio con il solo thread di guardia
    python figlio_prove.py job <cartella>      # Fase 12 (Windows): figlio nel Job Object

Fase 12: funziona anche su Windows e macOS (`resource` si importa solo dove serve).
"""

from __future__ import annotations

import json
import multiprocessing
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from raw_sintetici import jpeg_bytes, make_raw  # noqa: E402

from selecta import raw  # noqa: E402
from selecta.config import RawConfig  # noqa: E402


def orfano(tmp: Path) -> None:
    raw.RAW_MODULE = "finto_rawpy"
    p = make_raw(tmp / "bloccato.CR2", preview=jpeg_bytes(1200, 800), marker=b"HANG")
    cfg = RawConfig(timeout_seconds=600)
    threading.Thread(target=lambda: raw.extract_preview(p, cfg, 1024), daemon=True).start()
    for _ in range(400):
        w = raw._worker
        if w is not None and w.proc is not None and w.proc.pid:
            break
        time.sleep(0.05)
    time.sleep(1.5)  # il figlio è dentro imread (bloccato)
    print(raw._worker.proc.pid, flush=True)
    time.sleep(600)


def grande(tmp: Path) -> None:
    os.environ["MALEVOLO_MODE"] = "grande"
    os.environ["MALEVOLO_MB"] = "400"
    raw.RAW_MODULE = "malevolo_rawpy"
    p = make_raw(tmp / "a.CR2", preview=jpeg_bytes(1200, 800))
    import resource

    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    try:
        raw.extract_preview(p, RawConfig(max_preview_mb=64), 1024)
        code = "ok"
    except raw.RawError as exc:
        code = exc.code
    raw.shutdown_worker()
    after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(json.dumps({"code": code, "before_kb": before, "after_kb": after}), flush=True)


def _solo_guardia() -> None:
    """Figlio «spawn» con il solo thread di guardia (niente prctl né Job Object): resta fermo."""
    from selecta.raw_child import _watch_parent

    _watch_parent()
    time.sleep(600)


def guardia(_tmp: Path) -> None:
    proc = multiprocessing.get_context("spawn").Process(target=_solo_guardia, daemon=False)
    proc.start()
    time.sleep(1.0)  # il figlio ha avviato il thread di guardia
    print(proc.pid, flush=True)
    time.sleep(600)


def job(_tmp: Path) -> None:
    """Windows: un processo qualunque nel Job Object di `winjob` (senza thread di guardia)."""
    from selecta import winjob

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    handle = winjob.assign(child.pid, 256 * 1024 * 1024)
    print(child.pid, "assigned" if handle else "unassigned", flush=True)
    time.sleep(600)


if __name__ == "__main__":
    caso, cartella = sys.argv[1], Path(sys.argv[2])
    cartella.mkdir(parents=True, exist_ok=True)
    {"orfano": orfano, "grande": grande, "guardia": guardia, "job": job}[caso](cartella)
