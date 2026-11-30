"""Processo figlio che legge i RAW con codice nativo (rawpy/LibRaw), un file alla volta.

Gira in un processo separato avviato con «spawn» (vedi `raw.py`): se LibRaw va in crash o si
blocca su un file anomalo, muore solo il figlio e il server continua. Il figlio **isola da crash
e blocchi ma non è una sandbox**: ha gli stessi privilegi (utente, file leggibili) del server.

Questo modulo importa la libreria standard e Pillow. Con «spawn» il figlio importa il pacchetto
`selecta` e questo modulo; se il processo principale è uno script (test, `scripts/`) il figlio
reimporta anche quello, con i moduli che lo script carica. `rawpy` (o il modulo indicato dal
padre, nei test un rawpy simulato) si importa solo qui dentro, mai nel processo del server.

All'avvio (`child_main`), prima di importare rawpy:
- stdout e stderr vanno su `os.devnull` a livello di descrittore: LibRaw scrive da sé messaggi
  con il percorso del file (`<percorso>: Unexpected end of file`), che non devono finire nei log;
- Linux: `prctl(PR_SET_PDEATHSIG, SIGKILL)`, così il figlio muore con il server anche se questo
  viene ucciso; poi si controlla che il padre sia ancora quello atteso (corsa tra avvio e prctl).
  Nota: il segnale arriva quando termina il *thread* del padre che ha avviato il figlio (nel
  server: un thread del pool dei job, che resta vivo; l'importazione ferma comunque il figlio).
  Windows: il padre mette il figlio in un **Job Object** con «kill on job close» (`raw.py`): il
  sistema lo termina quando il server muore, anche se ucciso;
- tutti i sistemi (Fase 12): un thread di guardia aspetta la fine del padre sul suo «sentinel»
  di multiprocessing (POSIX: la pipe del padre che si chiude; Windows: l'handle del processo
  padre) ed esce con `os._exit`. È l'unico meccanismo su macOS. Limite: se il codice nativo di
  LibRaw tiene il GIL senza rilasciarlo, il thread aspetta la fine di quella chiamata; un figlio
  che intanto consuma CPU si ferma per `RLIMIT_CPU`;
- POSIX: `RLIMIT_AS` (memoria, `[raw] max_child_mb`), `RLIMIT_CORE` a 0 e, per ogni richiesta,
  `RLIMIT_CPU` = tempo CPU già usato + 2 × `timeout_seconds`: un limite di tempo che non dipende
  dal padre. Dove un limite non è supportato si prosegue senza: su macOS `RLIMIT_AS` non è
  applicato dal sistema (resta la stima della memoria prima dello sviluppo); su Windows la
  memoria la limita il Job Object (`ProcessMemoryLimit`), non c'è limite di CPU (resta il tempo
  massimo del padre).

Protocollo (`Connection.send_bytes` / `recv_bytes`, mai pickle sui dati del figlio):
- richiesta: JSON `{"op", "root", "rel", "dev", "ino", "params"}`;
- risposta: intestazione `REPLY` (firma, esito, orientamento, tipo, riservato, lunghezza)
  seguita da `lunghezza` byte grezzi (il JPEG). Il padre la legge con un limite di dimensione.
Le risposte non contengono mai percorsi né messaggi delle eccezioni: solo codici fissi.

- `thumb`: anteprima incorporata (tipo `KIND_JPEG`, o `KIND_BITMAP` già convertita in JPEG;
  `KIND_NONE` senza byte se manca o è troppo grande);
- `develop`: ripiego. Sviluppo a **metà risoluzione** (`half_size=True`, mai a piena
  risoluzione), ridotto a `thumb_size` e codificato in JPEG (tipo `KIND_DEVELOPED`).

Apertura del file (nessuna corsa tra controllo e apertura): il figlio apre il RAW **una volta
sola** partendo dalla cartella della sessione, componente per componente con `dir_fd` e
`O_NOFOLLOW` (nessun collegamento seguito, neanche nelle cartelle intermedie), controlla con
`fstat` che sia lo stesso file regolare visto dal padre (dispositivo e inode) e passa a LibRaw
**quel descrittore**: `/proc/self/fd/N` su Linux, `/dev/fd/N` su macOS. Su Windows (niente
`dir_fd`) il file resta aperto durante la lettura: senza `FILE_SHARE_DELETE` non si può
rinominare né sostituire. `rawpy.imread` con un oggetto file non si usa: leggerebbe l'intero RAW
in memoria.
"""

