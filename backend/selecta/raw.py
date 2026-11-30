"""File RAW (Fase 11): anteprime senza sviluppo a piena risoluzione, metadati, isolamento.

Regole (vedi `docs/raw.md`):
- i RAW si aprono solo in lettura e non vanno mai all'AI: all'AI va l'anteprima in cache
  (lato lungo `thumb_size`, circa 1024 px), come per i JPEG;
- anteprima: quella **incorporata** nel RAW (`rawpy.extract_thumb()`); se manca o ha il lato
  lungo sotto `[raw] min_preview_px`, ripiego con sviluppo a **metà risoluzione**
  (`half_size=True`), mai a piena risoluzione;
- il codice nativo (rawpy/LibRaw) gira solo in un processo figlio avviato con «spawn», un file
  alla volta, con un tempo massimo e limiti propri di memoria e CPU: se il figlio muore o si
  blocca si ferma, la foto risulta «preview unavailable» e il server continua. Il figlio isola
  da crash e blocchi ma **non è una sandbox** (stessi privilegi del server);
- dal figlio arrivano solo byte in un formato fisso (`raw_child.REPLY`), letti con un limite di
  dimensione: mai pickle (`Connection.recv`) sui dati del figlio;
- il RAW deve stare dentro la cartella della sessione (percorso risolto); il figlio lo apre una
  volta sola senza seguire collegamenti e passa a LibRaw lo stesso descrittore;
- `rawpy` è una dipendenza facoltativa (`pip install -e ".[raw]"`) e si importa solo nel
  figlio: senza, i RAW risultano «non supportati» e i JPEG funzionano come prima.

Nessun percorso nei log né negli errori: solo codici fissi (`RawError.code`).
"""

from __future__ import annotations

import importlib.util
import io
import json
import logging
import multiprocessing
import os
import stat
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PIL import Image

from . import winjob
from .config import RawConfig
from .imaging import JPEG_FORMATS, PhotoMeta, UnreadableImage, meta_from_exif, preview_from
from .raw_child import (
    KIND_BITMAP,
    KIND_DEVELOPED,
    KIND_JPEG,
    KIND_NONE,
    MAGIC,
    REPLY,
    STATUS_ERRORS,
    STATUS_OK,
)

log = logging.getLogger("selecta.raw")

# Estensioni RAW riconosciute (confronto senza distinzione tra maiuscole e minuscole).
RAW_EXTENSIONS = frozenset(
    {".cr2", ".cr3", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".raf", ".orf", ".rw2", ".pef", ".dng"}
)

# Modulo che il figlio importa per leggere i RAW. Solo i test lo cambiano (rawpy simulato).
RAW_MODULE = "rawpy"

# Codici d'errore salvati in `import_errors.reason`: l'interfaccia li traduce (texts.ts).
RAW_UNSUPPORTED = "raw_unsupported"  # rawpy non installato
RAW_PREVIEW_UNAVAILABLE = "raw_preview_unavailable"  # figlio morto, bloccato o senza anteprima
RAW_UNREADABLE = "raw_unreadable"  # LibRaw non riconosce il file (troncato, estensione falsa)
RAW_TOO_LARGE = "raw_too_large"  # oltre [raw] max_file_mb, max_preview_mb o max_child_mb
RAW_EMPTY = "raw_empty"  # file vuoto

# Margine oltre `max_preview_mb` per la risposta del figlio (intestazione e arrotondamenti).
REPLY_MARGIN = 4096

# Byte iniziali letti per i metadati dall'intestazione TIFF del RAW (ripiego, Python puro).
HEADER_BYTES = 4 * 1024 * 1024

_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)


