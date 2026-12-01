"""Diagnosi della connessione ai provider (Fase 12): `selecta --check-connection [URL ...]`.

Nata dal difetto dei certificati sull'eseguibile Linux (providers/http.py): dice da dove
vengono le CA e, per ogni servizio, se la connessione HTTPS riesce o che tipo di errore dà
(rete, certificato, proxy, timeout). Nessuna chiave: è una GET senza intestazioni di
autenticazione, e qualsiasi risposta HTTP (anche 401 o 404) vuol dire «raggiungibile».

Senza URL prova i tre provider cloud. Con URL (solo http/https) prova quelli: il test di fumo
la usa con un finto server HTTPS locale e una CA di prova, senza rete vera.
Il risultato va sul terminale e nel file di log (solo schema, host e porta: mai percorsi).
"""

from __future__ import annotations

import logging
import urllib.parse
from collections.abc import Callable, Sequence

from .providers.http import TransportError, UrllibTransport, ca_source, ssl_context

log = logging.getLogger("selecta.netcheck")

DEFAULT_URLS = (
    "https://api.anthropic.com/",
    "https://api.openai.com/",
    "https://generativelanguage.googleapis.com/",
)
TIMEOUT = 15.0


def origin(url: str) -> str | None:
    """`schema://host:porta/` di un URL http(s), None se non è un indirizzo valido."""
    try:
        parts = urllib.parse.urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
        return None
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"{parts.scheme}://{host}" + (f":{port}" if port else "") + "/"


def certificates_line() -> str:
    source = ca_source()
    try:
        count = ssl_context().cert_store_stats().get("x509_ca", 0)
    except Exception as exc:  # contesto non creabile: lo si dice, senza fermarsi
        return f"{source.label}, error ({type(exc).__name__})"
    if source.label == "system folder" or (source.path and count == 0):
        return f"{source.label}, loaded on demand"
    return f"{source.label}, {count} CA certificates"


def check(
    urls: Sequence[str] = (),
    out: Callable[[str], None] = print,
    transport: UrllibTransport | None = None,
) -> bool:
    """Prova ogni indirizzo; True se tutti rispondono. Scrive il risultato con `out` e nel log."""
    source = ca_source()
    certs = certificates_line()
    out(f"Certificates: {certs}" + (f" ({source.path})" if source.path else ""))
    log.info("Connection check: certificates: %s", certs)
    transport = transport or UrllibTransport()
    all_ok = True
    for n, url in enumerate(urls or DEFAULT_URLS, start=1):
        target = origin(url)
        if target is None:
            # Mai ristampare l'indirizzo rifiutato: può contenere utente e password.
            out(f"argument {n} is not a valid http(s) address")
            all_ok = False
            continue
        try:
            resp = transport.request("GET", target, {}, None, TIMEOUT)
        except TransportError as err:
            result = f"{err.kind} ({err.cause or '-'})"
            all_ok = False
        else:
            result = f"ok (HTTP {resp.status})"
        out(f"{target}: {result}")
        log.info("Connection check: %s %s", target, result)
    return all_ok
