"""Comandi della pagina sul server stesso (Fase 12): battito, saluto, stato e Quit; voce nel
menu delle applicazioni su Linux (launcher.py).

Tutti con `require_page_of_this_server` (vedi security.py): un altro sito non può chiudere il
server né tenerlo vivo con battiti finti.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import launcher
from .config import ConfigError, load_config
from .lifecycle import HEARTBEAT_SECONDS, Lifecycle
from .security import require_page_of_this_server

log = logging.getLogger("selecta")

router = APIRouter(prefix="/api/app", dependencies=[Depends(require_page_of_this_server)])

# Identificativo casuale della pagina (crypto.randomUUID nel frontend).
PAGE_ID = r"^[A-Za-z0-9-]{8,64}$"


class PageBody(BaseModel):
    page: str = Field(pattern=PAGE_ID)


class LauncherBody(BaseModel):
    # Solo il nome dell'azione: nessun percorso o altro campo dal client (extra = 422).
    model_config = ConfigDict(extra="forbid")
    action: str = Field(max_length=16)


class QuitBody(BaseModel):
    # Vero quando l'utente ha confermato di chiudere nonostante un lavoro in corso.
    force: bool = False


def busy_activities(state) -> list[str]:
    """Lavori in corso (da `app.state`): «import» (import, analisi, scene), «evaluation»,
    «export»."""
    from .export import active_exports

    out = []
    jobs = getattr(state, "jobs", None)
    if jobs is not None and jobs.busy():
        out.append("import")
    eval_jobs = getattr(state, "eval_jobs", None)
    if eval_jobs is not None and eval_jobs.running_session() is not None:
        out.append("evaluation")
    if active_exports():
        out.append("export")
    return out


def _lifecycle(request: Request) -> Lifecycle:
    return request.app.state.lifecycle


def _status(request: Request) -> dict:
    lc = _lifecycle(request)
    return {
        "auto_quit": lc.enabled,
        "heartbeat_seconds": HEARTBEAT_SECONDS,
        "busy": busy_activities(request.app.state),
    }


@router.post("/heartbeat")
def heartbeat(body: PageBody, request: Request) -> dict:
    _lifecycle(request).heartbeat(body.page)
    return _status(request)


@router.post("/bye")
def bye(body: PageBody, request: Request) -> dict[str, str]:
    _lifecycle(request).bye(body.page)
    return {"status": "ok"}


def _launcher_status(request: Request) -> dict:
    """`{supported, state}` della voce nel menu (stato riletto da config.toml)."""
    try:
        state = load_config().app.launcher
    except ConfigError:
        state = request.app.state.config.app.launcher
    return launcher.status(bool(getattr(request.app.state, "desktop_host", False)), state)


@router.get("/status")
def status(request: Request) -> dict:
    return {**_status(request), "launcher": _launcher_status(request)}


# Errori dovuti allo stato del computer (non del server): 409, con un messaggio nella pagina.
_LAUNCHER_CONFLICTS = (
    "launcher_not_ours",
    "launcher_symlink",
    "launcher_unsafe_location",
    "launcher_bad_path",
)


@router.post("/launcher")
def launcher_action(body: LauncherBody, request: Request) -> dict:
    """`install` (scrive la voce), `decline` («No thanks») o `remove` (Settings). Il percorso
    dell'eseguibile lo calcola il server; la risposta non contiene percorsi."""
    if body.action not in launcher.ACTIONS:
        raise HTTPException(status_code=400, detail={"error": "unknown_action"})
    if not launcher.supported(bool(getattr(request.app.state, "desktop_host", False))):
        raise HTTPException(status_code=409, detail={"error": "launcher_unsupported"})
    try:
        request.app.state.config.app.launcher = launcher.apply_action(body.action)
    except launcher.LauncherError as exc:
        code = 409 if exc.kind in _LAUNCHER_CONFLICTS else 500
        raise HTTPException(status_code=code, detail={"error": exc.kind}) from None
    except ConfigError:
        raise HTTPException(status_code=409, detail={"error": "config_invalid"}) from None
    return {"launcher": _launcher_status(request)}


@router.post("/quit")
def quit_selecta(body: QuitBody, request: Request) -> dict[str, str]:
    busy = busy_activities(request.app.state)
    if busy and not body.force:
        raise HTTPException(status_code=409, detail={"kind": "busy", "busy": busy})
    log.info("Quit requested from the page")
    jobs = getattr(request.app.state, "jobs", None)
    if jobs is not None:
        jobs.stop()  # prima il figlio dei RAW e il job in corso
    eval_jobs = getattr(request.app.state, "eval_jobs", None)
    if eval_jobs is not None:
        eval_jobs.stop()
    # Il server si ferma subito dopo aver inviato questa risposta.
    _lifecycle(request).exit_now(delay=0.2)
    return {"status": "stopping"}