class RawError(UnreadableImage):
    """Il RAW non ha prodotto un'anteprima. `code` è uno dei codici fissi qui sopra."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def is_raw_name(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in RAW_EXTENSIONS


def rawpy_available() -> bool:
    """rawpy (o il modulo dei test) è installato? Non lo importa: lo cerca soltanto."""
    try:
        return importlib.util.find_spec(RAW_MODULE) is not None
    except (ImportError, ValueError):
        return False


# ---------- processo figlio ----------

_protections_logged = False


def protection_summary(job_assigned: bool, platform: str = sys.platform) -> str:
    """Quali protezioni del figlio sono attive su questo sistema (detto onestamente nel log)."""
    if platform.startswith("linux"):
        return "dies with server: PR_SET_PDEATHSIG + guard thread; memory limit: RLIMIT_AS"
    if platform == "win32":
        if job_assigned:
            return "dies with server: Job Object + guard thread; memory limit: Job Object"
        return "dies with server: guard thread only; memory limit: NONE (Job Object unavailable)"
    if platform == "darwin":
        return (
            "dies with server: guard thread; memory limit: NONE (RLIMIT_AS not enforced on "
            "macOS, size estimate before developing only); CPU limit: RLIMIT_CPU"
        )
    return "dies with server: guard thread; memory limit: RLIMIT_AS if supported"


def _log_protections(job_assigned: bool) -> None:
    global _protections_logged
    if not _protections_logged:
        _protections_logged = True
        log.info("RAW reader started (%s)", protection_summary(job_assigned))


def _decode(op: str, buf: bytes) -> dict | None:
    """Risposta del figlio -> dizionario; None se malformata o di tipo inatteso."""
    if len(buf) < REPLY.size:
        return None
    magic, status, flip, kind, reserved, length = REPLY.unpack_from(buf)
    if magic != MAGIC or reserved != 0 or flip > 7 or length != len(buf) - REPLY.size:
        return None
    if status != STATUS_OK:
        code = STATUS_ERRORS.get(status)
        return {"error": code} if code is not None and kind == KIND_NONE and not length else None
    payload = buf[REPLY.size :]
    if op == "thumb":
        if kind == KIND_NONE and not length:
            return {"thumb": None, "flip": flip}
        if kind in (KIND_JPEG, KIND_BITMAP) and length:
            return {"thumb": payload, "flip": flip}
    elif op == "develop" and kind == KIND_DEVELOPED and length:
        return {"data": payload}
    return None


POLL_SLICE = 0.2  # secondi tra un controllo e l'altro mentre si aspetta il figlio


class _Worker:
    """Un processo figlio («spawn») che legge un RAW alla volta, con tempo massimo per file.

    Se il figlio muore (crash di LibRaw), non risponde in tempo o manda una risposta troppo
    grande o malformata, si termina e il prossimo file ne avvia uno nuovo. Un solo file alla
    volta (lock), anche con più thread.
    """

    def __init__(self, module: str, max_memory_bytes: int) -> None:
        self.module = module
        self.max_memory_bytes = max_memory_bytes
        self.proc = None
        self.conn = None
        self.job = None  # Windows: Job Object del figlio (winjob.py)

    def _start(self) -> None:
        from .raw_child import child_main  # il figlio importa solo questo modulo leggero

        ctx = multiprocessing.get_context("spawn")
        parent_conn, child_conn = ctx.Pipe(duplex=True)
        limits = {"parent_pid": os.getpid(), "max_memory_bytes": self.max_memory_bytes}
        proc = ctx.Process(
            target=child_main,
            args=(child_conn, self.module, limits),
            daemon=True,
            name="selecta-raw",
        )
        proc.start()
        child_conn.close()
        self.proc, self.conn = proc, parent_conn
        if sys.platform == "win32":
            # Prima della prima richiesta: il figlio importa rawpy solo dopo averla ricevuta.
            self.job = winjob.assign(proc.pid, self.max_memory_bytes)
        _log_protections(self.job is not None)

    def stop(self) -> None:
        conn, proc = self.conn, self.proc
        self.conn = self.proc = None
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass
        if proc is not None:
            proc.join(timeout=1)
            if proc.is_alive():
                proc.kill()
                proc.join(timeout=5)
            try:
                proc.close()
            except ValueError:
                pass
        job, self.job = self.job, None
        winjob.close(job)  # dopo il figlio: se fosse ancora vivo, il sistema lo termina

    def _kill(self) -> None:
        if self.proc is not None and self.proc.is_alive():
            self.proc.kill()
        self.stop()

    def call(self, request: dict, timeout: float, max_reply: int) -> dict:
        if self.proc is None or not self.proc.is_alive():
            self.stop()
            self._start()
        assert self.conn is not None
        try:
            self.conn.send_bytes(json.dumps(request).encode("utf-8"))
            # Il primo file paga anche l'avvio del figlio (import di Pillow e rawpy).
            # Attesa a intervalli brevi (Fase 12): l'arresto del server (Quit, chiusura
            # automatica) o la morte del figlio interrompono subito l'attesa, senza dipendere
            # dalla pipe. Su Windows la fine del figlio terminato da kill_worker non arrivava
            # come EOF e il job aspettava tutto `timeout_seconds` (test di fumo D).
            deadline = time.monotonic() + timeout
            while not self.conn.poll(min(POLL_SLICE, max(0.0, deadline - time.monotonic()))):
                if _closing.is_set() or self.proc is None or not self.proc.is_alive():
                    log.warning("RAW reader stopped while reading a file")
                    self._kill()
                    return {"error": "crashed"}
                if time.monotonic() >= deadline:
                    log.warning("RAW reader timed out: process stopped")
                    self._kill()
                    return {"error": "timeout"}
        except (EOFError, OSError, BrokenPipeError):
            log.warning("RAW reader stopped unexpectedly")
            self._kill()
            return {"error": "crashed"}
        try:
            # Oltre `max_reply` byte la connessione si chiude senza leggere il resto.
            buf = self.conn.recv_bytes(max_reply)
        except EOFError:
            log.warning("RAW reader stopped unexpectedly")
            self._kill()
            return {"error": "crashed"}
        except OSError:
            log.warning("RAW reader sent an invalid reply: process stopped")
            self._kill()
            return {"error": "bad_reply"}
        resp = _decode(request["op"], buf)
        if resp is None:
            log.warning("RAW reader sent an invalid reply: process stopped")
            self._kill()
            return {"error": "bad_reply"}
        return resp


_lock = threading.Lock()
_worker: _Worker | None = None
_closing = threading.Event()  # arresto del server in corso: nessun figlio nuovo


def _call(op: str, target: tuple, params: dict, cfg: RawConfig) -> dict:
    """Una richiesta al figlio. `target` = (cartella risolta, componenti, dispositivo, inode)."""
    global _worker
    root, rel, dev, ino = target
    request = {"op": op, "root": root, "rel": rel, "dev": dev, "ino": ino, "params": params}
    max_memory = cfg.max_child_mb * 1024 * 1024
    with _lock:
        if _closing.is_set():
            return {"error": "crashed"}
        wanted = (RAW_MODULE, max_memory)
        if _worker is None or (_worker.module, _worker.max_memory_bytes) != wanted:
            if _worker is not None:
                _worker.stop()
            _worker = _Worker(RAW_MODULE, max_memory)
        max_reply = params["max_preview_bytes"] + REPLY.size + REPLY_MARGIN
        return _worker.call(request, cfg.timeout_seconds, max_reply)


def shutdown_worker() -> None:
    """Ferma il processo figlio (fine dell'importazione, arresto del server, test)."""
    global _worker
    with _lock:
        if _worker is not None:
            _worker.stop()
            _worker = None
        _closing.clear()


def kill_worker() -> None:
    """Arresto del server: ferma subito il figlio, anche se è bloccato su un file.

    Non prende il lock (lo tiene il job che aspetta la risposta del figlio): termina il processo
    (terminate, poi kill), così il job riceve EOF e prosegue senza aspettare `timeout_seconds`.
    Fino a `shutdown_worker` non si avviano figli nuovi."""
    _closing.set()
    w = _worker
    proc = w.proc if w is not None else None
    if proc is None:
        return
    try:
        proc.terminate()
        fine = time.monotonic() + 1
        while proc.is_alive() and time.monotonic() < fine:
            time.sleep(0.02)
        if proc.is_alive():
            proc.kill()
    except (ValueError, OSError):  # processo già chiuso dal job nel frattempo
        pass


_ERRORS = {
    "timeout": RAW_PREVIEW_UNAVAILABLE,
    "crashed": RAW_PREVIEW_UNAVAILABLE,
    "bad_reply": RAW_PREVIEW_UNAVAILABLE,
    "module_missing": RAW_UNSUPPORTED,
    "too_large": RAW_TOO_LARGE,
    "empty": RAW_EMPTY,
    "not_a_file": RAW_UNREADABLE,
    "unreadable": RAW_UNREADABLE,
}


def _raise_for(resp: dict) -> None:
    code = resp.get("error")
    if code is not None:
        raise RawError(_ERRORS.get(code, RAW_UNREADABLE))


# ---------- anteprima ----------


@dataclass
class RawPreview:
    jpeg: bytes  # JPEG da ridurre a `thumb_size` (anteprima incorporata o sviluppo ridotto)
    flip: int  # orientamento del RAW (LibRaw `sizes.flip`)
    source: str  # "embedded" | "developed"


def _check_file(path: Path, cfg: RawConfig, root: Path | None) -> tuple:
    """Controlli prima di disturbare il figlio: file regolare, non vuoto, entro il limite e,
    con `root`, dentro la cartella della sessione (percorso risolto, come `export.check_source`).

    Restituisce ciò che serve al figlio per aprire proprio questo file: (cartella risolta da cui
    partire, componenti del percorso sotto di essa, dispositivo, inode).
    """
    try:
        st = os.lstat(path)
    except OSError:
        raise RawError(RAW_UNREADABLE) from None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise RawError(RAW_UNREADABLE)
    if st.st_size == 0:
        raise RawError(RAW_EMPTY)
    if st.st_size > cfg.max_file_mb * 1024 * 1024:
        raise RawError(RAW_TOO_LARGE)
    try:
        real = Path(os.path.realpath(path))
        base = Path(os.path.realpath(root)) if root is not None else real.parent
    except (OSError, ValueError):
        raise RawError(RAW_UNREADABLE) from None
    if real == base or not real.is_relative_to(base):
        raise RawError(RAW_UNREADABLE)  # fuori dalla cartella della sessione
    return os.fspath(base), list(real.relative_to(base).parts), st.st_dev, st.st_ino


def _long_side(data: bytes) -> int:
    """Lato lungo di un JPEG leggendo solo l'intestazione (niente decodifica)."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.format not in JPEG_FORMATS:
                return 0
            return max(img.size)
    except Exception:
        return 0


def extract_preview(
    path: Path, cfg: RawConfig, thumb_size: int, root: Path | None = None
) -> RawPreview:
    """JPEG da cui fare l'anteprima del RAW. Mai sviluppo a piena risoluzione.

    1. anteprima incorporata, se il lato lungo è almeno `min_preview_px`;
    2. altrimenti sviluppo a metà risoluzione (`half_size`) nel figlio, già ridotto.

    `root`: cartella della sessione (l'importazione la passa sempre); il RAW deve stare lì
    dentro. Senza (script, test) vale la cartella del file.
    """
    if not rawpy_available():
        raise RawError(RAW_UNSUPPORTED)
    target = _check_file(path, cfg, root)
    params = {
        "max_file_bytes": cfg.max_file_mb * 1024 * 1024,
        "max_preview_bytes": cfg.max_preview_mb * 1024 * 1024,
        "max_memory_bytes": cfg.max_child_mb * 1024 * 1024,
        "cpu_seconds": 2 * cfg.timeout_seconds,
        "thumb_size": thumb_size,
    }
    resp = _call("thumb", target, params, cfg)
    _raise_for(resp)
    flip = int(resp.get("flip") or 0)
    thumb = resp.get("thumb")
    if isinstance(thumb, bytes) and _long_side(thumb) >= cfg.min_preview_px:
        return RawPreview(thumb, flip, "embedded")
    resp = _call("develop", target, params, cfg)
    if resp.get("error") == "unreadable" and isinstance(thumb, bytes) and _long_side(thumb):
        # Lo sviluppo non riesce ma c'è un'anteprima piccola: meglio quella che niente.
        return RawPreview(thumb, flip, "embedded")
    _raise_for(resp)
    data = resp.get("data")
    if not isinstance(data, bytes) or not data:
        raise RawError(RAW_PREVIEW_UNAVAILABLE)
    return RawPreview(data, 0, "developed")  # postprocess applica già l'orientamento


# ---------- metadati ----------


def _read_header(path: Path) -> bytes:
    """Primi `HEADER_BYTES` del RAW, in sola lettura, senza seguire collegamenti né bloccarsi."""
    fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK | _O_BINARY)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return b""
        chunks, left = [], HEADER_BYTES
        while left > 0:
            block = os.read(fd, min(left, 1024 * 1024))
            if not block:
                break
            chunks.append(block)
            left -= len(block)
        return b"".join(chunks)
    finally:
        os.close(fd)


# Intestazioni TIFF «quasi standard» (Olympus ORF, Panasonic RW2): stessa struttura, altra firma.
_TIFF_MAGIC_FIX = {b"IIRO": b"II*\x00", b"IIRS": b"II*\x00", b"IIU\x00": b"II*\x00"}


def header_meta(path: Path) -> PhotoMeta | None:
    """Metadati dall'intestazione TIFF/EXIF del RAW (CR2, NEF, ARW, DNG, PEF, ORF, RW2...).

    Lettura limitata ai primi 4 MB e fatta con il parser TIFF di Pillow (Python puro, niente
    codice nativo). None se il formato non è basato su TIFF (CR3, RAF) o non si legge.
    """
    try:
        data = _read_header(path)
    except OSError:
        return None
    if len(data) < 8:
        return None
    data = _TIFF_MAGIC_FIX.get(data[:4], data[:4]) + data[4:]
    if data[:4] not in (b"II*\x00", b"MM\x00*"):
        return None
    try:
        exif = Image.Exif()
        exif.load(data)
        meta = meta_from_exif(exif)
    except Exception:
        return None
    return meta


# Date di scatto precedenti non sono plausibili per un RAW (prime reflex digitali: anni '90).
MIN_PLAUSIBLE_DATE = "1990-01-01"
_FIELDS = ("taken_at", "camera", "lens", "shutter", "aperture", "iso")


def _merge(into: PhotoMeta, other: PhotoMeta | None) -> None:
    if other is None:
        return
    for name in _FIELDS:
        if getattr(into, name) is None:
            setattr(into, name, getattr(other, name))


def _file_date(path: Path) -> str | None:
    try:
        return datetime.fromtimestamp(os.lstat(path).st_mtime).strftime("%Y-%m-%dT%H:%M:%S")
    except (OSError, ValueError, OverflowError):
        return None


def raw_meta(path: Path, embedded: PhotoMeta | None) -> tuple[PhotoMeta, str]:
    """Metadati del RAW e loro origine (per la data di scatto).

    Ordine: EXIF dell'anteprima incorporata (lo stesso codice dei JPEG; con LibRaw contiene
    marca, modello, data, ISO, tempo e diaframma ma non l'obiettivo) → intestazione TIFF del
    RAW (ripiego) → data di modifica del file (ripiego, segnalato come `file_date`).
    I campi mancanti si completano con le fonti successive.
    """
    meta = embedded or PhotoMeta()
    if meta.taken_at and meta.taken_at < MIN_PLAUSIBLE_DATE:
        # LibRaw scrive nell'EXIF dell'anteprima estratta la data 0 (1970) quando il RAW non
        # ne ha una: non è una data di scatto.
        meta.taken_at = None
    source = "exif" if meta.taken_at else ""
    if any(getattr(meta, f) is None for f in _FIELDS):
        header = header_meta(path)
        if header is not None and header.taken_at and header.taken_at < MIN_PLAUSIBLE_DATE:
            header.taken_at = None
        if not meta.taken_at and header is not None and header.taken_at:
            source = "raw_header"
        _merge(meta, header)
    if not meta.taken_at:
        meta.taken_at = _file_date(path)
        source = "file_date"
    return meta, source or "exif"


def create_raw_preview(
    path: Path, dest: Path, thumb_size: int, cfg: RawConfig, root: Path | None = None
) -> tuple[PhotoMeta, str, str]:
    """Anteprima del RAW in `dest` (stesso formato delle anteprime dei JPEG).

    `root`: cartella della sessione (vedi `extract_preview`).
    Restituisce (metadati, origine dei metadati, origine dell'anteprima).
    """
    started = time.monotonic()
    prev = extract_preview(path, cfg, thumb_size, root)
    try:
        embedded = preview_from(io.BytesIO(prev.jpeg), dest, thumb_size, prev.flip)
    except UnreadableImage:
        raise RawError(RAW_PREVIEW_UNAVAILABLE) from None
    if prev.source != "embedded":
        embedded = None  # lo sviluppo non ha EXIF
    meta, source = raw_meta(path, embedded)
    log.debug("RAW preview (%s) in %.2fs", prev.source, time.monotonic() - started)
    return meta, source, prev.source
