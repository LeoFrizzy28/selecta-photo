"""Endpoint della configurazione dei provider (Fase 6): stato, prova della chiave, Ollama,
impostazioni.

Regole di sicurezza:
- la chiave non esce mai: nessuna risposta, log o messaggio d'errore la contiene;
- una chiave ricevuta si registra nel filtro dei log *prima* di usarla, anche se poi la
  prova fallisce;
- `config.toml` si scrive (in modo atomico, 0600) solo dopo una prova riuscita: se la prova
  fallisce il file resta identico byte per byte;
- ogni endpoint richiede `require_same_origin` (403 per le richieste cross-site).
"""

from __future__ import annotations

import logging
import math

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from .config import (
    CLOUD_PROVIDERS,
    CONFIG_LOCK,
    CUSTOM_TYPES,
    DEFAULT_OLLAMA_URL,
    MAX_BATCH_SIZE,
    MAX_KEY_LENGTH,
    PROVIDERS,
    WORKSPACE_ID,
    Config,
    ConfigError,
    CustomAPIConfig,
    data_dir,
    load_config,
    save_config,
)
from .logging_filter import MAX_SECRET_LENGTH, register_secret
from .providers import (
    OllamaProvider,
    OllamaUrlError,
    ProviderError,
    detect_provider,
    is_valid_key_format,
    list_custom_models,
    make_cloud_provider,
    valid_custom_model,
    validate_ollama_url,
)
from .providers.catalog import (
    catalog_payload,
    effective_model,
    is_known_model,
    is_valid_ollama_model,
)
from .security import require_same_origin
from .urls import ServiceUrlError, is_valid_service_url, validate_custom_origin

log = logging.getLogger("selecta.settings")

router = APIRouter(prefix="/api", dependencies=[Depends(require_same_origin)])

# Una sola scrittura di config.toml alla volta (rilettura, modifica, scrittura atomica): il
# blocco è condiviso con gli altri moduli che scrivono config.toml (`config.CONFIG_LOCK`).
_config_lock = CONFIG_LOCK

# Errori dovuti alla chiave o alla richiesta (400) e errori del servizio o della rete (502).
_CLIENT_ERRORS = {
    "invalid_key",
    "invalid_workspace_id",
    "quota",
    "rate_limited",
    "forbidden",
    "model_not_found",
    "bad_request",
    # controlli locali, prima di contattare il provider
    "invalid_format",
    "unknown_provider",
    "invalid_model",
    "no_key",
    "invalid_price",
    "invalid_type",
    "custom_not_configured",
    "remote_not_confirmed",
}


def _fail(kind: str, status: int | None = None, **extra) -> HTTPException:
    code = status or (400 if kind in _CLIENT_ERRORS else 502)
    return HTTPException(status_code=code, detail={"error": kind, **extra})


def _transport(request: Request):
    """Trasporto HTTP dei provider: quello reale, oppure quello simulato dei test."""
    return getattr(request.app.state, "provider_transport", None)


def _fresh_config() -> Config:
    """Rilegge config.toml (eventuali modifiche a mano non vanno perse)."""
    try:
        return load_config()
    except ConfigError:
        raise _fail("config_invalid", 409) from None


def _ollama_url_status(url: str) -> tuple[str, bool, bool]:
    """(indirizzo da mostrare, locale, non valido). Un indirizzo non valido scritto a mano
    (es. con credenziali) non viene mai restituito: si mostra il predefinito e lo si segnala."""
    try:
        normalized, local = validate_ollama_url(url)
    except OllamaUrlError:
        return DEFAULT_OLLAMA_URL, True, True
    return normalized, local, False


def _custom_status(cfg: Config) -> dict:
    """Stato custom senza mai restituire la chiave o un URL con credenziali."""
    c = cfg.custom
    legacy = not cfg.custom_section_present
    if legacy and cfg.ollama.model:
        # Precompilazione non distruttiva: i valori legacy restano in `[ollama]` finché non
        # viene fatto un salvataggio custom valido.
        endpoint, kind, model = cfg.ollama.url, "ollama", cfg.ollama.model or None
    else:
        endpoint = c.endpoint or (DEFAULT_OLLAMA_URL if not cfg.custom_section_present else "")
        kind = c.type if c.type in CUSTOM_TYPES else "ollama"
        model = c.model or None
    try:
        normalized, local = validate_custom_origin(endpoint, allow_legacy_path=True)
    except ServiceUrlError:
        return {
            "endpoint": "",
            "type": kind,
            "model": model,
            "input_price": c.input_price,
            "output_price": c.output_price,
            "configured": False,
            "api_key_saved": bool(c.api_key),
            "local": True,
            "url_invalid": True,
        }
    return {
        "endpoint": normalized,
        "type": kind,
        "model": model,
        "input_price": c.input_price,
        "output_price": c.output_price,
        "configured": cfg.custom_configured if not legacy else False,
        "api_key_saved": bool(c.api_key),
        "local": local,
        "url_invalid": False,
    }


