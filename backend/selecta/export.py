"""Esportazione dei preferiti nella sottocartella `Selecta_selezione` (Fase 8).

È il codice più delicato del progetto: scrive nella cartella dell'utente. Regole:

- Destinazione: sempre e solo `<cartella della sessione>/Selecta_selezione`. Il percorso viene
  dal database, mai dalla richiesta. Se esiste ed è un collegamento simbolico (o una giunzione
  di Windows) si rifiuta (409). La cartella si apre senza seguire collegamenti (`O_NOFOLLOW`) e
  tutte le operazioni usano quel descrittore (`dir_fd`), così uno scambio dopo il controllo non
  porta fuori dalla cartella. Dove i descrittori di cartella mancano (Windows) la cartella si
  «blocca» con un handle aperto senza `FILE_SHARE_DELETE` (non si può rinominare né sostituire
  finché l'esportazione è in corso) e prima di ogni operazione si riverifica che sia ancora la
  stessa (dispositivo, inode e percorso risolto); se è cambiata: 409 `destination_changed`.
- Sorgenti: file regolari (non collegamenti simbolici) il cui percorso risolto sta dentro la
  cartella della sessione. Aperti in sola lettura, mai in scrittura, e con `O_NONBLOCK`: un file
  speciale (FIFO) messo al posto della foto dopo il controllo non blocca l'esportazione.
- Nomi: solo il nome originale (basename), senza caratteri di controllo (un a capo nel nome
  aggiungerebbe righe all'elenco). Le sottocartelle per scena le genera l'app.
- Nessuna sovrascrittura: i file si creano con creazione esclusiva (`O_EXCL` o `os.link`, che
  falliscono se il nome esiste). Se il nome esiste: identico (dimensione e SHA-256) = saltato,
  diverso = suffisso `_1`, `_2`, ... provato con lo stesso meccanismo (nessuna gara).
- Copia: scrive su un file temporaneo nella stessa cartella e lo pubblica con `os.link` solo a
  copia finita, quindi il nome definitivo non punta mai a un file a metà. La copia conserva la
  data di modifica dell'originale. (Solo se il file system non supporta i collegamenti fisici,
  cioè FAT/exFAT, ripiega su un controllo + `os.rename`: finestra di gara minima; qualsiasi
  altro errore ferma la scrittura di quel file.) I temporanei rimasti da un'esportazione
  interrotta (crash, spegnimento) si tolgono all'inizio dell'esportazione successiva.
- Elenco e CSV riportano il nome con cui il file sta davvero in `Selecta_selezione` (con il
  suffisso, se c'è, e la sottocartella della scena).
- Hard link: se fallisce (altro disco, file system che non lo supporta, permessi) ripiega sulla
  copia e lo segnala (`fallback_copy`).
"""

from __future__ import annotations

import contextlib
import csv
import errno
import hashlib
import io
import itertools
import os
import re
import secrets
import stat
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from .config import ExportConfig
from .db import connect, touch_session
from .decisions import fail, review_state
from .evaluation import session_results
from .scanner import EXCLUDED_DIR
from .security import require_same_origin
from .sessions import RowId

SELECTION_DIR = EXCLUDED_DIR  # «Selecta_selezione»
TEXT_LIST_NAME = "Selecta_preferiti.txt"
CSV_NAME = "Selecta_preferiti.csv"
TMP_PREFIX = ".selecta-tmp-"
MAX_NAME_BYTES = 255
# Primo carattere che fa leggere la cella come formula (anche nelle varianti a larghezza piena).
CSV_DANGEROUS = frozenset("=+-@\t\r\n\uff1d\uff0b\uff0d\uff20")
TMP_RE = re.compile(re.escape(TMP_PREFIX) + r"[0-9a-f]{16}")

_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)
# Aprire una FIFO in lettura senza O_NONBLOCK aspetta per sempre uno scrittore. Sui file
# regolari il flag non ha effetto.
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_READ_FLAGS = os.O_RDONLY | _O_NOFOLLOW | _O_BINARY | _O_NONBLOCK
# Errori di `os.link` che vogliono dire «il file system non ha collegamenti fisici».
_NO_HARDLINK_ERRNOS = frozenset(
    getattr(errno, n) for n in ("EPERM", "EOPNOTSUPP", "ENOTSUP", "ENOSYS") if hasattr(errno, n)
)
_NO_HARDLINK_WINERRORS = frozenset({1, 50})  # ERROR_INVALID_FUNCTION, ERROR_NOT_SUPPORTED
# Con i descrittori di cartella (Linux, macOS) ogni operazione resta ancorata alla cartella
# aperta; dove mancano (Windows) si usano i percorsi, con controlli prima di ogni passo.
_USE_DIR_FD = (
    _O_NOFOLLOW != 0
    and _O_DIRECTORY != 0
    and os.open in os.supports_dir_fd
    and os.link in os.supports_dir_fd
    and os.mkdir in os.supports_dir_fd
)


class ExportError(Exception):
    """Errore che si traduce in una risposta 4xx con un tipo fisso (mai percorsi né chiavi)."""

    def __init__(self, status: int, kind: str) -> None:
        super().__init__(kind)
        self.status = status
        self.kind = kind


# ---------- cartella di destinazione ----------


def _is_link_or_junction(path: str) -> bool:
    return os.path.islink(path) or (hasattr(os.path, "isjunction") and os.path.isjunction(path))


