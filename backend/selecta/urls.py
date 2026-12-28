"""Validazione degli indirizzi di servizi scelti dall'utente.

Il validatore storico di Ollama ammette soltanto `schema://host:porta`; il provider custom usa
lo stesso formato origin e ricostruisce i path in base al tipo. I vecchi path custom sono letti
solo per normalizzare configurazioni legacy. In tutti i casi: solo HTTP/HTTPS, niente credenziali,
query, frammenti o caratteri di controllo. I messaggi d'errore non ripetono mai l'indirizzo.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

MAX_URL_LENGTH = 2048


class ServiceUrlError(ValueError):
    """Indirizzo non accettabile (il messaggio non ripete l'indirizzo)."""


def is_loopback_host(host: str) -> bool:
    h = host.lower()
    if h in ("localhost", "localhost.") or h.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _validate_url(value: str, *, allow_path: bool) -> tuple[str, bool]:
    url = value.strip()
    if not url or len(url) > MAX_URL_LENGTH:
        raise ServiceUrlError("invalid address")
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in url):
        raise ServiceUrlError("invalid address")
    try:
        parts = urlsplit(url)
        port = parts.port  # ValueError se la porta non è valida
    except ValueError:
        raise ServiceUrlError("invalid address") from None
    if parts.scheme not in ("http", "https"):
        raise ServiceUrlError("invalid address")
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise ServiceUrlError("credentials not allowed")
    # Anche una query o un frammento vuoti sono vietati: l'endpoint è una base URL, non un URL
    # con parametri di collegamento.
    if parts.query or parts.fragment or "?" in url or "#" in url:
        raise ServiceUrlError("invalid address")
    if not allow_path and parts.path not in ("", "/"):
        raise ServiceUrlError("invalid address")
    host = parts.hostname
    if not host:
        raise ServiceUrlError("invalid address")
    if ":" in host:  # IPv6
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            raise ServiceUrlError("invalid address") from None
        shown = f"[{host}]"
    else:
        shown = host
    if not all(ch.isalnum() or ch in ".-_" for ch in host.replace(":", "")):
        raise ServiceUrlError("invalid address")
    netloc = f"{shown}:{port}" if port is not None else shown
    path = parts.path.rstrip("/") if allow_path else ""
    return f"{parts.scheme}://{netloc}{path}", is_loopback_host(host)


def validate_service_url(value: str) -> tuple[str, bool]:
    """Indirizzo Ollama storico normalizzato e se è locale (loopback)."""
    return _validate_url(value, allow_path=False)


def validate_custom_url(value: str) -> tuple[str, bool]:
    """Base URL custom normalizzato, senza slash finale, e se è locale.

    È ancora supportato per leggere configurazioni legacy con path; i nuovi endpoint sono origin.
    """
    return _validate_url(value, allow_path=True)


def validate_custom_origin(value: str, *, allow_legacy_path: bool = False) -> tuple[str, bool]:
    """Origin custom `schema://host:porta`, senza path, query o frammento.

    Con `allow_legacy_path=True` i vecchi valori salvati con `/v1` o `/api` vengono normalizzati
    all'origin: i path vengono poi ricostruiti automaticamente dal tipo di API.
    """
    if not allow_legacy_path:
        return validate_service_url(value)
    normalized, local = validate_custom_url(value)
    parts = urlsplit(normalized)
    return f"{parts.scheme}://{parts.netloc}", local


# Nomi alternativi utili ai chiamanti: tutti hanno la stessa semantica.
validate_base_url = validate_custom_url
CustomUrlError = ServiceUrlError


def is_valid_service_url(value: str) -> bool:
    try:
        validate_service_url(value)
    except ServiceUrlError:
        return False
    return True


def is_valid_custom_url(value: str) -> bool:
    try:
        validate_custom_url(value)
    except ServiceUrlError:
        return False
    return True


def is_valid_custom_origin(value: str, *, allow_legacy_path: bool = False) -> bool:
    try:
        validate_custom_origin(value, allow_legacy_path=allow_legacy_path)
    except ServiceUrlError:
        return False
    return True
