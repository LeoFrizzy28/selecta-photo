"""Validazione degli indirizzi di servizi scelti dall'utente (Ollama).

Modulo senza dipendenze interne: lo usano sia `config.py` (per sapere se l'indirizzo salvato
è utilizzabile) sia `providers/ollama.py` (prima di ogni richiesta).
Regole: solo http/https; niente credenziali, query, frammenti o percorsi; niente caratteri
di controllo o spazi; porta valida. I messaggi d'errore non ripetono mai l'indirizzo.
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


def validate_service_url(value: str) -> tuple[str, bool]:
    """Indirizzo normalizzato (schema://host:porta) e se è locale (loopback)."""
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
    if parts.query or parts.fragment or parts.path not in ("", "/"):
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
    return f"{parts.scheme}://{netloc}", is_loopback_host(host)


def is_valid_service_url(value: str) -> bool:
    try:
        validate_service_url(value)
    except ServiceUrlError:
        return False
    return True