def _pin_dir(path: str):
    """Windows: handle sulla cartella senza `FILE_SHARE_DELETE`.

    Finché resta aperto nessuno può rinominare, spostare o eliminare la cartella (né le cartelle
    che la contengono), quindi non può essere sostituita da un collegamento o da una giunzione.
    Con `FILE_FLAG_OPEN_REPARSE_POINT` una giunzione si apre come tale (e poi viene rifiutata dal
    controllo), non viene seguita. Altrove restituisce None: bastano i descrittori di cartella.
    """
    if not sys.platform.startswith("win"):
        return None
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = k32.CreateFileW
    create.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    create.restype = wintypes.HANDLE
    file_list_directory, share_read_write, open_existing = 0x1, 0x1 | 0x2, 3
    backup_semantics, open_reparse_point = 0x02000000, 0x00200000
    handle = create(
        path,
        file_list_directory,
        share_read_write,  # niente FILE_SHARE_DELETE: rinomina ed eliminazione bloccate
        None,
        open_existing,
        backup_semantics | open_reparse_point,
        None,
    )
    if handle is None or handle == wintypes.HANDLE(-1).value:
        raise ExportError(409, "destination_not_a_folder")
    return handle


def _unpin_dir(handle) -> None:
    if handle is None:
        return
    import ctypes
    from ctypes import wintypes

    close = ctypes.WinDLL("kernel32").CloseHandle
    close.argtypes = [wintypes.HANDLE]  # senza, un handle a 64 bit verrebbe troncato
    close.restype = wintypes.BOOL
    close(handle)


class _Dir:
    """Cartella aperta senza seguire collegamenti simbolici; tutte le operazioni sono relative.

    Con `fd` (Linux, macOS) le operazioni usano il descrittore. Senza (Windows) usano il percorso:
    la cartella è bloccata da `_pin_dir` e `_verify` controlla prima di ogni operazione che il
    percorso porti ancora alla stessa cartella aperta all'inizio.
    """

    def __init__(
        self,
        path: str,
        fd: int | None,
        ident: tuple[int, int] | None = None,
        real: str | None = None,
        pin=None,
    ) -> None:
        self.path = path
        self.fd = fd
        self.ident = ident  # (st_dev, st_ino) all'apertura, solo senza fd
        self.real = real  # percorso risolto all'apertura, solo senza fd
        self.pin = pin

    @classmethod
    def open(cls, path: str) -> _Dir:
        """Apre una cartella esistente. `ExportError` se è un collegamento o non una cartella."""
        if _USE_DIR_FD:
            try:
                fd = os.open(path, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW)
            except OSError as err:
                if err.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise ExportError(409, "destination_not_a_folder") from None
                raise
            return cls(path, fd)
        pin = _pin_dir(path)
        try:
            st = os.lstat(path)
            if _is_link_or_junction(path) or not stat.S_ISDIR(st.st_mode):
                raise ExportError(409, "destination_not_a_folder")
            d = cls(path, None, (st.st_dev, st.st_ino), os.path.realpath(path), pin)
            d._verify()
            return d
        except BaseException:
            _unpin_dir(pin)
            raise

    def close(self) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        _unpin_dir(self.pin)
        self.pin = None

    def _verify(self) -> None:
        """Senza fd: il percorso porta ancora alla cartella aperta? Altrimenti 409."""
        if self.fd is not None:
            return
        try:
            st = os.lstat(self.path)
            same = (
                stat.S_ISDIR(st.st_mode)
                and not _is_link_or_junction(self.path)
                and (st.st_dev, st.st_ino) == self.ident
                and os.path.realpath(self.path) == self.real
            )
        except (OSError, ValueError):
            same = False
        if not same:
            raise ExportError(409, "destination_changed")

    def _p(self, name: str) -> str:
        if self.fd is not None:
            return name
        self._verify()
        return os.path.join(self.path, name)

    def names(self) -> list[str]:
        if self.fd is not None:
            return os.listdir(self.fd)
        self._verify()
        return os.listdir(self.path)

    def child(self, name: str, create: bool) -> _Dir:
        """Sottocartella (creata se serve, senza errori se esiste già), mai un collegamento."""
        if create:
            try:
                os.mkdir(self._p(name), 0o777, dir_fd=self.fd)
            except FileExistsError:
                pass
        sub = os.path.join(self.path, name)
        if self.fd is None:
            return _Dir.open(sub)
        try:
            fd = os.open(name, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW, dir_fd=self.fd)
        except OSError as err:
            if err.errno in (errno.ELOOP, errno.ENOTDIR):
                raise ExportError(409, "destination_not_a_folder") from None
            raise
        return _Dir(sub, fd)

    def lstat(self, name: str) -> os.stat_result:
        return os.lstat(self._p(name), dir_fd=self.fd)

    def create_exclusive(self, name: str) -> int:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_BINARY
        fd = os.open(self._p(name), flags, 0o666, dir_fd=self.fd)
        if self.fd is None:
            try:  # il file creato deve stare nella cartella verificata
                self._verify()
                st = os.fstat(fd)
                if (st.st_dev, st.st_ino) != _ident(os.lstat(os.path.join(self.path, name))):
                    raise ExportError(409, "destination_changed")
            except BaseException:
                os.close(fd)
                raise
        return fd

    def open_read(self, name: str) -> int:
        return os.open(self._p(name), _READ_FLAGS, dir_fd=self.fd)

    def set_times(self, name: str, times_ns: tuple[int, int]) -> None:
        os.utime(self._p(name), ns=times_ns, dir_fd=self.fd)

    def link_from(self, src_path: str, name: str) -> None:
        """Collegamento fisico a un file esterno; non segue mai un collegamento simbolico."""
        os.link(src_path, self._p(name), dst_dir_fd=self.fd, follow_symlinks=False)

    def link_name(self, existing: str, name: str) -> None:
        """Pubblica `existing` con il nome `name`; `FileExistsError` se `name` esiste."""
        os.link(
            self._p(existing),
            self._p(name),
            src_dir_fd=self.fd,
            dst_dir_fd=self.fd,
            follow_symlinks=False,
        )

    def rename(self, old: str, new: str) -> None:
        os.rename(self._p(old), self._p(new), src_dir_fd=self.fd, dst_dir_fd=self.fd)

    def replace(self, old: str, new: str) -> None:
        """Sostituzione atomica di `new` con `old` (Fase 10: solo XMP già scritti da Selecta)."""
        os.replace(self._p(old), self._p(new), src_dir_fd=self.fd, dst_dir_fd=self.fd)

    def unlink(self, name: str) -> None:
        try:
            os.unlink(self._p(name), dir_fd=self.fd)
        except FileNotFoundError:
            pass