from __future__ import annotations

import errno
import importlib
import io
import json
import os
import signal
import stat
import struct
import sys

from PIL import Image

_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_USE_DIR_FD = _O_NOFOLLOW != 0 and _O_DIRECTORY != 0 and os.open in os.supports_dir_fd

# ---------- protocollo (condiviso con raw.py) ----------

MAGIC = b"SRW1"
# firma, esito, orientamento (LibRaw flip, 0-7), tipo, riservato, lunghezza dei byte che seguono
REPLY = struct.Struct("!4sBBBBI")
MAX_REQUEST_BYTES = 64 * 1024

STATUS_OK = 0
# esito -> codice d'errore (tradotto in `RawError.code` da raw.py)
STATUS_ERRORS = {
    1: "unreadable",
    2: "too_large",
    3: "not_a_file",
    4: "empty",
    5: "module_missing",
}
_STATUS_OF = {code: n for n, code in STATUS_ERRORS.items()}

KIND_NONE, KIND_JPEG, KIND_BITMAP, KIND_DEVELOPED = 0, 1, 2, 3

# Errori di LibRaw (rawpy) che vogliono dire «memoria insufficiente» o «immagine troppo grande».
_MEMORY_ERRORS = frozenset(
    {"LibRawUnsufficientMemoryError", "LibRawTooBigError", "LibRawMemPoolOverflowError"}
)

_PR_SET_PDEATHSIG = 1  # linux/prctl.h


def encode_reply(status: int, flip: int = 0, kind: int = KIND_NONE, payload: bytes = b"") -> bytes:
    return REPLY.pack(MAGIC, status, flip if 0 <= flip <= 7 else 0, kind, 0, len(payload)) + payload


class _Refused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# ---------- avvio: log, padre, limiti ----------


def _silence_std_streams() -> None:
    """stdout e stderr del figlio (anche quelli scritti da LibRaw in C) vanno su devnull."""
    try:
        null = os.open(os.devnull, os.O_WRONLY)
    except OSError:
        return
    try:
        for fd in (1, 2):
            try:
                os.dup2(null, fd)
            except OSError:
                pass
    finally:
        if null > 2:
            os.close(null)
    # Anche gli oggetti Python (print, traceback, avvisi di Pillow) puntano a devnull, pure se
    # i descrittori 1 e 2 non c'erano. Il canale con il padre è una Pipe a parte, mai 1 o 2.
    try:
        sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    except OSError:
        pass


def _die_with_parent(parent_pid: int | None) -> None:
    """Linux: il figlio riceve SIGKILL quando il padre muore. Poi controlla che il padre ci sia
    ancora: se è morto tra l'avvio e il prctl il segnale non arriverebbe più.

    macOS e Windows: non c'è PDEATHSIG (Windows: Job Object in `raw.py`; tutti: `_watch_parent`)."""
    if sys.platform.startswith("linux"):
        try:
            import ctypes

            libc = ctypes.CDLL(None, use_errno=True)
            libc.prctl(_PR_SET_PDEATHSIG, int(signal.SIGKILL), 0, 0, 0)
        except Exception:  # libc diversa o prctl non disponibile: resta il limite di CPU
            pass
    if parent_pid and hasattr(os, "getppid") and os.getppid() != parent_pid:
        os._exit(0)


def _watch_parent() -> None:
    """Thread di guardia: il figlio esce quando il padre termina (tutti i sistemi).

    Usa il «sentinel» del padre che multiprocessing passa al figlio con «spawn»: diventa pronto
    quando il padre muore (POSIX: fine della pipe; Windows: handle del processo). Su POSIX, se
    il sentinel manca, controlla `getppid` ogni mezzo secondo (il figlio orfano cambia padre).
    """
    import multiprocessing
    import threading
    import time
    from multiprocessing.connection import wait

    parent = multiprocessing.parent_process()
    sentinel = getattr(parent, "sentinel", None) if parent is not None else None
    ppid = os.getppid() if hasattr(os, "getppid") else None

    def guard() -> None:
        if sentinel is not None:
            try:
                wait([sentinel])
            except (OSError, ValueError):
                pass
            else:
                os._exit(0)
        if ppid is None or sys.platform == "win32":
            return  # Windows senza sentinel: resta il Job Object
        while os.getppid() == ppid:
            time.sleep(0.5)
        os._exit(0)

    threading.Thread(target=guard, name="selecta-raw-guard", daemon=True).start()


