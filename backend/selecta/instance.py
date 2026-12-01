"""Una sola istanza di Selecta per cartella dati, cioè per utente (Fase 12).

- `selecta.lock`: file bloccato dal sistema operativo (flock su macOS e Linux, msvcrt.locking
  su Windows) finché il server vive. Il blocco sparisce con il processo, anche dopo un arresto
  brusco (crash, kill, spegnimento): il file rimasto non conta, conta solo il blocco.
- `instance.json`: indirizzo del server in esecuzione ({"url", "port", "pid", "version"}).
  Lo legge il secondo avvio per aprire il browser sull'istanza già attiva; lo può aprire anche
  l'utente se il browser non parte. Si cancella all'arresto; se resta dopo un crash, il primo
  avvio successivo lo sovrascrive.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

LOCK_FILE = "selecta.lock"
INFO_FILE = "instance.json"
# Solo indirizzi del server locale: un instance.json alterato non può far aprire altri siti.
_URL = re.compile(r"http://127\.0\.0\.1:(\d{1,5})/")


class InstanceLock:
    def __init__(self, folder: Path, fd: int) -> None:
        self.folder = folder
        self._fd: int | None = fd

    @classmethod
    def acquire(cls, folder: Path) -> InstanceLock | None:
        """Blocco preso, oppure None se un'altra istanza lo tiene."""
        fd = os.open(folder / LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if not _lock(fd):
                os.close(fd)
                return None
        except BaseException:
            os.close(fd)
            raise
        _remove_orphan_temporaries(folder)
        return cls(folder, fd)

    def publish(self, url: str, port: int, version: str) -> None:
        info = {"url": url, "port": port, "pid": os.getpid(), "version": version}
        target = self.folder / INFO_FILE
        tmp = target.with_name(f".{INFO_FILE}.{os.getpid()}.tmp")
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()  # resto di un arresto brusco: O_EXCL lo vuole assente
        # 0600 fin dalla creazione (non dipende dalla umask): solo l'utente legge l'indirizzo.
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(tmp, flags, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(info, indent=2) + "\n")
            os.replace(tmp, target)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise

    def release(self) -> None:
        if self._fd is None:
            return
        with contextlib.suppress(OSError):
            (self.folder / INFO_FILE).unlink(missing_ok=True)
        _unlock(self._fd)
        os.close(self._fd)
        self._fd = None


_ORPHAN_TMP = re.compile(re.escape(f".{INFO_FILE}.") + r"\d+\.tmp")


def _remove_orphan_temporaries(folder: Path) -> None:
    """Toglie i `.instance.json.<pid>.tmp` lasciati da un processo morto tra la creazione e la
    sostituzione. Solo con il blocco preso: nessun'altra istanza sta scrivendo."""
    with contextlib.suppress(OSError):
        for entry in os.scandir(folder):
            if _ORPHAN_TMP.fullmatch(entry.name):
                with contextlib.suppress(OSError):
                    os.unlink(entry.path)


def _lock(fd: int) -> bool:
    if sys.platform == "win32":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    except OSError as err:  # alcuni filesystem di rete non supportano flock
        import errno

        if err.errno in (errno.EAGAIN, errno.EACCES):
            return False
        raise
    return True


def _unlock(fd: int) -> None:
    with contextlib.suppress(OSError):
        if sys.platform == "win32":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_UN)


def read_url(folder: Path) -> str | None:
    """Indirizzo scritto in instance.json, se valido."""
    try:
        info = json.loads((folder / INFO_FILE).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    url = info.get("url") if isinstance(info, dict) else None
    if not isinstance(url, str):
        return None
    m = _URL.fullmatch(url)
    if m is None or not 1 <= int(m.group(1)) <= 65535:
        return None
    return url


def answers(url: str, timeout: float = 2.0) -> bool:
    """Il server all'indirizzo `url` è Selecta e risponde? (Nessun proxy: è 127.0.0.1.)"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url + "api/health", timeout=timeout) as resp:
            body = json.loads(resp.read(4096))
    except (OSError, ValueError):
        return False
    return isinstance(body, dict) and body.get("status") == "ok" and "version" in body


def wait_running(folder: Path, timeout: float) -> str | None:
    """Indirizzo dell'istanza già attiva, aspettando fino a `timeout` s che finisca di partire."""
    end = time.monotonic() + timeout
    while True:
        url = read_url(folder)
        if url is not None and answers(url):
            return url
        if time.monotonic() >= end:
            return None
        time.sleep(0.5)
