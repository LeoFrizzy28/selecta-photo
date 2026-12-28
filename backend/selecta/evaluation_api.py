"""Endpoint della valutazione AI (Fase 7), separati dall'analisi locale (`POST /analyze`).

- `POST /api/sessions/{id}/evaluate/estimate`: stima (foto, candidati, richieste, token,
  costo) senza contattare il provider;
- `POST /api/sessions/{id}/evaluate`: avvia la valutazione in background (202);
- `GET  /api/sessions/{id}/evaluate/progress`: stato, richieste, token, costo, attesa per i 429;
- `POST /api/sessions/{id}/evaluate/cancel`: interrompe (i lotti già salvati restano).

Tutti richiedono `require_same_origin`. Errori sempre 4xx con un tipo fisso
(`{"detail": {"error": "..."}}`), mai la chiave né percorsi.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from .config import CLOUD_PROVIDERS, Config
from .db import connect
from .evaluation import EvaluationError, EvaluationJobs, estimate, plan_evaluation
from .evaluation import progress_payload as eval_progress
from .logging_filter import register_secret
from .metrics import METRICS_VERSION
from .providers import (
    OllamaProvider,
    OllamaUrlError,
    ProviderError,
    VisionProvider,
    make_cloud_provider,
    make_custom_provider,
)
from .providers.catalog import effective_model
from .security import require_same_origin
from .sessions import RowId

router = APIRouter(prefix="/api/sessions", dependencies=[Depends(require_same_origin)])


def _fail(status: int, kind: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"error": kind})


def _jobs(request: Request) -> EvaluationJobs:
    return request.app.state.eval_jobs


def _provider(request: Request) -> tuple[VisionProvider, list[str]]:
    """Provider attivo da config.toml. 409 se manca la chiave o Ollama non è configurato."""
    cfg: Config = request.app.state.config
    transport = getattr(request.app.state, "provider_transport", None)
    name = cfg.provider.name
    if name == "ollama":
        if not cfg.ollama.model:
            raise _fail(409, "provider_not_configured")
        try:
            return OllamaProvider(cfg.ollama.url, cfg.ollama.model, transport), []
        except OllamaUrlError:
            raise _fail(409, "provider_not_configured") from None
    if name == "custom":
        if not cfg.custom_configured:
            raise _fail(409, "provider_not_configured")
        key = cfg.custom.api_key
        register_secret(key, pinned=True)
        try:
            provider = make_custom_provider(
                cfg.custom.endpoint,
                cfg.custom.type,
                key,
                cfg.custom.model,
                transport,
                input_price=cfg.custom.input_price,
                output_price=cfg.custom.output_price,
            )
        except (ValueError, ProviderError):
            raise _fail(409, "provider_not_configured") from None
        return provider, [key]
    if name not in CLOUD_PROVIDERS:
        raise _fail(409, "provider_not_configured")
    key = cfg.provider.api_key
    if not key or cfg.key_owner != name:
        raise _fail(409, "no_key")
    register_secret(key, pinned=True)  # prima di qualsiasi uso della chiave
    model = effective_model(name, cfg.provider.model, cfg.models.as_dict())
    workspace = cfg.provider.anthropic_workspace_id
    register_secret(workspace, pinned=True)  # mai nei log, come la chiave
    return make_cloud_provider(name, key, model, transport, workspace_id=workspace), [key]


def _check_ready(conn, session_id: int) -> None:
    """La sessione esiste, l'importazione e l'analisi locale sono finite, ci sono foto."""
    row = conn.execute(
        "SELECT status, analysis_status FROM sessions WHERE id = ?", (session_id,)
    ).fetchone()
    if row is None:
        raise _fail(404, "session_not_found")
    if row["status"] != "done":
        raise _fail(409, "import_not_finished")
    if row["analysis_status"] != "done":
        raise _fail(409, "analysis_not_finished")
    analyzed = conn.execute(
        "SELECT 1 FROM photos p JOIN photo_metrics m ON m.photo_id = p.id "
        "WHERE p.session_id = ? AND m.algo_version = ? AND p.preview_path IS NOT NULL LIMIT 1",
        (session_id, METRICS_VERSION),
    ).fetchone()
    if analyzed is None:
        raise _fail(409, "no_analyzed_photos")


@router.post("/{session_id}/evaluate/estimate")
def evaluate_estimate(session_id: RowId, request: Request) -> dict:
    """Stima prima di partire. Non invia nulla al provider."""
    cfg: Config = request.app.state.config
    conn = connect()
    try:
        _check_ready(conn, session_id)
        provider, _ = _provider(request)
        plan = plan_evaluation(
            conn,
            session_id,
            cfg,
            provider.name,
            provider.model,
            cache_namespace=getattr(provider, "cache_namespace", ""),
            local=getattr(provider, "local", provider.name == "ollama"),
        )
    finally:
        conn.close()
    return estimate(
        plan,
        cfg,
        provider.name,
        provider.model,
        local=getattr(provider, "local", provider.name == "ollama"),
    )


@router.post("/{session_id}/evaluate", status_code=202)
def evaluate_start(session_id: RowId, request: Request) -> dict:
    jobs = _jobs(request)
    conn = connect()
    try:
        _check_ready(conn, session_id)
    finally:
        conn.close()
    running = jobs.running_session()
    if running is not None:
        raise _fail(409, "evaluation_running" if running == session_id else "evaluation_busy")
    provider, secrets = _provider(request)
    try:
        jobs.start(session_id, provider, request.app.state.config, secrets)
    except EvaluationError as err:
        raise _fail(err.status, err.kind) from None
    return {"status": "running", "provider": provider.name, "model": provider.model}


@router.get("/{session_id}/evaluate/progress")
def evaluate_progress(session_id: RowId, request: Request) -> dict:
    conn = connect()
    try:
        payload = eval_progress(conn, session_id, _jobs(request).retry_in(session_id))
    finally:
        conn.close()
    if payload is None:
        raise _fail(404, "session_not_found")
    return payload


@router.post("/{session_id}/evaluate/cancel")
def evaluate_cancel(session_id: RowId, request: Request) -> dict:
    conn = connect()
    try:
        exists = conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone()
    finally:
        conn.close()
    if exists is None:
        raise _fail(404, "session_not_found")
    if not _jobs(request).cancel(session_id):
        raise _fail(409, "evaluation_not_running")
    return {"status": "cancelling"}