def _set_limit(name: str, value: int) -> None:
    try:
        import resource
    except ImportError:  # Windows
        return
    which = getattr(resource, name, None)
    if which is None:
        return
    try:
        _soft, hard = resource.getrlimit(which)
        if hard != resource.RLIM_INFINITY:
            value = min(value, hard)
        resource.setrlimit(which, (value, value))
    except (ValueError, OSError):  # non supportato (es. RLIMIT_AS su alcuni sistemi): si va avanti
        pass


def _cpu_budget(seconds: int) -> None:
    """Tempo CPU massimo per la richiesta in corso: SIGXCPU (il figlio termina) oltre il tempo
    già usato + `seconds`. Il limite rigido non si abbassa, così si rinnova a ogni richiesta."""
    if seconds <= 0:
        return
    try:
        import resource
    except ImportError:
        return
    which = getattr(resource, "RLIMIT_CPU", None)
    if which is None:
        return
    try:
        usage = resource.getrusage(resource.RUSAGE_SELF)
        soft = int(usage.ru_utime + usage.ru_stime) + 1 + seconds
        _old, hard = resource.getrlimit(which)
        if hard != resource.RLIM_INFINITY:
            soft = min(soft, hard)
        resource.setrlimit(which, (soft, hard))
    except (ValueError, OSError):
        pass


# ---------- apertura del file ----------


def _valid_parts(rel) -> bool:
    return (
        isinstance(rel, list)
        and len(rel) > 0
        and all(
            isinstance(p, str)
            and p not in ("", ".", "..")
            and "/" not in p
            and "\0" not in p
            and (os.altsep is None or os.altsep not in p)
            and os.sep not in p
            for p in rel
        )
    )


def _open_raw(req: dict) -> int:
    """Apre il RAW una volta sola, senza seguire collegamenti, e lo verifica con `fstat`."""
    root, rel = req.get("root"), req.get("rel")
    if not isinstance(root, str) or not _valid_parts(rel):
        raise _Refused("not_a_file")
    flags = os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK | _O_BINARY
    try:
        if _USE_DIR_FD:
            dfd = os.open(root, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW)
            try:
                for part in rel[:-1]:
                    nfd = os.open(part, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW, dir_fd=dfd)
                    os.close(dfd)
                    dfd = nfd
                fd = os.open(rel[-1], flags, dir_fd=dfd)
            finally:
                os.close(dfd)
        else:
            fd = os.open(os.path.join(root, *rel), flags)
    except OSError as err:
        if err.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK):
            raise _Refused("not_a_file") from None
        raise _Refused("unreadable") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise _Refused("not_a_file")
        if (st.st_dev, st.st_ino) != (req.get("dev"), req.get("ino")):
            raise _Refused("not_a_file")  # non è il file controllato dal padre
        if st.st_size == 0:
            raise _Refused("empty")
        if st.st_size > req["params"]["max_file_bytes"]:
            raise _Refused("too_large")
        return fd
    except BaseException:
        os.close(fd)
        raise


def _fd_path(fd: int, req: dict) -> str:
    """Percorso con cui LibRaw apre lo stesso file del descrittore `fd`."""
    if sys.platform.startswith("linux") and os.path.isdir("/proc/self/fd"):
        return f"/proc/self/fd/{fd}"
    if sys.platform == "darwin" and os.path.isdir("/dev/fd"):
        return f"/dev/fd/{fd}"
    # Windows (e sistemi senza /proc né /dev/fd): il descrittore resta aperto durante imread.
    return os.path.join(req["root"], *req["rel"])


def _jpeg(img: Image.Image, quality: int = 90) -> bytes:
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


# ---------- operazioni ----------