def _ident(st: os.stat_result) -> tuple[int, int]:
    return st.st_dev, st.st_ino


def open_destination(root: str, create: bool) -> _Dir | None:
    """Apre `<root>/Selecta_selezione`. 409 se è un collegamento. None se manca e `create` è no."""
    dest = os.path.join(root, SELECTION_DIR)
    try:
        st = os.lstat(dest)
    except FileNotFoundError:
        if not create:
            return None
        try:
            os.mkdir(dest)
        except FileExistsError:
            pass  # creata nel frattempo: si apre con gli stessi controlli
        st = os.lstat(dest)
    if stat.S_ISLNK(st.st_mode) or _is_link_or_junction(dest):
        raise ExportError(409, "destination_is_symlink")
    if not stat.S_ISDIR(st.st_mode):
        raise ExportError(409, "destination_not_a_folder")
    return _Dir.open(dest)


# ---------- sorgenti ----------


@dataclass
class Source:
    photo_id: int
    group_index: int
    path: str  # percorso dell'originale (non esce mai dall'app)
    name: str  # nome originale (basename), già verificato
    size: int = 0
    dev: int = 0
    ino: int = 0
    _digest: str | None = field(default=None, repr=False)
    companion: bool = False  # (Fase 11) JPEG compagno di un RAW: si esporta con il RAW


def safe_name(path: str) -> str | None:
    """Nome del file (basename) se è un nome semplice; None se è anomalo."""
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    if (
        not name
        or name in (".", "..")
        or any(ord(c) < 32 or ord(c) == 127 or c in "\x85\u2028\u2029" for c in name)
        or "/" in name
        or "\\" in name
        or len(name.encode("utf-8", "replace")) > MAX_NAME_BYTES
        or name.startswith(TMP_PREFIX)
    ):
        return None
    try:
        name.encode("utf-8")
    except UnicodeError:
        return None
    return name


def check_source(src: Source, root_real: str, dest_real: str | None) -> str | None:
    """Motivo del rifiuto (stringa fissa) oppure None se il file si può esportare."""
    try:
        st = os.lstat(src.path)
    except FileNotFoundError:
        return "source_missing"
    except OSError:
        return "source_unreadable"
    if stat.S_ISLNK(st.st_mode):
        return "source_is_symlink"
    if not stat.S_ISREG(st.st_mode):
        return "source_not_a_file"
    try:
        real = os.path.realpath(src.path)
    except (OSError, ValueError):
        return "source_unreadable"
    if not Path(real).is_relative_to(root_real):
        return "source_outside_folder"
    if dest_real is not None and Path(real).is_relative_to(dest_real):
        return "source_inside_destination"
    src.size, src.dev, src.ino = st.st_size, st.st_dev, st.st_ino
    return None


def _open_source(src: Source) -> int:
    """Apre l'originale in SOLA LETTURA, senza seguire collegamenti, e ne verifica l'identità."""
    fd = os.open(src.path, _READ_FLAGS)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (st.st_dev, st.st_ino) != (src.dev, src.ino):
            raise ExportError(409, "source_changed")
        return fd
    except BaseException:
        os.close(fd)
        raise


def _hash_fd(fd: int, chunk: int) -> str:
    h = hashlib.sha256()
    while block := os.read(fd, chunk):
        h.update(block)
    return h.hexdigest()


def _source_digest(src: Source, chunk: int) -> str:
    if src._digest is None:
        fd = _open_source(src)
        try:
            src._digest = _hash_fd(fd, chunk)
        finally:
            os.close(fd)
    return src._digest


# ---------- scrittura ----------


@dataclass
class Counters:
    written: int = 0
    linked: int = 0
    copied: int = 0
    skipped_identical: int = 0
    renamed: int = 0
    fallback_copy_files: int = 0
    failed: list[dict] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)


def _same_as_existing(d: _Dir, name: str, size: int, digest, chunk: int) -> bool:
    """Il file già presente è identico (dimensione e hash)? Collegamenti e non-file: no."""
    try:
        st = d.lstat(name)
        if not stat.S_ISREG(st.st_mode) or st.st_size != size:
            return False
        fd = d.open_read(name)
    except OSError:
        return False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return False
        return _hash_fd(fd, chunk) == digest()
    finally:
        os.close(fd)


