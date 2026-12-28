"""Interfaccia comune dei provider di visione (Fase 6).

`VisionProvider.evaluate(images, prompt)` invia anteprime JPEG già ridotte (mai gli
originali) e restituisce un `Evaluation` strutturato; `test_connection()` fa una richiesta
di prova di pochi token. Gli errori sono sempre `ProviderError` con un tipo fisso: il
messaggio non contiene mai la chiave, l'URL o il corpo della risposta del servizio.
"""

from __future__ import annotations

import base64
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from .http import HttpResponse, Transport, TransportError, UrllibTransport

# Tipi di errore che l'interfaccia sa spiegare (testi in frontend/src/texts.ts).
ERROR_KINDS = (
    "invalid_key",  # chiave rifiutata dal provider
    "quota",  # credito o quota esauriti
    "rate_limited",  # troppe richieste, riprovare più tardi
    "forbidden",  # chiave senza permessi, paese non supportato, progetto bloccato
    "model_not_found",  # modello inesistente o non disponibile per la chiave
    "network",  # rete assente, nome non risolto, connessione interrotta
    "certificate",  # certificato del servizio non verificabile (CA mancanti, rete filtrata)
    "proxy",  # proxy delle impostazioni non raggiungibile, non supportato o che rifiuta
    "timeout",  # il servizio non risponde in tempo
    "unreachable",  # servizio locale non raggiungibile (Ollama)
    "unavailable",  # servizio sovraccarico o errore interno del provider
    "redirect",  # il servizio ha risposto con un reindirizzamento (non seguito)
    "bad_request",  # richiesta rifiutata per altri motivi
    "bad_response",  # risposta non comprensibile
)

TEST_TIMEOUT = 20.0  # secondi: richiesta di prova
EVALUATE_TIMEOUT = 120.0  # secondi: valutazione di un lotto di anteprime
MAX_TEST_TOKENS = 16  # risposta massima della richiesta di prova

TEST_PROMPT = "Reply with the single word: ok"


class ProviderError(Exception):
    """Errore del provider. `str()` è solo il tipo: niente chiave, URL o corpo.
    `cause`: per gli errori di rete, il nome della classe dell'eccezione (solo per il log)."""

    def __init__(self, kind: str, cause: str = "") -> None:
        if kind not in ERROR_KINDS:
            kind = "bad_response"
        super().__init__(kind)
        self.kind = kind
        self.cause = cause


@dataclass(frozen=True)
class Evaluation:
    """Risultato di `evaluate`: testo della risposta, JSON se leggibile, token usati."""

    text: str
    data: object | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    raw_usage: dict = field(default_factory=dict, repr=False)
    # True se il provider dichiara la risposta tagliata per il limite di token in uscita
    # (Fase 7: il lotto si divide invece di ripetere la stessa richiesta).
    truncated: bool = False


def parse_json_text(text: str) -> object | None:
    """JSON della risposta, anche se racchiuso in un blocco ```json ... ```."""
    body = text.strip()
    if body.startswith("```"):
        body = body.strip("`")
        if body[:4].lower() == "json":
            body = body[4:]
    try:
        return json.loads(body)
    except ValueError:
        return None


def b64(image: bytes) -> str:
    return base64.b64encode(image).decode("ascii")


def as_int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def error_text(data: object) -> str:
    """Messaggio d'errore del provider, solo per classificarlo (mai mostrato né registrato)."""
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            parts = [err.get(k) for k in ("type", "code", "status", "message")]
            details = err.get("details")
            if isinstance(details, list):
                parts += [d.get("reason") for d in details if isinstance(d, dict)]
            return " ".join(str(p) for p in parts if isinstance(p, str)).lower()
        if isinstance(err, str):
            return err.lower()
    return ""


class VisionProvider(ABC):
    """Provider di visione. Le sottoclassi costruiscono richieste e leggono risposte."""

    name: str = ""

    def __init__(self, model: str, transport: Transport | None = None) -> None:
        self.model = model
        self.transport = transport or UrllibTransport()
        # Metadati usati da valutazione, cache, privacy e stime. I provider ufficiali mantengono
        # i valori predefiniti; il factory custom li sostituisce con quelli dell'endpoint reale.
        self.cache_namespace = ""
        self.local = self.name == "ollama"
        self.price_pair: tuple[float, float] | None = None

    @abstractmethod
    def evaluate(self, images: list[bytes], prompt: str) -> Evaluation:
        """Valuta le anteprime JPEG (già ridotte) con il prompt dato."""

    @abstractmethod
    def test_connection(self) -> None:
        """Richiesta di prova di pochi token. Solleva `ProviderError` se fallisce."""

    # --- utilità comuni ---

    def _send(
        self, method: str, url: str, headers: dict[str, str], body: dict | None, timeout: float
    ) -> HttpResponse:
        try:
            return self.transport.request(method, url, headers, body, timeout)
        except TransportError as err:
            kind = {
                "timeout": "timeout",
                "certificate": "certificate",
                "proxy": "proxy",
                "redirect": "redirect",
                "too_large": "bad_response",
                "invalid_url": "bad_request",
            }.get(err.kind, "network")
            raise ProviderError(kind, err.cause) from None

    @staticmethod
    def _classify(status: int, data: object) -> str:
        """Tipo di errore comune a partire dal codice HTTP (le sottoclassi lo affinano)."""
        if status == 401:
            return "invalid_key"
        if status == 402:
            return "quota"
        if status == 403:
            return "forbidden"
        if status == 404:
            return "model_not_found"
        if status == 408:
            return "timeout"
        if status == 429:
            return "rate_limited"
        if status >= 500:
            return "unavailable"
        return "bad_request"