def _thumb(mod, path: str, params: dict) -> bytes:
    max_preview = params["max_preview_bytes"]
    with mod.imread(path) as raw:
        flip = int(getattr(raw.sizes, "flip", 0) or 0)
        try:
            thumb = raw.extract_thumb()
        except Exception:  # nessuna anteprima o formato non gestito: il padre usa il ripiego
            return encode_reply(STATUS_OK, flip)
        if thumb.format == mod.ThumbFormat.JPEG:
            data = thumb.data
            if len(data) > max_preview:  # prima di qualsiasi copia
                return encode_reply(STATUS_OK, flip)
            return encode_reply(STATUS_OK, flip, KIND_JPEG, bytes(data))
        arr = thumb.data  # bitmap (numpy uint8, altezza x larghezza x 3)
        if getattr(arr, "nbytes", max_preview + 1) > max_preview:
            return encode_reply(STATUS_OK, flip)
        return encode_reply(STATUS_OK, flip, KIND_BITMAP, _jpeg(Image.fromarray(arr)))


def _develop(mod, path: str, params: dict) -> bytes:
    with mod.imread(path) as raw:  # imread legge solo l'intestazione: nessun buffer grezzo
        sizes = raw.sizes
        width, height = int(sizes.width), int(sizes.height)
        # Memoria reale di LibRaw: buffer grezzo intero (16 bit per pixel del sensore, anche
        # fuori dall'area utile) + immagine di lavoro (4 canali × 16 bit). Stima per eccesso.
        raw_w = int(getattr(sizes, "raw_width", 0) or width)
        raw_h = int(getattr(sizes, "raw_height", 0) or height)
        img_w = int(getattr(sizes, "iwidth", 0) or width)
        img_h = int(getattr(sizes, "iheight", 0) or height)
        need = raw_w * raw_h * 2 + img_w * img_h * 8
        # Memoria dell'immagine a metà risoluzione (RGB 8 bit) restituita da postprocess.
        half = ((width + 1) // 2) * ((height + 1) // 2) * 3
        if half <= 0 or half > params["max_preview_bytes"] or need > params["max_memory_bytes"]:
            raise _Refused("too_large")
        rgb = raw.postprocess(half_size=True, use_camera_wb=True, output_bps=8)
    img = Image.fromarray(rgb)
    size = params["thumb_size"]
    img.thumbnail((size, size), Image.Resampling.LANCZOS)
    return encode_reply(STATUS_OK, 0, KIND_DEVELOPED, _jpeg(img))


_OPS = {"thumb": _thumb, "develop": _develop}


def _handle(mod, buf: bytes) -> bytes:
    try:
        req = json.loads(buf.decode("utf-8"))
        op = _OPS[req["op"]]
        params = req["params"]
    except Exception:
        return encode_reply(_STATUS_OF["unreadable"])
    if mod is None:
        return encode_reply(_STATUS_OF["module_missing"])
    fd = None
    try:
        _cpu_budget(int(params.get("cpu_seconds", 0)))
        fd = _open_raw(req)
        return op(mod, _fd_path(fd, req), params)
    except _Refused as exc:
        return encode_reply(_STATUS_OF[exc.code])
    except MemoryError:
        return encode_reply(_STATUS_OF["too_large"])
    except Exception as exc:  # LibRaw: file troncato, formato non supportato, dati corrotti...
        code = "too_large" if type(exc).__name__ in _MEMORY_ERRORS else "unreadable"
        return encode_reply(_STATUS_OF[code])
    finally:
        if fd is not None:
            os.close(fd)


def child_main(conn, module_name: str, limits: dict | None = None) -> None:
    """Ciclo del figlio: una richiesta alla volta finché il padre chiude la connessione."""
    limits = limits or {}
    _silence_std_streams()
    _die_with_parent(limits.get("parent_pid"))
    _watch_parent()
    _set_limit("RLIMIT_CORE", 0)  # un figlio terminato da un limite non lascia file core
    if limits.get("max_memory_bytes"):
        _set_limit("RLIMIT_AS", int(limits["max_memory_bytes"]))
    # numpy (caricato da rawpy) avvia un thread OpenBLAS per core, ognuno con decine di MB di
    # spazio di indirizzi: con molti core supererebbe RLIMIT_AS. Qui non serve l'algebra lineare.
    for var in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[var] = "1"
    try:
        mod = importlib.import_module(module_name)
    except Exception:
        mod = None
    while True:
        try:
            buf = conn.recv_bytes(MAX_REQUEST_BYTES)
        except (EOFError, OSError):
            return
        reply = _handle(mod, buf)
        try:
            conn.send_bytes(reply)
        except (OSError, ValueError):
            return