def _candidate(name: str, n: int) -> str:
    """Nome con il suffisso `_n` (n = 0: il nome stesso)."""
    if n == 0:
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:  # senza estensione (o nome come «.jpg»)
        stem, ext = name, ""
    else:
        ext = "." + ext
    return f"{stem}_{n}{ext}"


def _candidates(name: str, limit: int, start: int = 0, only: bool = False):
    """Nomi da provare: dal suffisso `start` fino a `limit` (solo quello con `only`)."""
    for n in range(start, start + 1 if only else limit + 1):
        yield _candidate(name, n)


def _free_or_same(d: _Dir, name: str, src: Source, chunk: int) -> bool:
    """Il nome è libero, oppure c'è già proprio quel file (stesso contenuto)?"""
    try:
        d.lstat(name)
    except FileNotFoundError:
        return True
    return _same_as_existing(d, name, src.size, lambda: _source_digest(src, chunk), chunk)


def _pair_suffix(d: _Dir, main: Source, companion: Source, cfg: ExportConfig) -> int:
    """(Fase 11) Primo suffisso libero per ENTRAMBI i file di una coppia RAW+JPEG.

    Il RAW e il JPEG compagno devono avere lo stesso nome anche in `Selecta_selezione`
    (Lightroom e darktable riconoscono la coppia dal nome): un conflitto su uno dei due sposta
    tutti e due allo stesso suffisso. Un file già presente e identico conta come libero.
    """
    chunk = cfg.hash_chunk_kb * 1024
    for n in range(cfg.max_name_suffix + 1):
        if _free_or_same(d, _candidate(main.name, n), main, chunk) and _free_or_same(
            d, _candidate(companion.name, n), companion, chunk
        ):
            return n
    raise ExportError(409, "too_many_name_collisions")


def _no_hardlinks(err: OSError) -> bool:
    """L'errore dice che il file system non supporta i collegamenti fisici (FAT/exFAT...)?"""
    return (
        err.errno in _NO_HARDLINK_ERRNOS or getattr(err, "winerror", None) in _NO_HARDLINK_WINERRORS
    )


def _publish_copy(d: _Dir, tmp: str, final: str) -> bool:
    """Dà il nome definitivo al file temporaneo senza sovrascrivere. False se `final` esiste."""
    try:
        d.link_name(tmp, final)
    except FileExistsError:
        return False
    except OSError as err:
        if err.errno == errno.EEXIST:
            return False
        if not _no_hardlinks(err):
            raise  # qualsiasi altro errore: niente ripiego che potrebbe sovrascrivere
        # File system senza collegamenti fisici (FAT/exFAT...): controllo + rinomina. Su Windows
        # `os.rename` non sovrascrive mai; altrove resta una finestra minima.
        try:
            d.lstat(final)
            return False
        except FileNotFoundError:
            pass
        d.rename(tmp, final)
        return True
    d.unlink(tmp)
    return True


def _write_via_temp(d: _Dir, names, write, same, times_ns=None) -> tuple[str, str]:
    """Scrive in un file temporaneo e lo pubblica con il primo nome libero.

    `names` genera i nomi candidati; `write(fd)` riempie il temporaneo; `same(name)` dice se
    un file già presente con quel nome è identico; `times_ns` (accesso, modifica) sono le date
    da dare alla copia. Esiti: («written», nome) o («identical», nome).
    Prima di copiare si scorrono i nomi: un identico già presente evita di riscrivere tutto.
    """
    names = iter(names)
    first = None
    for name in names:
        try:
            d.lstat(name)
        except FileNotFoundError:
            first = name
            break
        if same(name):
            return "identical", name
    if first is None:
        raise ExportError(409, "too_many_name_collisions")
    tmp = f"{TMP_PREFIX}{secrets.token_hex(8)}"
    fd = d.create_exclusive(tmp)
    published = False
    try:
        try:
            write(fd)
            if times_ns is not None and os.utime in os.supports_fd:
                _keep_times(lambda: os.utime(fd, ns=times_ns))
            os.fsync(fd)
        finally:
            os.close(fd)
        if times_ns is not None and os.utime not in os.supports_fd:
            _keep_times(lambda: d.set_times(tmp, times_ns))
        # Il nome può essere stato preso nel frattempo: la pubblicazione è esclusiva, quindi
        # in quel caso si confronta e si passa al nome successivo.
        for name in itertools.chain([first], names):
            if _publish_copy(d, tmp, name):
                published = True
                return "written", name
            if same(name):
                return "identical", name
        raise ExportError(409, "too_many_name_collisions")
    finally:
        if not published:
            d.unlink(tmp)  # nessun file parziale resta nella cartella


def _keep_times(apply) -> None:
    """Data dell'originale sulla copia: utile ma non essenziale, un errore non ferma la copia."""
    try:
        apply()
    except (OSError, NotImplementedError):
        pass


def _copy_file(
    d: _Dir, src: Source, cfg: ExportConfig, start: int = 0, only: bool = False
) -> tuple[str, str]:
    chunk = cfg.hash_chunk_kb * 1024
    src_fd = _open_source(src)
    try:
        st = os.fstat(src_fd)

        def write(out_fd: int) -> None:
            while block := os.read(src_fd, chunk):
                view = memoryview(block)
                while view:
                    view = view[os.write(out_fd, view) :]

        return _write_via_temp(
            d,
            _candidates(src.name, cfg.max_name_suffix, start, only),
            write,
            lambda name: _same_as_existing(
                d, name, src.size, lambda: _source_digest(src, chunk), chunk
            ),
            (st.st_atime_ns, st.st_mtime_ns),  # la copia conserva la data dell'originale
        )
    finally:
        os.close(src_fd)