def status_payload(cfg: Config) -> dict:
    """Stato della configurazione: mai la chiave, solo se c'è e di quale provider è."""
    owner = cfg.key_owner
    url, local, url_invalid = _ollama_url_status(cfg.ollama.url)
    model = (
        (cfg.custom.model or None)
        if cfg.provider.name == "custom"
        else (effective_model(owner, cfg.provider.model, cfg.models.as_dict()) if owner else None)
    )
    return {
        "configured": cfg.configured,
        "active_provider": cfg.provider.name,
        "key_saved": cfg.key_saved,
        "key_provider": owner or None,
        # Fase 12: ID del workspace Anthropic (non è la chiave; mai nei log).
        "anthropic_workspace_id": cfg.provider.anthropic_workspace_id or None,
        "model": model,
        "ollama": {
            "url": url,
            "local": local,
            "url_invalid": url_invalid,
            "model": cfg.ollama.model or None,
            "configured": bool(cfg.ollama.model) and not url_invalid,
        },
        "custom": _custom_status(cfg),
        "batch_size": cfg.analysis.batch_size,
        "max_batch_size": MAX_BATCH_SIZE,
        "cache_dir": str(data_dir()),
    }


@router.get("/config/status")
def config_status(request: Request) -> dict:
    return status_payload(request.app.state.config)


@router.get("/providers")
def providers(request: Request) -> dict:
    """Catalogo dei modelli cloud con i prezzi per milione di token (da `pricing.toml`)."""
    return catalog_payload(request.app.state.config.models.as_dict())


class KeyTestBody(BaseModel):
    """`key` assente: prova la chiave già salvata. `provider`: scelta dal menu di riserva."""

    model_config = ConfigDict(extra="forbid")
    # Oltre questa lunghezza la chiave non viene né usata né registrata nel filtro dei log
    # (422 dalla validazione): evita di trattenere in memoria valori enormi.
    key: str | None = Field(default=None, max_length=MAX_SECRET_LENGTH)
    provider: str | None = None
    model: str | None = None
    # Solo Anthropic: None = quello salvato, "" = nessuno (chiave legata a un workspace).
    workspace_id: str | None = Field(default=None, max_length=128)


def _workspace(value: str) -> str:
    value = value.strip()
    if value and not WORKSPACE_ID.fullmatch(value):
        raise _fail("invalid_workspace_id")
    register_secret(value, pinned=True)  # mai nei log
    return value


@router.post("/key/test")
def test_key(body: KeyTestBody, request: Request) -> dict:
    new_key = body.key
    if new_key is not None:
        # Prima di tutto: da qui in poi il filtro dei log oscura la chiave, anche se è
        # malformata o se la prova fallisce.
        register_secret(new_key)
        new_key = new_key.strip()
        register_secret(new_key)
        if not is_valid_key_format(new_key):
            raise _fail("invalid_format")

    cfg: Config = request.app.state.config
    if new_key is None:
        if not cfg.key_saved:
            raise _fail("no_key")
        key, saved_owner = cfg.provider.api_key, cfg.key_owner
        if body.provider not in (None, saved_owner):
            raise _fail("unknown_provider")
        provider = saved_owner
    else:
        key = new_key
        provider = body.provider or detect_provider(key)
    if provider not in CLOUD_PROVIDERS:
        raise _fail("unknown_provider")

    if body.model is not None:
        if not is_known_model(provider, body.model):
            raise _fail("invalid_model")
        model = body.model
    elif cfg.key_owner == provider:
        model = effective_model(provider, cfg.provider.model, cfg.models.as_dict())
    else:
        model = effective_model(provider, "", cfg.models.as_dict())

    if body.workspace_id is not None:
        workspace = _workspace(body.workspace_id) if provider == "anthropic" else ""
    else:
        workspace = cfg.provider.anthropic_workspace_id if provider == "anthropic" else ""
    client = make_cloud_provider(provider, key, model, _transport(request), workspace_id=workspace)
    try:
        client.test_connection()
    except ProviderError as err:
        # Solo il tipo e, per la rete, la classe dell'eccezione: mai chiave, URL o risposta.
        log.info(
            "API key test failed: provider=%s error=%s cause=%s",
            provider,
            err.kind,
            err.cause or "-",
        )
        raise _fail(err.kind) from None

    if new_key is not None or body.model is not None or body.workspace_id is not None:
        with _config_lock:
            fresh = _fresh_config()
            fresh.provider.api_key = key
            fresh.provider.key_provider = provider
            fresh.provider.model = model
            fresh.provider.name = provider  # la chiave appena provata diventa il provider attivo
            if provider == "anthropic" and body.workspace_id is not None:
                fresh.provider.anthropic_workspace_id = workspace
            save_config(fresh)
            register_secret(key, pinned=True)  # ora è la chiave salvata: mai dimenticarla
            request.app.state.config = fresh
    log.info("API key test passed: provider=%s", provider)
    return {"ok": True, "provider": provider, "model": model}


