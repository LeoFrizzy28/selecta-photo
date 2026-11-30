"""Trasporto HTTP minimo per i provider, con la sola libreria standard (`urllib`).

Perché non un SDK per provider né httpx: servono quattro chiamate JSON (una per provider);
quattro SDK porterebbero decine di dipendenze, log e ritentativi propri che non controlliamo
(e che potrebbero scrivere URL o intestazioni). `urllib` è già nella libreria standard e qui
basta: timeout su ogni chiamata, nessun reindirizzamento seguito, risposta letta con un limite.

Regole di sicurezza:
- nessuna eccezione della libreria esce da qui: diventa `TransportError` con un tipo fisso e
  un messaggio senza URL, intestazioni né corpo (né quindi la chiave);
- i reindirizzamenti non si seguono mai (un 3xx è un errore `redirect`);
- per gli indirizzi locali (Ollama) si possono ignorare i proxy di sistema.

Certificati (Fase 12, difetto trovato su Fedora con l'eseguibile della CI): il Python incluso
nell'eseguibile porta l'OpenSSL della macchina di build, che cerca le autorità di certificazione
dove le mette quella distribuzione (Ubuntu: /usr/lib/ssl). Su Fedora, openSUSE, Arch o macOS quei
percorsi non esistono: nessuna CA caricata, ogni HTTPS fallisce con «certificate verify
failed». `ssl_context()` usa i percorsi predefiniti di OpenSSL (e SSL_CERT_FILE / SSL_CERT_DIR)
quando esistono, altrimenti cerca il pacchetto di CA del sistema nei percorsi noti
(`CA_FILES`, `CA_DIRS`). Windows usa l'archivio certificati di sistema. Nessuna dipendenza nuova
(niente certifi: si usano le CA del sistema, comprese quelle aggiunte dall'utente o
dall'azienda).

Errori distinti (`TransportError.kind`): rete assente o nome non risolto, certificato non
valido, timeout, proxy, servizio spento, reindirizzamento, indirizzo non valido, risposta troppo
grande. `cause` è il solo nome della classe dell'eccezione (per il log: mai testo, intestazioni,
URL o chiavi).
"""

from __future__ import annotations

import functools
import http.client
import json
import os
import socket
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Protocol

MAX_RESPONSE_BYTES = 4 * 1024 * 1024  # una risposta di valutazione è di pochi KB


# Pacchetti di CA del sistema, nell'ordine in cui si cercano (come fa Go, crypto/x509).
CA_FILES = (
    "/etc/ssl/certs/ca-certificates.crt",  # Debian, Ubuntu, Gentoo, Arch (e Fedora, link)
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # Fedora, RHEL, CentOS
    "/etc/pki/tls/certs/ca-bundle.crt",  # Fedora e RHEL meno recenti
    "/etc/ssl/ca-bundle.pem",  # openSUSE
    "/var/lib/ca-certificates/ca-bundle.pem",  # openSUSE (percorso estratto)
    "/etc/pki/tls/cacert.pem",  # OpenELEC
    "/etc/ssl/cert.pem",  # macOS, Alpine, Arch, FreeBSD
)
CA_DIRS = ("/etc/ssl/certs", "/etc/pki/tls/certs")


class TransportError(Exception):
    """Errore di rete senza dettagli sensibili. `kind`: network, certificate, proxy, timeout,
    refused, redirect, invalid_url, too_large. `cause`: nome della classe dell'eccezione."""

    def __init__(self, kind: str, cause: str = "") -> None:
        super().__init__(kind)
        self.kind = kind
        self.cause = cause


@dataclass(frozen=True)
class CaSource:
    """Da dove vengono le CA: `label` per log e diagnosi, `path` solo per --check-connection."""

    label: str  # "OpenSSL default", "system store", "system file", "system folder", "none"
    path: str | None = None


def ca_source() -> CaSource:
    if sys.platform == "win32":
        return CaSource("system store")  # load_default_certs legge l'archivio di Windows
    paths = ssl.get_default_verify_paths()  # tiene conto di SSL_CERT_FILE e SSL_CERT_DIR
    # cafile/capath sono None se il percorso non esiste; una cartella vuota non serve.
    if paths.cafile or (paths.capath and _has_files(paths.capath)):
        return CaSource("OpenSSL default", paths.cafile or paths.capath)
    for path in CA_FILES:
        if os.path.isfile(path):
            return CaSource("system file", path)
    for path in CA_DIRS:
        if _has_files(path):
            return CaSource("system folder", path)
    return CaSource("none")


def _has_files(folder: str) -> bool:
    try:
        with os.scandir(folder) as it:
            return any(True for _ in it)
    except OSError:
        return False