def _hardlink_file(
    d: _Dir, src: Source, cfg: ExportConfig, start: int = 0, only: bool = False
) -> tuple[str, str]:
    """Collegamento fisico con creazione esclusiva. `OSError` se il collegamento non è possibile."""
    chunk = cfg.hash_chunk_kb * 1024
    for name in _candidates(src.name, cfg.max_name_suffix, start, only):
        try:
            d.link_from(src.path, name)
        except FileExistsError:
            if _same_as_existing(d, name, src.size, lambda: _source_digest(src, chunk), chunk):
                return "identical", name
            continue
        # Verifica dopo il fatto: il nome creato deve essere proprio quell'originale (e non un
        # collegamento simbolico scambiato nel frattempo); altrimenti si rimuove e si rifiuta.
        st = d.lstat(name)
        if not stat.S_ISREG(st.st_mode) or (st.st_dev, st.st_ino) != (src.dev, src.ino):
            d.unlink(name)
            raise ExportError(409, "source_changed")
        return "linked", name
    raise ExportError(409, "too_many_name_collisions")


def _write_bytes(d: _Dir, name: str, data: bytes, cfg: ExportConfig) -> tuple[str, str]:
    """File generato dall'app (lista, CSV) con le stesse regole: mai sovrascritto."""
    digest = hashlib.sha256(data).hexdigest()
    chunk = cfg.hash_chunk_kb * 1024

    def write(fd: int) -> None:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view) :]

    return _write_via_temp(
        d,
        _candidates(name, cfg.max_name_suffix),
        write,
        lambda n: _same_as_existing(d, n, len(data), lambda: digest, chunk),
    )


# ---------- elenco, CSV ----------


def csv_cell(value) -> str:
    """Testo sicuro per una cella: contro l'iniezione di formule si antepone un apostrofo.

    Pericolosi: = + - @ (anche a larghezza piena), tabulazione, a capo; anche dopo spazi
    iniziali, che alcuni fogli di calcolo ignorano."""
    text = "" if value is None else str(value)
    if text[:1] in CSV_DANGEROUS or text.lstrip()[:1] in CSV_DANGEROUS:
        return "'" + text
    return text


CSV_COLUMNS = ("file", "scene", "ai_score", "sharpness", "exposure", "decision", "ai_note")


def build_csv(rows: list[dict]) -> bytes:
    out = io.StringIO(newline="")
    w = csv.writer(out, lineterminator="\r\n")  # virgole e virgolette: citazione automatica
    w.writerow(CSV_COLUMNS)
    for r in rows:
        w.writerow([csv_cell(r[k]) for k in CSV_COLUMNS])
    return out.getvalue().encode("utf-8-sig")  # con BOM: Excel legge bene gli accenti


def build_text_list(rows: list[dict]) -> bytes:
    return "".join(f"{r['file']}\n" for r in rows).encode("utf-8")


# ---------- piano ed esecuzione ----------


_locks_guard = threading.Lock()
_active: set[int] = set()  # sessioni con un'esportazione (o un'eliminazione) in corso
_active_roots: dict[str, int | None] = {}  # cartella in uso -> sessione che la usa


def active_exports() -> set[int]:
    with _locks_guard:
        return set(_active)


def _begin(session_id: int) -> None:
    with _locks_guard:
        if session_id in _active:
            raise ExportError(409, "export_running")
        _active.add(session_id)


def _end(session_id: int) -> None:
    with _locks_guard:
        _active.discard(session_id)


def _overlaps(a: str, b: str) -> bool:
    """Le due radici (già risolte e normalizzate) coincidono o una contiene l'altra?"""
    pa, pb = Path(a), Path(b)
    return pa == pb or pa.is_relative_to(pb) or pb.is_relative_to(pa)


@contextlib.contextmanager
def _root_lock(root: str, session_id: int | None = None):
    """Una sola operazione (esportazione o XMP) per cartella: due sessioni possono avere la
    stessa cartella, o cartelle annidate (`foto/` e `foto/sotto/`). Si rifiuta (409) se
    un'operazione in corso ha una radice uguale, antenata o discendente: così la pulizia dei
    temporanei non tocca mai quelli di un'altra operazione e due sessioni non scrivono gli
    stessi XMP insieme. Il tipo dell'errore dice chi la occupa: `export_running` se è la stessa
    sessione, `folder_busy` se è un'altra sessione (stessa cartella o annidata). Nessun
    percorso nella risposta."""
    key = os.path.normcase(root)
    with _locks_guard:
        owners = [owner for other, owner in _active_roots.items() if _overlaps(key, other)]
        if owners:
            same = session_id is not None and all(o == session_id for o in owners)
            raise ExportError(409, "export_running" if same else "folder_busy")
        _active_roots[key] = session_id
    try:
        yield
    finally:
        with _locks_guard:
            _active_roots.pop(key, None)


@contextlib.contextmanager
def session_reserved(session_id: int):
    """Riserva la sessione (per l'eliminazione): un'esportazione che parte nel frattempo riceve
    409 `export_running`. `ExportError` se un'esportazione è già in corso."""
    _begin(session_id)
    try:
        yield
    finally:
        _end(session_id)


