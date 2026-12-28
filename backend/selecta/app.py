"""Applicazione FastAPI: health, file compilati del frontend e inizializzazione locale."""

from __future__ import annotations

import logging
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__
from .app_api import busy_activities
from .app_api import router as app_router
from .config import load_config
from .db import init_db
from .decisions import router as decisions_router
from .evaluation import EvaluationJobs
from .evaluation_api import router as evaluation_router
from .export import router as export_router
from .fs import router as fs_router
from .groups_api import router as groups_router
from .importer import mark_interrupted
from .jobs import ImportJobs
from .learning import router as learning_router
from .lifecycle import Lifecycle, env_auto_quit
from .logging_filter import install_log_redaction, register_secret
from .options_api import router as options_router
from .profiles import router as profiles_router
from .sessions import router as sessions_router
from .settings_api import router as settings_router
from .stats import router as stats_router
from .xmp import router as xmp_router

log = logging.getLogger("selecta")

def _local_addresses() -> list[str]:
    """Indirizzi IP locali rilevati senza contatto di rete esterno."""
    try:
        return socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        return []


# Host consentiti: loopback, l'indirizzo di bind e gli IP locali della macchina. Gli host
# arbitrari (per esempio «evil.example») restano rifiutati per proteggere da DNS rebinding.
# Fase 12: niente più «testserver» (i test usano http://127.0.0.1:8000, come il browser).
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "0.0.0.0", *_local_addresses()]

# Frontend compilato: dentro il pacchetto (`selecta/web`, nella wheel e nell'eseguibile) oppure,
# in sviluppo, `frontend/dist` del repository.
PACKAGE_WEB = Path(__file__).resolve().parent / "web"
REPO_FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def default_frontend_dist() -> Path:
    return PACKAGE_WEB if (PACKAGE_WEB / "index.html").is_file() else REPO_FRONTEND_DIST


def _signal_exit() -> None:
    """Arresto ordinato quando il server è avviato da uvicorn (Docker): come Ctrl+C."""
    import signal

    signal.raise_signal(signal.SIGTERM if hasattr(signal, "SIGTERM") else signal.SIGINT)


def create_app(frontend_dist: Path | None = None, lifecycle: Lifecycle | None = None) -> FastAPI:
    """`lifecycle`: chiusura automatica e Quit. Il comando `selecta` (server.run) passa il suo;
    senza (uvicorn --factory, cioè Docker, e i test) la chiusura automatica è spenta salvo
    SELECTA_AUTO_QUIT=1, e Quit ferma il processo con SIGTERM."""
    install_log_redaction()
    dist = (frontend_dist or default_frontend_dist()).resolve()
    # Avvio dal comando `selecta` (server.run passa il suo lifecycle) e non da uvicorn --factory
    # (Docker): solo allora si può offrire la voce nel menu delle applicazioni (launcher.py).
    desktop_host = lifecycle is not None
    if lifecycle is None:
        lifecycle = Lifecycle(enabled=env_auto_quit() is True, request_exit=_signal_exit)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        cfg = load_config()  # al primo avvio crea config.toml
        register_secret(cfg.provider.api_key, pinned=True)  # il filtro dei log oscura la chiave
        register_secret(cfg.custom.api_key, pinned=True)  # anche quella del provider custom
        register_secret(cfg.provider.anthropic_workspace_id, pinned=True)  # e il workspace ID
        init_db()  # al primo avvio crea il database; ai successivi non tocca i dati
        mark_interrupted()  # sessioni rimaste a metà in un avvio precedente
        app.state.config = cfg
        app.state.jobs = ImportJobs(cfg.analysis.thumb_size, cfg.metrics, cfg.grouping, cfg.raw)
        app.state.eval_jobs = EvaluationJobs()
        app.state.lifecycle = lifecycle
        app.state.desktop_host = desktop_host
        lifecycle.set_busy(lambda: busy_activities(app.state))
        lifecycle.start()
        log.info("Selecta %s ready", __version__)
        try:
            yield
        finally:
            lifecycle.stop()
            app.state.eval_jobs.shutdown()
            app.state.jobs.shutdown()

    app = FastAPI(title="Selecta", version=__version__, lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Risposta 422 senza ripetere l'input (può contenere byte non serializzabili o dati
        # dell'utente): solo dove e perché il campo non è valido.
        errors = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    app.include_router(sessions_router)
    app.include_router(groups_router)
    app.include_router(evaluation_router)
    app.include_router(decisions_router)
    app.include_router(export_router)
    app.include_router(xmp_router)
    app.include_router(learning_router)
    app.include_router(stats_router)
    app.include_router(fs_router)
    app.include_router(settings_router)
    app.include_router(profiles_router)
    app.include_router(options_router)
    app.include_router(app_router)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/{full_path:path}", include_in_schema=False)
    def frontend(full_path: str) -> FileResponse:
        # Le rotte /api sconosciute restano 404 (niente fallback HTML).
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404)
        index = dist / "index.html"
        if not index.is_file():
            raise HTTPException(status_code=404, detail="Frontend not built")
        if full_path:
            try:
                candidate = (dist / full_path).resolve()
                # Solo file dentro dist (blocca ../ e link simbolici verso l'esterno).
                found = candidate.is_file() and candidate.is_relative_to(dist)
            except (ValueError, OSError):
                # Percorso non valido per il filesystem (es. byte nullo): niente 500.
                raise HTTPException(status_code=404) from None
            if found:
                return FileResponse(candidate)
        return FileResponse(index)  # fallback per le pagine dell'app

    return app
