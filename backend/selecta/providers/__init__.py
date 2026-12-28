"""Provider di visione (Fase 6): interfaccia comune, provider cloud con chiave e Ollama."""

from __future__ import annotations

from ..config import MAX_KEY_LENGTH
from ..urls import is_valid_custom_origin, validate_custom_origin, validate_custom_url
from .base import ERROR_KINDS, Evaluation, ProviderError, VisionProvider
from .catalog import effective_model
from .cloud import CLOUD_CLASSES, AnthropicProvider, GeminiProvider, OpenAIProvider
from .custom import (
    CustomUrlError,
    list_custom_models,
    make_custom_api_provider,
    make_custom_provider,
    valid_custom_model,
)
from .custom import list_models as list_custom_api_models
from .http import Transport
from .ollama import OllamaProvider, OllamaUrlError, validate_ollama_url

__all__ = [
    "ERROR_KINDS",
    "AnthropicProvider",
    "CustomUrlError",
    "Evaluation",
    "GeminiProvider",
    "OllamaProvider",
    "OllamaUrlError",
    "OpenAIProvider",
    "ProviderError",
    "VisionProvider",
    "detect_provider",
    "is_valid_key_format",
    "list_custom_api_models",
    "list_custom_models",
    "make_cloud_provider",
    "make_custom_api_provider",
    "make_custom_provider",
    "valid_custom_model",
    "is_valid_custom_origin",
    "validate_custom_origin",
    "validate_custom_url",
    "validate_ollama_url",
]

# Prefissi indicativi, verificati il 18/11/2026 (esito in docs/providers-and-keys.md). Ordine:
# `sk-ant-` va controllato prima di `sk-`. Se nessuno corrisponde l'interfaccia mostra il menu.
KEY_PREFIXES = (("sk-ant-", "anthropic"), ("AIza", "gemini"), ("sk-", "openai"))

MIN_KEY_LENGTH = 8


def detect_provider(key: str) -> str | None:
    for prefix, provider in KEY_PREFIXES:
        if key.startswith(prefix):
            return provider
    return None


def is_valid_key_format(key: str) -> bool:
    """Solo ASCII stampabile senza spazi (va in un'intestazione HTTP), lunghezza plausibile."""
    if not (MIN_KEY_LENGTH <= len(key) <= MAX_KEY_LENGTH):
        return False
    return all(0x21 <= ord(ch) <= 0x7E for ch in key)


def make_cloud_provider(
    provider: str,
    api_key: str,
    model: str,
    transport: Transport | None = None,
    workspace_id: str = "",
    endpoint: str | None = None,
) -> VisionProvider:
    """Provider cloud. `workspace_id` vale solo per Anthropic.

    `endpoint` è facoltativo e serve solo ai provider custom: con il valore predefinito il
    catalogo e gli URL ufficiali restano quelli storici.
    """
    cls = CLOUD_CLASSES[provider]
    model = model if endpoint is not None else effective_model(provider, model)
    if cls is AnthropicProvider:
        return cls(api_key, model, transport, workspace_id=workspace_id, endpoint=endpoint)
    if cls is OpenAIProvider:
        return cls(api_key, model, transport, endpoint=endpoint)
    if endpoint is not None:
        raise ValueError("endpoint override non supportato per questo provider")
    return cls(api_key, model, transport)