@router.delete("/key")
def remove_key(request: Request) -> dict:
    """«Remove key»: toglie la chiave da config.toml (il resto resta com'è)."""
    with _config_lock:
        cfg = _fresh_config()
        cfg.provider.api_key = ""
        cfg.provider.key_provider = ""
        ollama_ready = bool(cfg.ollama.model) and is_valid_service_url(cfg.ollama.url)
        if cfg.provider.name == "custom" and cfg.custom_configured:
            pass  # la chiave ufficiale rimossa non disattiva il provider custom attivo
        elif cfg.provider.name != "ollama" and ollama_ready:
            # Se Ollama è pronto diventa il provider attivo: così l'app resta configurata e
            # la finestra di benvenuto non ricompare a ogni avvio.
            cfg.provider.name = "ollama"
        save_config(cfg)
        request.app.state.config = cfg
    log.info("API key removed")
    return status_payload(cfg)


class OllamaTestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str
    model: str
    # Un indirizzo fuori dal PC va confermato esplicitamente: le anteprime viaggerebbero in rete.
    allow_remote: StrictBool = False


@router.post("/ollama/test")
def test_ollama(body: OllamaTestBody, request: Request) -> dict:
    """Il servizio risponde e il modello esiste. Nessuna chiave. Salva solo se riesce."""
    try:
        url, local = validate_ollama_url(body.url)
    except OllamaUrlError:
        raise _fail("invalid_url", 400) from None
    model = body.model.strip()
    if not is_valid_ollama_model(model):
        raise _fail("invalid_model", 400, local=local)
    if not local and not body.allow_remote:
        raise _fail("remote_not_confirmed", 400, local=False)

    client = OllamaProvider(url, model, _transport(request))
    try:
        info = client.test_connection()
    except ProviderError as err:
        log.info("Ollama test failed: error=%s cause=%s", err.kind, err.cause or "-")
        kind = err.kind
        if kind not in ("model_not_found", "redirect"):
            kind = "unreachable" if kind != "bad_response" else "bad_response"
        raise _fail(kind, 502 if kind != "model_not_found" else 400, local=local) from None

    with _config_lock:
        fresh = _fresh_config()
        fresh.ollama.url = url
        fresh.ollama.model = model
        fresh.provider.name = "ollama"  # il modello appena provato diventa il provider attivo
        save_config(fresh)
        request.app.state.config = fresh
    log.info("Ollama test passed")
    return {"ok": True, "url": url, "model": model, "local": local, "vision": info.get("vision")}


class CustomTestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    endpoint: str
    type: str
    # None/omesso: usa la chiave custom salvata; stringa vuota: elimina esplicitamente la chiave.
    api_key: str | None = Field(default=None, max_length=MAX_SECRET_LENGTH)
    allow_remote: StrictBool = False


class CustomSaveBody(CustomTestBody):
    model: str
    # object: la validazione numerica è fatta qui per rifiutare NaN, infinito e booleani.
    input_price: object = None
    output_price: object = None


def _custom_key(body: CustomTestBody, cfg: Config) -> str:
    if body.api_key is None:
        key = cfg.custom.api_key
        register_secret(key, pinned=True)
    else:
        # Registra anche una chiave malformata prima di qualsiasi uso o di un errore.
        register_secret(body.api_key)
        key = body.api_key.strip()
        register_secret(key)
    if key and (
        len(key) > MAX_KEY_LENGTH or any(not (0x21 <= ord(ch) <= 0x7E) for ch in key)
    ):
        raise _fail("invalid_format")
    return key