@functools.cache
def ssl_context() -> ssl.SSLContext:
    """Contesto TLS con verifica del certificato e del nome, CA del sistema (vedi sopra)."""
    source = ca_source()
    try:
        if source.label == "system file":
            return ssl.create_default_context(cafile=source.path)
        if source.label == "system folder":
            return ssl.create_default_context(capath=source.path)
    except (OSError, ssl.SSLError):  # file illeggibile o rovinato: si prova con i predefiniti
        pass
    return ssl.create_default_context()  # predefiniti di OpenSSL o archivio di Windows


def _proxy_for(url: str) -> str | None:
    """Proxy che urllib userebbe per `url` (variabili *_PROXY o impostazioni di sistema)."""
    parts = urllib.parse.urlsplit(url)
    proxy = urllib.request.getproxies().get(parts.scheme)
    if not proxy or not parts.hostname:
        return None
    try:
        if urllib.request.proxy_bypass(parts.hostname):
            return None
    except Exception:  # impostazioni di sistema illeggibili: si considera il proxy attivo
        pass
    return proxy


def _proxy_supported(proxy: str) -> bool:
    """urllib parla solo con proxy HTTP(S): socks5://… (ALL_PROXY dei client SOCKS) no."""
    scheme = proxy.split("://", 1)[0].lower() if "://" in proxy else "http"
    return scheme in ("http", "https")


def _classify(exc: BaseException) -> str:
    """Tipo d'errore di un'eccezione di rete (senza proxy di mezzo)."""
    if isinstance(exc, TimeoutError | socket.timeout):
        return "timeout"
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "certificate"
    if isinstance(exc, ConnectionRefusedError):
        return "refused"
    return "network"  # DNS (gaierror), rete assente, connessione chiusa, altri errori TLS


@dataclass(frozen=True)
class HttpResponse:
    status: int
    data: object | None  # JSON decodificato, None se il corpo non è JSON


class Transport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: dict | None,
        timeout: float,
    ) -> HttpResponse: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None  # urllib allora solleva HTTPError con il codice 3xx


def _read_limited(fp) -> bytes:
    data = fp.read(MAX_RESPONSE_BYTES + 1)
    if len(data) > MAX_RESPONSE_BYTES:
        raise TransportError("too_large")
    return data


def _decode(raw: bytes) -> object | None:
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


class UrllibTransport:
    """Trasporto reale. `use_proxy=False` ignora i proxy di sistema (servizi locali)."""

    def __init__(self, use_proxy: bool = True, context: ssl.SSLContext | None = None) -> None:
        self._use_proxy = use_proxy
        self._context = context
        self._opener: urllib.request.OpenerDirector | None = None

    def _get_opener(self) -> urllib.request.OpenerDirector:
        # Il contesto TLS si crea alla prima richiesta (legge le CA dal disco), non all'avvio.
        if self._opener is None:
            handlers: list = [
                _NoRedirect(),
                urllib.request.HTTPSHandler(context=self._context or ssl_context()),
            ]
            if not self._use_proxy:
                handlers.append(urllib.request.ProxyHandler({}))
            self._opener = urllib.request.build_opener(*handlers)
        return self._opener

    def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: dict | None,
        timeout: float,
    ) -> HttpResponse:
        payload = None if body is None else json.dumps(body).encode("utf-8")
        all_headers = {"Accept": "application/json", **headers}
        if payload is not None:
            all_headers["Content-Type"] = "application/json"
        proxy = _proxy_for(url) if self._use_proxy else None
        if proxy is not None and not _proxy_supported(proxy):
            raise TransportError("proxy", "UnsupportedProxyScheme")
        try:
            req = urllib.request.Request(url, data=payload, headers=all_headers, method=method)
            with self._get_opener().open(req, timeout=timeout) as resp:
                return HttpResponse(resp.status, _decode(_read_limited(resp)))
        except TransportError:
            raise
        except urllib.error.HTTPError as err:
            # L'eccezione porta con sé URL e intestazioni: si legge solo codice e corpo.
            try:
                status = err.code
                if 300 <= status < 400:
                    raise TransportError("redirect") from None
                raw = _read_limited(err) if err.fp is not None else b""
            finally:
                err.close()
            return HttpResponse(status, _decode(raw))
        except (ValueError, http.client.InvalidURL, UnicodeError) as err:
            raise TransportError("invalid_url", type(err).__name__) from None
        except (urllib.error.URLError, OSError, http.client.HTTPException) as err:
            # URLError avvolge l'eccezione vera in `reason` (a volte una stringa).
            reason = err.reason if isinstance(err, urllib.error.URLError) else err
            exc = reason if isinstance(reason, BaseException) else err
            kind = _classify(exc)
            # Con un proxy di mezzo, un errore di connessione è (quasi sempre) del proxy:
            # proxy spento, nome sbagliato, autenticazione richiesta (407), tunnel rifiutato.
            # Timeout e certificato restano tali (il tunnel era aperto).
            if proxy is not None and kind in ("network", "refused"):
                kind = "proxy"
            raise TransportError(kind, type(exc).__name__) from None
