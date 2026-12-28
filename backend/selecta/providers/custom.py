"""Provider custom compatibili con OpenAI, Anthropic e Ollama.

L'endpoint salvato è un *origin* (`schema://host:porta`): il factory ricostruisce automaticamente
i path in base al tipo (`/v1/...` per i cloud, `/api/...` per Ollama). I vecchi valori con path
vengono normalizzati all'origin. Riutilizziamo i provider esistenti per il corpo delle richieste
e il parsing delle risposte, senza passare dal catalogo ufficiale.
"""

from __future__ import annotations

import hashlib
import math

from ..urls import ServiceUrlError, validate_custom_origin
from .base import ProviderError, VisionProvider
from .cloud import AnthropicProvider, OpenAIProvider
from .http import Transport, TransportError, UrllibTransport
from .ollama import OllamaProvider

CUSTOM_TYPES = ("openai", "anthropic", "ollama")
MAX_CUSTOM_MODEL_ID = 256
MODEL_LIST_TIMEOUT = 10.0
CUSTOM_EVALUATE_TIMEOUT = 600.0  # i modelli locali grandi possono impiegare più di 120 secondi


CustomUrlError = ServiceUrlError


def custom_paths(kind: str) -> tuple[str, str]:
    """Path `(modelli, inferenza)` ricostruiti dal tipo di API scelto."""
    if kind == "ollama":
        return "/api/tags", "/api/chat"
    if kind == "anthropic":
        return "/v1/models", "/v1/messages"
    if kind == "openai":
        return "/v1/models", "/v1/chat/completions"
    raise ProviderError("bad_request")


def _send(
    transport: Transport,
    method: str,
    url: str,
    headers: dict[str, str],
    body: dict | None,
    timeout: float,
):
    try:
        return transport.request(method, url, headers, body, timeout)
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


def _headers(api_key: str) -> dict[str, str]:
    # La chiave, se presente, viaggia solo in un'intestazione. Per Ollama la chiave facoltativa
    # è supportata dagli endpoint compatible che la richiedono; senza chiave nessun header.
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


def valid_custom_model(value: object) -> bool:
    """Model ID arbitrario ma seguro per JSON e per la configurazione."""
    if not isinstance(value, str) or not value or value != value.strip():
        return False
    if len(value) > MAX_CUSTOM_MODEL_ID:
        return False
    return all(ord(ch) >= 0x20 and ord(ch) != 0x7F for ch in value)


def _clean_models(values: object, *, ollama: bool) -> list[str]:
    if not isinstance(values, list):
        raise ProviderError("bad_response")
    out: set[str] = set()
    for item in values:
        value: object = None
        if isinstance(item, str):
            value = item
        elif isinstance(item, dict):
            if ollama:
                value = item.get("name") or item.get("model")
            else:
                value = item.get("id") or item.get("name") or item.get("model")
        if valid_custom_model(value):
            out.add(value)
    return sorted(out)


def list_models(
    endpoint: str,
    kind: str,
    api_key: str = "",
    transport: Transport | None = None,
) -> list[str]:
    """Restituisce i Model ID dichiarati dal servizio, ordinati e senza duplicati.

    Non esegue alcuna inferenza: il test della connessione è la richiesta di elenco modelli.
    Il corpo delle risposte non viene mai incluso negli errori.
    """
    base, local = validate_custom_origin(endpoint, allow_legacy_path=True)
    if kind not in CUSTOM_TYPES:
        raise ProviderError("bad_request")
    models_path, _ = custom_paths(kind)
    if transport is None:
        transport = UrllibTransport(use_proxy=not local)
    if kind == "ollama":
        resp = _send(
            transport, "GET", base + models_path, _headers(api_key), None, MODEL_LIST_TIMEOUT
        )
        if resp.status != 200 or not isinstance(resp.data, dict):
            raise ProviderError("unreachable" if local and resp.status >= 500 else "bad_response")
        return _clean_models(resp.data.get("models"), ollama=True)

    resp = _send(transport, "GET", base + models_path, _headers(api_key), None, MODEL_LIST_TIMEOUT)
    if resp.status != 200:
        raise ProviderError(VisionProvider._classify(resp.status, resp.data))
    if not isinstance(resp.data, dict):
        raise ProviderError("bad_response")
    values = resp.data.get("data")
    if not isinstance(values, list):
        values = resp.data.get("models")
    return _clean_models(values, ollama=False)


# Nome esplicito per i chiamanti che preferiscono evitare ambiguità con il catalogo.
list_custom_models = list_models


def custom_cache_namespace(endpoint: str, kind: str) -> str:
    """Namespace stabile per endpoint + tipo, senza chiave API né dati sensibili."""
    base, _ = validate_custom_origin(endpoint, allow_legacy_path=True)
    digest = hashlib.sha256(f"{kind}\0{base}".encode()).hexdigest()[:20]
    return f"custom:{kind}:{digest}"


def make_custom_provider(
    endpoint: str,
    kind: str,
    api_key: str,
    model: str,
    transport: Transport | None = None,
    *,
    input_price: float = 0.0,
    output_price: float = 0.0,
) -> VisionProvider:
    """Costruisce un provider con `name='custom'` e metadati dell'endpoint effettivo."""
    base, local = validate_custom_origin(endpoint, allow_legacy_path=True)
    if kind not in CUSTOM_TYPES:
        raise ProviderError("bad_request")
    _, inference_path = custom_paths(kind)
    if not valid_custom_model(model):
        raise ValueError("invalid custom model")
    if any(not (math.isfinite(v) and v >= 0) for v in (input_price, output_price)):
        raise ValueError("invalid custom prices")
    if transport is None:
        transport = UrllibTransport(use_proxy=not local)
    namespace = custom_cache_namespace(base, kind)
    if kind == "ollama":
        client: VisionProvider = OllamaProvider(
            base,
            model,
            transport,
            allow_path=True,
            api_key=api_key,
        )
    elif kind == "anthropic":
        client = AnthropicProvider(
            api_key,
            model,
            transport,
            workspace_id="",  # il frontend custom non espone il workspace ID
            endpoint=base + inference_path,
        )
    else:
        client = OpenAIProvider(
            api_key,
            model,
            transport,
            endpoint=base + inference_path,
        )
    client.name = "custom"
    client.cache_namespace = namespace
    client.local = local
    client.price_pair = (float(input_price), float(output_price))
    client.evaluate_timeout = CUSTOM_EVALUATE_TIMEOUT
    # Metadati utili ai test e alla diagnostica, senza esporre la chiave.
    client.custom_type = kind
    client.custom_endpoint = base
    return client


make_custom_api_provider = make_custom_provider
