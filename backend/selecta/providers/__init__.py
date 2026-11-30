"""Provider di visione (Fase 6): interfaccia comune, provider cloud con chiave e Ollama."""

from __future__ import annotations

from ..config import MAX_KEY_LENGTH
from .base import ERROR_KINDS, Evaluation, ProviderError, VisionProvider
from .catalog import effective_model
from .cloud import CLOUD_CLASSES, AnthropicProvider, GeminiProvider, OpenAIProvider
from .http import Transport
from .ollama import OllamaProvider, OllamaUrlError, validate_ollama_url

__all__ = [
    "ERROR_KINDS",
    "AnthropicProvider",
    "Evaluation",
    "GeminiProvider",
    "OllamaProvider",
    "OllamaUrlError",
    "OpenAIProvider",
    "ProviderError",
    "VisionProvider",
    "detect_provider",
    "is_valid_key_format",
    "make_cloud_provider",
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
) -> VisionProvider:
    """Provider cloud. `workspace_id` vale solo per Anthropic (`anthropic-workspace-id`)."""
    cls = CLOUD_CLASSES[provider]
    model = effective_model(provider, model)
    if cls is AnthropicProvider:
        return cls(api_key, model, transport, workspace_id=workspace_id)
    return cls(api_key, model, transport)
