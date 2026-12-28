"""Opzioni della schermata New Session (Fase 9): livelli di rigore e stima del costo.

- `GET /api/rigor`: i tre livelli con le soglie VERE lette da `[rigor]` di config.toml (la
  nitidezza minima è la stessa misura del badge «Blurry», normalizzata per contrasto dalla
  Fase 4; il mosso usa le soglie di `[metrics]`).
- `GET /api/estimate/folder?path=...&recursive=...&profile=...&rigor=...`: conta i JPEG della
  cartella (solo nomi, mai i file; al massimo `MAX_COUNT` JPEG, `MAX_ENTRIES` voci visitate o
  `MAX_SECONDS`, controllati a ogni voce; una richiesta nuova interrompe la scansione in
  corso) e stima il costo dell'analisi AI con il provider attivo. È un tetto: gli scarti
  evidenti e i risultati in cache, noti solo dopo l'analisi locale, abbassano il conto (la
  stima vera arriva prima dell'avvio dell'AI, nel pannello «Cost estimate»).

Entrambi con `require_same_origin`. Errori 4xx con `{"detail": {"error": "..."}}`; il percorso
non compare mai nelle risposte d'errore.
"""

from __future__ import annotations

import math
import threading
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from .config import CLOUD_PROVIDERS, RIGOR_LEVELS, Config
from .db import connect
from .evaluation import Candidate, calibrated_tokens, cost_of, rigor_of
from .learning import prompt_examples
from .pricing import load_pricing
from .profiles import GENERIC, load_profiles
from .providers.catalog import effective_model
from .raw import rawpy_available
from .scanner import count_jpegs_bounded
from .security import require_same_origin
from .sessions import validate_folder

MAX_COUNT = 50_000  # oltre si mostra «50,000+»
MAX_SECONDS = 3.0  # tempo massimo del conteggio
MAX_ENTRIES = 500_000  # voci visitate al massimo (file e cartelle)

router = APIRouter(prefix="/api", dependencies=[Depends(require_same_origin)])


def _fail(status: int, kind: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"error": kind})


def rigor_payload(cfg: Config) -> dict:
    """Soglie dei livelli lette dalla configurazione (non testo fisso)."""
    m = cfg.metrics
    return {
        "default": "standard",
        "levels": [{"id": name, **cfg.rigor.level(name)} for name in RIGOR_LEVELS],
        "motion_ratio_threshold": m.motion_ratio_threshold,
        "clipped_fraction": m.clipped_fraction,
        "crushed_fraction": m.crushed_fraction,
    }


@router.get("/rigor")
def rigor_levels(request: Request) -> dict:
    return rigor_payload(request.app.state.config)


def active_model(cfg: Config) -> tuple[str | None, str | None]:
    """(provider, modello) attivi; (None, None) se nessun provider è configurato."""
    name = cfg.provider.name
    if name == "ollama":
        return ("ollama", cfg.ollama.model) if cfg.ollama.model else (None, None)
    if name == "custom" and cfg.custom_configured:
        return ("custom", cfg.custom.model)
    if name in CLOUD_PROVIDERS and cfg.key_saved and cfg.key_owner == name:
        return name, effective_model(name, cfg.provider.model, cfg.models.as_dict())
    return None, None


# Una sola scansione di stima attiva per processo: una richiesta nuova interrompe quella in
# corso (che si ferma alla voce successiva e restituisce il conteggio parziale con
# `capped: true`, risposta che l'interfaccia scarta comunque) e parte subito, senza aspettarla.
# Così le digitazioni successive nel campo del percorso non accumulano scansioni nei thread.
#
# Niente attesa della scansione vecchia (C3 Fase 9, secondo giro): l'interruzione si controlla
# tra una voce e l'altra, quindi una scansione ferma dentro una chiamata di sistema (NAS in
# standby, disco USB che si risveglia, montaggio di rete non raggiungibile) non la vede finché
# il disco non risponde. Se la nuova la aspettasse, resterebbero bloccate anche le stime sulle
# cartelle sane, ciascuna con il suo thread.
_stop_lock = threading.Lock()
_current_stop: threading.Event | None = None


def count_jpegs(folder, recursive: bool, **limits) -> tuple[int, bool]:
    """(numero di JPEG, conteggio interrotto) senza aprire i file, con i limiti di tempo e di
    voci visitate controllati dentro la scansione (`scanner.count_jpegs_bounded`)."""
    global _current_stop
    params = {
        "max_seconds": MAX_SECONDS,
        "max_entries": MAX_ENTRIES,
        "max_count": MAX_COUNT,
        # Fase 11: con rawpy installato contano anche i RAW (una coppia RAW+JPEG = una foto).
        "include_raw": rawpy_available(),
        **limits,
    }
    stop = threading.Event()
    with _stop_lock:
        if _current_stop is not None:
            _current_stop.set()  # la scansione precedente si ferma alla prossima voce
        _current_stop = stop
    try:
        return count_jpegs_bounded(folder, recursive, stop=stop, **params)
    finally:
        with _stop_lock:
            if _current_stop is stop:
                _current_stop = None


def estimate_for_photos(cfg: Config, photos: int, profile_id: str, rigor: str) -> dict:
    """Stima per `photos` foto, tutte candidate, in lotti pieni di `[analysis] batch_size`."""
    provider, model = active_model(cfg)
    local = provider == "ollama" or (provider == "custom" and cfg.custom_local)
    profile = load_profiles().get(profile_id, GENERIC)
    rigor = rigor_of(rigor)
    pricing = load_pricing()
    out = {
        "photos": photos,
        "provider": provider,
        "model": model,
        "local": local,
        "profile": {"id": profile.id, "name": profile.name},
        "rigor": rigor,
        "requests": 0,
        "tokens_in": 0,
        "tokens_out": 0,
        "cost": None,
        "prices_as_of": pricing.prices_as_of or None,
        "pricing_warning": bool(pricing.warnings),
    }
    if provider is None or photos <= 0:
        out["cost"] = 0.0 if photos <= 0 and provider is not None else None
        return out
    size = max(1, cfg.analysis.batch_size)
    batches = []
    for b in range(math.ceil(photos / size)):
        n = min(size, photos - b * size)
        batches.append([Candidate(i, b, "", "") for i in range(n)])
    conn = connect()  # esempi dell'apprendimento (Fase 10): fanno parte del testo inviato
    try:
        examples = prompt_examples(conn, cfg.learning, provider, local=local)
    finally:
        conn.close()
    tin, tout = calibrated_tokens(batches, provider, model, profile, rigor, examples)
    cost = cost_of(provider, model, tin, tout, cfg=cfg)
    out.update(
        requests=len(batches),
        tokens_in=tin,
        tokens_out=tout,
        cost=None if cost is None else round(cost, 6),
    )
    return out


@router.get("/estimate/folder")
def estimate_folder(
    request: Request,
    path: Annotated[str, Query(max_length=4096)],
    recursive: bool = True,
    profile: Annotated[str, Query(max_length=64)] = "",
    rigor: Annotated[str, Query(max_length=16)] = "standard",
) -> dict:
    """Numero di JPEG della cartella e costo stimato dell'analisi AI (tetto massimo)."""
    try:
        folder = validate_folder(path)
    except HTTPException:
        raise _fail(400, "invalid_folder") from None
    count, capped = count_jpegs(folder, recursive)
    # L'id del profilo si cerca tra quelli caricati: mai usato per costruire un percorso.
    out = estimate_for_photos(request.app.state.config, count, profile, rigor)
    out["capped"] = capped
    return out
