"""File di log nella cartella dati (Fase 12): `logs/selecta.log`.

Serve soprattutto all'eseguibile senza finestra (Windows, Selecta.app, avvio da selecta.desktop),
dove nessuno vede il terminale. Contiene:
- gli avvisi e gli errori di tutti i logger (uvicorn compreso), mai le richieste HTTP una per
  una (uvicorn.access: i parametri possono contenere percorsi);
- i messaggi informativi di Selecta (avvio, indirizzo, arresto).
Mai chiavi: il filtro dei segreti (logging_filter) vale anche qui. Mai percorsi delle foto:
ogni percorso assoluto (anche nei traceback) diventa «[PATH]». File a rotazione: 1 MB × 3.
"""

from __future__ import annotations

import logging
import logging.handlers
import re
from pathlib import Path

from .logging_filter import install_log_redaction

LOG_DIR = "logs"
LOG_FILE = "selecta.log"
MAX_BYTES = 1_000_000
BACKUPS = 3
PATH_REDACTED = "[PATH]"

_PATHS: list[re.Pattern[str]] = [
    # Testo tra virgolette che contiene un separatore: percorsi con spazi ('C:\\Foto\\a b.jpg'),
    # come li scrivono le eccezioni di Python.
    re.compile(r"""(['"])(?:(?!\1)[^\n])*[/\\](?:(?!\1)[^\n])*\1"""),
    # Ogni parola che contiene / o \ (POSIX, Windows, \\server, file://, ~/...), tranne gli
    # indirizzi http(s) senza percorso, anche seguiti da punteggiatura («…:8000/: opening»):
    # l'indirizzo del server locale non è sensibile e serve all'utente per aprirlo a mano.
    re.compile(r"(?<!\S)(?![(\[]?https?://[^\s/]+/?[:.,;)\]]*(?!\S))\S*[/\\]\S*"),
]


def redact_paths(text: str) -> str:
    def quoted(m: re.Match[str]) -> str:
        return f"{m.group(1)}{PATH_REDACTED}{m.group(1)}"

    return _PATHS[1].sub(PATH_REDACTED, _PATHS[0].sub(quoted, text))


class _Formatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact_paths(super().format(record))


class _Filter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "uvicorn.access":
            return False
        if record.levelno >= logging.WARNING:
            return True
        return record.name == "selecta" or record.name.startswith("selecta.")


_handler: logging.Handler | None = None


def install(folder: Path) -> logging.Handler | None:
    """Aggiunge il file di log alla radice dei logger; restituisce l'handler (per toglierlo)."""
    install_log_redaction()
    try:
        target = folder / LOG_DIR
        target.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            target / LOG_FILE, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8"
        )
    except OSError:
        return None  # senza file di log Selecta funziona lo stesso
    handler.setLevel(logging.INFO)
    handler.addFilter(_Filter())
    handler.setFormatter(_Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    global _handler
    _handler = handler
    logging.getLogger().addHandler(handler)
    selecta = logging.getLogger("selecta")
    if selecta.getEffectiveLevel() > logging.INFO:
        selecta.setLevel(logging.INFO)
    return handler


def attach_uvicorn() -> None:
    """uvicorn configura i suoi logger senza propagazione alla radice (e sostituisce i loro
    handler quando crea la Config): il file si aggiunge dopo, direttamente a «uvicorn»."""
    if _handler is not None:
        logging.getLogger("uvicorn").addHandler(_handler)


def remove(handler: logging.Handler | None) -> None:
    global _handler
    if handler is None:
        return
    logging.getLogger().removeHandler(handler)
    logging.getLogger("uvicorn").removeHandler(handler)
    if _handler is handler:
        _handler = None
    handler.close()