def _clean_temps(d: _Dir) -> int:
    """Toglie i temporanei `.selecta-tmp-<16 esadecimali>` rimasti da un'esportazione interrotta.

    Solo file regolari con quel nome esatto. Si usa solo dentro `Selecta_selezione` (e le
    sottocartelle delle scene): l'esportazione e, per gli XMP delle copie, `xmp.py`. Nelle
    cartelle degli originali `xmp.py` usa `_clean_own_xmp_temps`, che toglie un temporaneo solo
    se il contenuto è un XMP scritto da Selecta. Nessun'altra operazione sulla stessa cartella
    (o su una cartella antenata o discendente) è in corso (`_root_lock`)."""
    removed = 0
    try:
        names = d.names()
    except OSError:
        return 0
    for name in names:
        if not TMP_RE.fullmatch(name):
            continue
        try:
            if stat.S_ISREG(d.lstat(name).st_mode):
                d.unlink(name)
                removed += 1
        except OSError:
            pass
    return removed


def _clean_all_temps(dest: _Dir, ecfg: ExportConfig) -> int:
    removed = _clean_temps(dest)
    scene = re.compile(re.escape(ecfg.scene_folder_prefix) + r"-\d{3,}")
    try:
        names = dest.names()
    except OSError:
        return removed
    for name in names:
        if not scene.fullmatch(name):
            continue
        try:
            sub = dest.child(name, create=False)
        except (ExportError, OSError):
            continue  # collegamento o non una cartella: non si tocca
        try:
            removed += _clean_temps(sub)
        finally:
            sub.close()
    return removed