def _custom_connection(
    body: CustomTestBody, request: Request
) -> tuple[str, str, str, bool, list[str]]:
    if body.type not in CUSTOM_TYPES:
        raise _fail("invalid_type", 400)
    try:
        endpoint, local = validate_custom_origin(body.endpoint)
    except ServiceUrlError:
        raise _fail("invalid_url", 400) from None
    key = _custom_key(body, request.app.state.config)
    if not local and not body.allow_remote:
        raise _fail("remote_not_confirmed", 400, local=False)
    try:
        models = list_custom_models(endpoint, body.type, key, _transport(request))
    except ProviderError as err:
        error_kind = err.kind
        if local and error_kind in ("network", "timeout", "refused"):
            error_kind = "unreachable"
        log.info(
            "Custom API test failed: type=%s error=%s cause=%s",
            body.type,
            error_kind,
            err.cause or "-",
        )
        raise _fail(error_kind, 400 if error_kind in _CLIENT_ERRORS else 502, local=local) from None
    return endpoint, body.type, key, local, models


def _custom_price(value: object) -> float:
    if value is None:
        return 0.0
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return 0.0
        try:
            number = float(value)
        except (ValueError, OverflowError):
            raise _fail("invalid_price", 400) from None
    elif isinstance(value, bool) or not isinstance(value, int | float):
        raise _fail("invalid_price", 400)
    else:
        try:
            number = float(value)
        except (ValueError, OverflowError):
            raise _fail("invalid_price", 400) from None
    if not math.isfinite(number) or number < 0:
        raise _fail("invalid_price", 400)
    return number


@router.post("/custom/test")
def test_custom(body: CustomTestBody, request: Request) -> dict:
    """Valida la connessione e restituisce i modelli, senza modificare config.toml."""
    endpoint, kind, _, local, models = _custom_connection(body, request)
    return {"ok": True, "endpoint": endpoint, "type": kind, "models": models, "local": local}


@router.post("/custom/save")
def save_custom(body: CustomSaveBody, request: Request) -> dict:
    """Rivalida la connessione e salva solo dopo una lista modelli riuscita."""
    input_price = _custom_price(body.input_price)
    output_price = _custom_price(body.output_price)
    if not valid_custom_model(body.model):
        raise _fail("invalid_model", 400)
    endpoint, kind, key, local, models = _custom_connection(body, request)
    if body.model not in models:
        raise _fail("invalid_model", 400, local=local)
    with _config_lock:
        fresh = _fresh_config()
        fresh.custom = CustomAPIConfig(
            endpoint=endpoint,
            type=kind,
            api_key=key,
            model=body.model,
            input_price=input_price,
            output_price=output_price,
        )
        fresh.custom_present = True
        fresh.provider.name = "custom"
        try:
            save_config(fresh)
        except ConfigError:
            raise _fail("config_invalid", 409) from None
        except OSError:
            raise _fail("config_not_writable", 503) from None
        register_secret(key, pinned=True)
        request.app.state.config = fresh
    log.info("Custom API test and save passed: type=%s", kind)
    # Lo stato completo è utile al frontend; i campi della risposta di test restano disponibili.
    return {
        **status_payload(fresh),
        "ok": True,
        "endpoint": endpoint,
        "type": kind,
        "models": models,
        "local": local,
    }


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active_provider: str | None = None
    model: str | None = None
    batch_size: StrictInt | None = None
    # Fase 12: ID del workspace Anthropic ("" lo toglie).
    anthropic_workspace_id: str | None = Field(default=None, max_length=128)


@router.put("/settings")
def update_settings(body: SettingsBody, request: Request) -> dict:
    """Provider attivo, modello cloud e dimensione dei lotti. Mai la chiave."""
    with _config_lock:
        cfg = _fresh_config()
        if body.active_provider is not None:
            if body.active_provider not in PROVIDERS:
                raise _fail("unknown_provider", 400)
            if body.active_provider == "custom":
                if not cfg.custom_configured:
                    raise _fail("custom_not_configured", 400)
            elif body.active_provider == "ollama":
                if not cfg.ollama.model or not is_valid_service_url(cfg.ollama.url):
                    raise _fail("ollama_not_configured", 400)
            elif cfg.key_owner != body.active_provider:
                raise _fail("no_key", 400)
            cfg.provider.name = body.active_provider
        if body.model is not None:
            if cfg.provider.name == "custom":
                # Il Model ID custom cambia solo con `/api/custom/save`, dopo la validazione.
                if body.model != cfg.custom.model:
                    raise _fail("invalid_model", 400)
            else:
                if not cfg.key_owner or not is_known_model(cfg.key_owner, body.model):
                    raise _fail("invalid_model", 400)
                cfg.provider.model = body.model
        if body.batch_size is not None:
            if not (1 <= body.batch_size <= MAX_BATCH_SIZE):
                raise _fail("invalid_batch_size", 400)
            cfg.analysis.batch_size = body.batch_size
        if body.anthropic_workspace_id is not None:
            cfg.provider.anthropic_workspace_id = _workspace(body.anthropic_workspace_id)
        save_config(cfg)
        request.app.state.config = cfg
    return status_payload(cfg)
