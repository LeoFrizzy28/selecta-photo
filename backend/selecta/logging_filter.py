"""Filtro dei log: oscura qualsiasi valore simile a una chiave API.

Si installa con `install_log_redaction()`: avvolge la fabbrica dei `LogRecord`, quindi vale
per ogni logger (anche uvicorn e librerie di terzi) e per ogni handler, compresi i traceback.
"""

from __future__ import annotations

import logging
import re
import threading

REDACTED = "[REDACTED]"

# Valori esatti registrati a runtime. `_pinned`: la chiave salvata, mai dimenticata.
# `_recent`: chiavi ricevute e non (ancora) salvate, solo le ultime MAX_SECRETS: così una serie
# di richieste con chiavi diverse o enormi non fa crescere la memoria senza limite.
MAX_SECRETS = 32
MAX_SECRET_LENGTH = 4096  # una chiave vera è molto più corta; oltre non viene mai usata
_pinned: set[str] = set()
_recent: dict[str, None] = {}  # ordinato per inserimento (FIFO)
_known_secrets: frozenset[str] = frozenset()  # unione dei due, sostituita in blocco
_lock = threading.Lock()


_PATTERNS: list[re.Pattern[str]] = [
    # Intestazioni e coppie nome=valore tipiche (api_key = "...", Authorization: Bearer ...).
    re.compile(
        r"""(?ix)
        (\b(?:api[_-]?key|x-api-key|x-goog-api-key|secret|token|password|authorization)
        ["']?\s*[:=]\s*["']?)
        (?:bearer\s+)?[^\s"',;&]+
        """
    ),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    # Parametri di query (Gemini usa ?key=...).
    re.compile(r"(?i)([?&](?:key|api_key|apikey|access_token)=)[^&\s\"']+"),
    # Prefissi noti: sk-..., sk-ant-..., AIza..., gsk_..., xai-...
    re.compile(r"\b(?:sk|gsk|xai|pk)[-_][A-Za-z0-9_-]{8,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    # Token lunghi generici con lettere e cifre, presi come parola intera. Esclusi:
    # - esadecimali puri e UUID (hash, identificativi);
    # - parti di percorsi e nomi di file: preceduti da / \ . oppure seguiti da / \ o da
    #   un'estensione (.jpg), così i nomi lunghi delle foto restano leggibili nei log.
    re.compile(
        r"(?<![A-Za-z0-9_\-./\\])"
        r"(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])"
        r"(?![0-9a-fA-F-]+(?![A-Za-z0-9_-]))"
        r"[A-Za-z0-9_-]{32,}(?![A-Za-z0-9_-])(?![./\\][A-Za-z0-9_])"
    ),
]


def register_secret(value: str, pinned: bool = False) -> None:
    """Registra un valore da oscurare. Ignora stringhe troppo corte o troppo lunghe.

    `pinned=True` per la chiave salvata in config.toml: resta finché il processo vive.
    """
    if not value or len(value) < 4 or len(value) > MAX_SECRET_LENGTH:
        return
    global _known_secrets
    with _lock:
        if pinned:
            _pinned.add(value)
            _recent.pop(value, None)
        elif value not in _pinned:
            _recent.pop(value, None)
            _recent[value] = None
            while len(_recent) > MAX_SECRETS:
                del _recent[next(iter(_recent))]
        # Sostituzione atomica: `redact` in un altro thread vede il vecchio o il nuovo insieme.
        _known_secrets = frozenset(_pinned) | frozenset(_recent)


def clear_secrets() -> None:
    global _known_secrets
    with _lock:
        _pinned.clear()
        _recent.clear()
        _known_secrets = frozenset()


def redact(text: str) -> str:
    # Prima i valori noti, più lunghi per primi, così nessun frammento resta visibile.
    for secret in sorted(_known_secrets, key=len, reverse=True):
        text = text.replace(secret, REDACTED)
    for pattern in _PATTERNS:
        if pattern.groups:
            text = pattern.sub(lambda m: (m.group(1) if m.lastindex else "") + REDACTED, text)
        else:
            text = pattern.sub(REDACTED, text)
    return text


_installed = False
_subclasses: dict[type, type] = {}


def _redacting_class(base: type[logging.LogRecord]) -> type[logging.LogRecord]:
    """Sottoclasse del record il cui `getMessage()` restituisce il testo già oscurato.

    `msg`, `args` e gli extra (es. `color_message` di uvicorn) restano intatti: i formatter
    che li rileggono, come quelli di uvicorn, continuano a formattare correttamente. L'oscuramento
    avviene sul testo finale, quindi vale anche per i segreti passati come argomenti.
    """
    if base not in _subclasses:

        class RedactingRecord(base):  # type: ignore[misc, valid-type]
            def getMessage(self) -> str:
                return redact(super().getMessage())

        _subclasses[base] = RedactingRecord
    return _subclasses[base]


def install_log_redaction() -> None:
    """Installa la fabbrica di record che oscura messaggio e traceback (idempotente)."""
    global _installed
    if _installed:
        return
    previous = logging.getLogRecordFactory()

    def factory(*args, **kwargs) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        record.__class__ = _redacting_class(type(record))
        try:
            # Alcuni formatter (AccessFormatter di uvicorn) leggono gli argomenti direttamente.
            if isinstance(record.args, tuple):
                record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact(v) if isinstance(v, str) else v for k, v in record.args.items()
                }
            if record.exc_info and record.exc_info[0] is not None:
                text = logging.Formatter().formatException(record.exc_info)
                record.exc_text = redact(text)
            if record.stack_info:
                record.stack_info = redact(record.stack_info)
        except Exception:  # un filtro non deve mai far fallire il logging
            record.exc_text = REDACTED
        return record

    logging.setLogRecordFactory(factory)
    _installed = True
