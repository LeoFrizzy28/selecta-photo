"""Protezione CSRF per gli endpoint che scrivono o toccano il filesystem.

Il bind su 127.0.0.1 e il controllo dell'Host non bastano: un sito aperto nel browser può
inviare richieste al server locale. Il browser però dichiara sempre da dove arriva la
richiesta, quindi la rifiutiamo se non è same-origin.

Uso (riutilizzabile dalla Fase 3 in poi): `dependencies=[Depends(require_same_origin)]` su un
router o su un singolo endpoint. Gli endpoint innocui (es. `/api/health`) non la usano.
"""

from __future__ import annotations

import ipaddress

from fastapi import HTTPException, Request

# `same-origin`: pagina servita dal server stesso; `none`: azione diretta dell'utente
# (barra degli indirizzi, segnalibro). `same-site` e `cross-site` sono rifiutati.
ALLOWED_FETCH_SITES = {"same-origin", "none"}

# Nomi con cui il browser raggiunge il server locale (gli stessi ammessi da TrustedHostMiddleware).
LOOPBACK_NAMES = frozenset({"127.0.0.1", "localhost"})


def _is_ip_host(name: str) -> bool:
    try:
        ipaddress.ip_address(name.strip("[]"))
    except ValueError:
        return False
    return True


def expected_origin(request: Request) -> str | None:
    """Origin che una pagina servita da questo server dichiarerebbe, o None se non c'è.

    Fase 12: si costruisce dall'intestazione Host (nome già validato da TrustedHostMiddleware)
    e si accetta solo se la sua porta è quella su cui il server ascolta davvero
    (`scope["server"]`, dal socket della connessione), non quella di config.toml: così vale con
    --port, con la porta libera scelta all'avvio e dentro il container.
    """
    host = (request.headers.get("host") or "").strip().lower()
    name, sep, port = host.rpartition(":")
    # TrustedHostMiddleware ha già validato l'host: qui accettiamo anche gli IP locali
    # consentiti per l'avvio su 0.0.0.0, non nomi arbitrari.
    if not sep or (name not in LOOPBACK_NAMES and not _is_ip_host(name)):
        return None
    server = request.scope.get("server")
    if not server or len(server) < 2 or not isinstance(server[1], int):
        return None
    # Porta scritta esattamente come quella reale: solo cifre ASCII, senza zeri iniziali né
    # segni (`08000`, `+8000`, cifre non ASCII sono rifiutati), confronto tra stringhe.
    if port != str(server[1]):
        return None
    return f"http://{name}:{port}"


def require_same_origin(request: Request) -> None:
    """Dipendenza FastAPI: 403 per le richieste cross-site.

    1. Se c'è `Sec-Fetch-Site` decide solo quello (same-origin o none).
    2. Altrimenti, se c'è `Origin`, deve coincidere con `expected_origin` (stesso nome dell'Host
       validato, stessa porta su cui il server ascolta).
    3. Se mancano entrambe la richiesta non viene da un browser (curl, script locali):
       il CSRF è un attacco dei browser, che inviano sempre almeno uno dei due.
    """
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None:
        if fetch_site.strip().lower() not in ALLOWED_FETCH_SITES:
            raise HTTPException(status_code=403, detail="Cross-site request rejected")
        return
    origin = request.headers.get("origin")
    if origin is None:
        return
    expected = expected_origin(request)
    if expected is None or origin.strip().lower() != expected:
        raise HTTPException(status_code=403, detail="Cross-site request rejected")


def require_page_of_this_server(request: Request) -> None:
    """Dipendenza più stretta, per i comandi della pagina (heartbeat, Quit, Fase 12).

    Come `require_same_origin`, ma la richiesta deve DIMOSTRARE di venire da una pagina servita
    da questo server: `Sec-Fetch-Site: same-origin`, oppure (browser senza Sec-Fetch-Site)
    `Origin` uguale a `expected_origin`. Senza nessuna delle due la richiesta è rifiutata:
    così né un altro sito né una richiesta anonima possono chiudere il server o tenerlo vivo.
    Inoltre il corpo deve essere JSON: da un altro sito `application/json` richiede un
    preflight CORS, che questo server non autorizza mai.
    """
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None:
        if fetch_site.strip().lower() != "same-origin":
            raise HTTPException(status_code=403, detail="Cross-site request rejected")
    else:
        origin = request.headers.get("origin")
        expected = expected_origin(request)
        if origin is None or expected is None or origin.strip().lower() != expected:
            raise HTTPException(status_code=403, detail="Cross-site request rejected")
    if request.method == "POST":
        ctype = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            raise HTTPException(status_code=415, detail="JSON body required")