def _session_folder(conn, session_id: int) -> str:
    row = conn.execute("SELECT folder FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        raise ExportError(404, "session_not_found")
    return row["folder"]


def _root_real(folder: str) -> str:
    try:
        root = os.path.realpath(folder)
        if not os.path.isdir(root):
            raise ExportError(409, "folder_missing")
    except (OSError, ValueError):
        raise ExportError(409, "folder_missing") from None
    return root


def plan_sources(
    conn, session_id: int, cfg, raw_only: bool = False
) -> tuple[list[Source], list[dict], dict]:
    """Foto approvate come `Source`, più i rifiuti per nome anomalo. Niente accessi al disco.

    Fase 11: per una coppia RAW+JPEG il RAW (file principale) e, salvo `raw_only`, subito dopo
    il JPEG compagno (`Source.companion`). Una foto = una coppia: liste e conteggi contano solo
    i file principali. `state["pairs"]` = foto tenute con un JPEG compagno.
    """
    state = review_state(conn, session_id, cfg)
    kept = state["kept"]
    paths: dict[int, tuple[str, str | None]] = {}
    ids = [k["photo_id"] for k in kept]
    for i in range(0, len(ids), 500):
        part = ids[i : i + 500]
        marks = ",".join("?" * len(part))
        for r in conn.execute(
            f"SELECT id, path, companion_path FROM photos WHERE session_id = ? AND id IN ({marks})",
            (session_id, *part),
        ):
            paths[r["id"]] = (r["path"], r["companion_path"])
    sources: list[Source] = []
    rejected: list[dict] = []
    pairs = 0
    for k in kept:
        found = paths.get(k["photo_id"])
        if found is None:
            continue
        path, companion = found
        name = safe_name(path)
        if name is None:
            rejected.append({"photo_id": k["photo_id"], "reason": "unsafe_name"})
            continue
        sources.append(Source(k["photo_id"], k["group_index"], path, name))
        if companion:
            pairs += 1
            if raw_only:
                continue
            cname = safe_name(companion)
            if cname is None:
                rejected.append(
                    {"photo_id": k["photo_id"], "reason": "unsafe_name", "companion": True}
                )
                continue
            sources.append(
                Source(k["photo_id"], k["group_index"], companion, cname, companion=True)
            )
    state["pairs"] = pairs
    return sources, rejected, state


def scene_folder(cfg: ExportConfig, index: int) -> str:
    return f"{cfg.scene_folder_prefix}-{index:03d}"


def preview(conn, session_id: int, cfg, mode: str, raw_only: bool = False) -> dict:
    """Anteprima dell'operazione: quanti file, quanto spazio, se la cartella esiste già."""
    root = _root_real(_session_folder(conn, session_id))
    sources, rejected, state = plan_sources(conn, session_id, cfg, raw_only)
    dest = os.path.join(root, SELECTION_DIR)
    exists = os.path.lexists(dest)
    if exists and _is_link_or_junction(dest):
        raise ExportError(409, "destination_is_symlink")
    dest_real = os.path.realpath(dest) if exists else None
    anchor = dest if exists else root
    try:
        anchor_dev = os.stat(anchor).st_dev
    except OSError:
        anchor_dev = None
    total = cross = usable = 0
    for s in sources:
        if check_source(s, root, dest_real) is not None:
            continue
        usable += 1
        total += s.size
        if anchor_dev is not None and s.dev != anchor_dev:
            cross += 1
    return {
        "files": usable,
        "bytes": total,
        "bytes_written": 0 if mode == "hardlink" and cross == 0 else total,
        "destination_exists": exists,
        "hardlink_cross_device": cross,
        "unsafe_names": len(rejected),
        # Fase 11: foto tenute che sono coppie RAW+JPEG (l'opzione «RAW only» serve solo se > 0)
        "pairs": state["pairs"],
        "raw_only": raw_only,
    }


def run_export(
    conn,
    session_id: int,
    cfg,
    mode: str,
    structure: str,
    text: bool,
    as_csv: bool,
    raw_only: bool = False,
):
    root = _root_real(_session_folder(conn, session_id))
    sources, rejected_names, state = plan_sources(conn, session_id, cfg, raw_only)
    if not sources and not rejected_names:
        raise ExportError(409, "nothing_to_export")
    opts = (mode, structure, text, as_csv, raw_only)
    with _root_lock(root, session_id):
        out = _run_locked(conn, session_id, cfg, root, sources, rejected_names, state, opts)
    touch_session(conn, session_id)
    conn.commit()
    return out


def _run_locked(conn, session_id, cfg, root, sources, rejected_names, state, opts) -> dict:
    ecfg: ExportConfig = cfg.export
    mode, structure, text, as_csv, raw_only = opts
    count = Counters()
    count.rejected.extend(rejected_names)
    dest = open_destination(root, create=True)
    assert dest is not None
    try:
        _clean_all_temps(dest, ecfg)
        dest_real = os.path.realpath(dest.path)
        done: list[tuple[Source, str]] = []  # (foto, percorso in Selecta_selezione)
        subdirs: dict[int, _Dir] = {}
        # Fase 11: coppie RAW+JPEG. Il compagno segue il suffisso scelto per il RAW.
        companions = {s.photo_id: s for s in sources if s.companion}
        pair_suffix: dict[int, int] = {}  # foto -> suffisso con cui è stato esportato il RAW
        try:
            for s in sources:
                extra = {"companion": True} if s.companion else {}
                reason = check_source(s, root, dest_real)
                if reason is not None:
                    count.rejected.append({"photo_id": s.photo_id, "reason": reason, **extra})
                    continue
                try:
                    target, prefix = dest, ""
                    if structure == "scenes":
                        folder = scene_folder(ecfg, s.group_index)
                        if s.group_index not in subdirs:
                            subdirs[s.group_index] = dest.child(folder, create=True)
                        target, prefix = subdirs[s.group_index], folder + "/"
                    start, only, comp = 0, False, None
                    if s.companion:
                        if s.photo_id in pair_suffix:  # stesso suffisso del RAW, nessun altro
                            start, only = pair_suffix[s.photo_id], True
                    else:
                        comp = companions.get(s.photo_id)
                        if comp is not None and check_source(comp, root, dest_real) is None:
                            start = _pair_suffix(target, s, comp, ecfg)
                        else:
                            comp = None
                    name = _export_one(target, s, mode, ecfg, count, start, only)
                    if comp is not None:
                        pair_suffix[s.photo_id] = _suffix_of(s.name, name, start, ecfg)
                    if not s.companion:  # liste: una riga per foto (il file principale)
                        done.append((s, prefix + name))
                except ExportError as err:
                    if err.kind == "destination_changed":
                        raise  # la cartella non è più quella verificata: si ferma tutto
                    count.failed.append({"photo_id": s.photo_id, "reason": err.kind, **extra})
                except OSError:
                    count.failed.append({"photo_id": s.photo_id, "reason": "write_failed", **extra})
        finally:
            for sub in subdirs.values():
                sub.close()
        lists = _write_lists(conn, session_id, dest, done, state, text, as_csv, ecfg, count)
    finally:
        dest.close()
    return {
        "ok": not count.failed,
        "mode": mode,
        "structure": structure,
        # foto, non file: una coppia RAW+JPEG conta una volta
        "approved": sum(not s.companion for s in sources)
        + sum(not r.get("companion") for r in rejected_names),
        "companions": sum(s.companion for s in sources),
        "raw_only": raw_only,
        "written": count.written,
        "linked": count.linked,
        "copied": count.copied,
        "skipped_identical": count.skipped_identical,
        "renamed": count.renamed,
        "fallback_copy": count.fallback_copy_files > 0,
        "fallback_copy_files": count.fallback_copy_files,
        "failed": count.failed,
        "rejected": count.rejected,
        "lists": lists,
    }


def _suffix_of(name: str, final: str, start: int, ecfg: ExportConfig) -> int:
    """Suffisso `n` (da `start`) con cui `name` è diventato `final`."""
    for n in range(start, ecfg.max_name_suffix + 1):
        if _candidate(name, n) == final:
            return n
    return start


def _export_one(
    d: _Dir,
    s: Source,
    mode: str,
    ecfg: ExportConfig,
    count: Counters,
    start: int = 0,
    only: bool = False,
) -> str:
    """Esporta una foto e restituisce il nome che ha in `d` (con l'eventuale suffisso).

    `start`: primo suffisso da provare; `only`: solo quello (il compagno di una coppia).
    """
    outcome = None
    kind = "copied"
    if mode == "hardlink":
        try:
            outcome = _hardlink_file(d, s, ecfg, start, only)
            kind = "linked"
        except ExportError:
            raise
        except OSError as err:
            if err.errno == errno.ENOSPC:
                raise
            # Altro disco, file system senza collegamenti, permessi: si ripiega sulla copia.
            count.fallback_copy_files += 1
    if outcome is None:
        outcome = _copy_file(d, s, ecfg, start, only)
    result, name = outcome
    if result == "identical":
        count.skipped_identical += 1
        return name
    count.written += 1
    if kind == "linked":
        count.linked += 1
    else:
        count.copied += 1
    if name != s.name:
        count.renamed += 1
    return name


def _write_lists(conn, session_id, dest, done, state, text, as_csv, ecfg, count) -> list[str]:
    if not (text or as_csv) or not done:
        return []
    meta = _photo_rows(conn, session_id, [s.photo_id for s, _ in done])
    ai = session_results(conn, session_id)
    rows = []
    for s, exported_as in done:
        m = meta.get(s.photo_id, {})
        r = ai.get(s.photo_id) or {}
        rows.append(
            {
                "file": exported_as,  # il nome reale in Selecta_selezione, non l'originale
                "scene": s.group_index,
                "ai_score": r.get("score"),
                "sharpness": m.get("sharpness"),
                "exposure": m.get("exposure"),
                "decision": "your pick" if state["user"].get(s.photo_id) == "keep" else "AI pick",
                "ai_note": r.get("reason", ""),
            }
        )
    written = []
    for wanted, flag, data in (
        (TEXT_LIST_NAME, text, build_text_list),
        (CSV_NAME, as_csv, build_csv),
    ):
        if not flag:
            continue
        try:
            result, name = _write_bytes(dest, wanted, data(rows), ecfg)
        except (ExportError, OSError):
            count.failed.append({"photo_id": None, "reason": "list_failed"})
            continue
        if result == "written":
            written.append(name)
    return written


def _photo_rows(conn, session_id: int, ids: list[int]) -> dict[int, dict]:
    out: dict[int, dict] = {}
    for i in range(0, len(ids), 500):
        part = ids[i : i + 500]
        marks = ",".join("?" * len(part))
        for r in conn.execute(
            "SELECT p.id, m.sharpness, m.exposure FROM photos p "
            "LEFT JOIN photo_metrics m ON m.photo_id = p.id "
            f"WHERE p.session_id = ? AND p.id IN ({marks})",
            (session_id, *part),
        ):
            out[r["id"]] = {
                "sharpness": None if r["sharpness"] is None else round(r["sharpness"], 1),
                "exposure": None if r["exposure"] is None else round(r["exposure"], 3),
            }
    return out


# ---------- apertura della cartella ----------


def open_in_file_manager(path: str) -> bool:
    """Apre la cartella con il programma di sistema, senza shell. False se non disponibile.

    `open`/`xdg-open` si cercano solo nelle voci assolute del PATH (mai nella cartella
    corrente) e partono con l'ambiente ripulito dall'eseguibile PyInstaller (browser.py)."""
    from .browser import clean_env, which_absolute

    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore[attr-defined]  # noqa: S606
            return True
        env = clean_env()
        exe = which_absolute("open" if sys.platform == "darwin" else "xdg-open", env)
        if exe is None:
            return False
        subprocess.Popen(  # noqa: S603
            [exe, path],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except (OSError, ValueError):
        return False


# ---------- endpoint ----------

router = APIRouter(prefix="/api/sessions", dependencies=[Depends(require_same_origin)])

Mode = Literal["copy", "hardlink"]
Structure = Literal["single", "scenes"]


class ExportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Mode | None = None
    structure: Structure | None = None
    text_list: bool = False
    csv: bool = False
    raw_only: bool = False  # (Fase 11) coppie RAW+JPEG: esporta solo il RAW


def _raise(err: ExportError) -> HTTPException:
    return fail(err.status, err.kind)


@router.post("/{session_id}/export")
def export(session_id: RowId, request: Request, body: ExportBody | None = None) -> dict:
    cfg = request.app.state.config
    body = body or ExportBody()
    mode = body.mode or cfg.export.mode
    structure = body.structure or cfg.export.structure
    conn = connect()
    try:
        if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
            raise fail(404, "session_not_found")
        try:
            _begin(session_id)
        except ExportError as err:
            raise _raise(err) from None
        try:
            return run_export(
                conn,
                session_id,
                cfg,
                mode,
                structure,
                body.text_list,
                body.csv,
                body.raw_only,
            )
        except ExportError as err:
            raise _raise(err) from None
        except OSError:
            raise fail(409, "export_failed") from None
        finally:
            _end(session_id)
    finally:
        conn.close()


@router.get("/{session_id}/export/preview")
def export_preview(
    session_id: RowId,
    request: Request,
    mode: Annotated[Mode, Query()] = "copy",
    raw_only: Annotated[bool, Query()] = False,
) -> dict:
    conn = connect()
    try:
        try:
            return preview(conn, session_id, request.app.state.config, mode, raw_only)
        except ExportError as err:
            raise _raise(err) from None
    finally:
        conn.close()


@router.post("/{session_id}/export/open")
def export_open(session_id: RowId) -> dict:
    """Apre la `Selecta_selezione` di questa sessione (nessun percorso dalla richiesta)."""
    conn = connect()
    try:
        folder = _session_folder_or_404(conn, session_id)
    finally:
        conn.close()
    try:
        root = _root_real(folder)
        d = open_destination(root, create=False)
    except ExportError as err:
        raise _raise(err) from None
    if d is None:
        raise fail(409, "destination_missing")
    d.close()
    path = os.path.join(root, SELECTION_DIR)
    return {"opened": open_in_file_manager(path), "path": path}


def _session_folder_or_404(conn, session_id: int) -> str:
    try:
        return _session_folder(conn, session_id)
    except ExportError as err:
        raise _raise(err) from None
