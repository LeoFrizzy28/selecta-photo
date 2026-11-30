"""Modelli proposti nelle Impostazioni.

Dalla Fase 9 i prezzi non stanno più qui ma in `pricing.toml` (vedi `selecta.pricing`):
qui restano solo id e nomi dei modelli. Il modello predefinito di ogni provider si legge da
`[models]` di `config.toml`; se manca o non è nel catalogo vale il primo dell'elenco.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from ..pricing import load_pricing


@dataclass(frozen=True)
class ModelInfo:
    id: str  # identificativo dell'API
    label: str  # nome mostrato


CATALOG: dict[str, tuple[ModelInfo, ...]] = {
    "gemini": (
        ModelInfo("gemini-2.5-flash-lite", "Gemini 2.5 Flash-Lite"),
        ModelInfo("gemini-3.1-flash-lite", "Gemini 3.1 Flash-Lite"),
        ModelInfo("gemini-3-flash-preview", "Gemini 3 Flash (preview)"),
    ),
    "openai": (
        ModelInfo("gpt-6-luna", "GPT-6 Luna"),
        ModelInfo("gpt-6.1-sol", "GPT-6.1 Sol"),
    ),
    "anthropic": (
        ModelInfo("claude-haiku-5-5", "Claude Haiku 5.5"),
        ModelInfo("claude-sonnet-5-5", "Claude Sonnet 5.5"),
        ModelInfo("claude-opus-5-5", "Claude Opus 5.5"),
    ),
}

# Modelli con una data di spegnimento annunciata dal provider (la più vicina possibile).
# Non devono mai essere il modello predefinito (test_fase12); restano scegliibili fino ad allora.
# gemini-3.1-flash-lite: pagina ufficiale delle deprecazioni di Gemini (verificata il
# 28/11/2026), «Shutdown date May 7, 2027», sostituto consigliato gemini-3.5-flash-lite.
RETIRING: dict[str, str] = {"gemini-3.1-flash-lite": "2027-05-07"}

PROVIDER_LABELS = {"gemini": "Google Gemini", "openai": "OpenAI", "anthropic": "Anthropic"}

# Nome di un modello Ollama: lettere, cifre e . _ - : / (es. "llava:13b", "library/llava").
_OLLAMA_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$")


def default_model(provider: str, defaults: Mapping[str, str] | None = None) -> str:
    """Predefinito del provider: quello di `[models]` se è nel catalogo, altrimenti il primo."""
    chosen = (defaults or {}).get(provider, "")
    return chosen if is_known_model(provider, chosen) else CATALOG[provider][0].id


def is_known_model(provider: str, model: str) -> bool:
    return any(m.id == model for m in CATALOG.get(provider, ()))


def effective_model(provider: str, model: str, defaults: Mapping[str, str] | None = None) -> str:
    """Modello da usare: quello salvato se è nel catalogo, altrimenti il predefinito."""
    return model if is_known_model(provider, model) else default_model(provider, defaults)


def is_valid_ollama_model(model: str) -> bool:
    return bool(_OLLAMA_MODEL.match(model)) and ".." not in model


def catalog_payload(defaults: Mapping[str, str] | None = None) -> dict:
    """Catalogo con i prezzi di `pricing.toml` (`null` se un modello non ha prezzo)."""
    pricing = load_pricing()

    def item(pid: str, m: ModelInfo) -> dict:
        p = pricing.price(pid, m.id)
        return {
            "id": m.id,
            "label": m.label,
            "input_price": None if p is None else p.input,
            "output_price": None if p is None else p.output,
        }

    return {
        "prices_as_of": pricing.prices_as_of or None,
        "pricing_warning": bool(pricing.warnings),
        "providers": [
            {
                "id": pid,
                "label": PROVIDER_LABELS[pid],
                "default_model": default_model(pid, defaults),
                "models": [item(pid, m) for m in models],
            }
            for pid, models in CATALOG.items()
        ],
    }
