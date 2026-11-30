"""Chiusura automatica e pulsante Quit (Fase 12).

Avviato con un doppio clic, Selecta non ha una finestra da chiudere: si chiude da solo quando
nel browser non resta nessuna sua pagina.

- Ogni pagina aperta manda un «battito» (`POST /api/app/heartbeat`) ogni HEARTBEAT_SECONDS
  e, quando viene chiusa, un saluto (`POST /api/app/bye`, `fetch` con `keepalive`).
- Una pagina che non batte da `page_timeout` secondi si considera chiusa (browser terminato
  senza saluto). 90 s perché Chrome, sulle schede in secondo piano da più di 5 minuti, raggruppa
  i timer a un risveglio al minuto («intensive throttling»): con un limite più basso il server si
  chiuderebbe mentre la scheda è solo nascosta.
- Senza pagine (e senza lavori in corso) per `grace` secondi il server si ferma. 20 s: un
  ricaricamento o una navigazione riaprono la pagina in meno di un secondo.
- Import, analisi, valutazione AI ed esportazione tengono vivo il server: alla fine del lavoro
  parte l'attesa di `grace` secondi, poi si chiude.
- Se nessuna pagina arriva mai si chiude dopo `first_page` secondi: 5 minuti se il browser si
  è aperto (la pagina arriva in pochi secondi; il caso è un browser chiuso subito), 15 minuti
  se nessuna strategia di apertura è riuscita (server.FIRST_PAGE_AFTER_FAILURE): il tempo di
  leggere la notifica o il log e aprire l'indirizzo a mano.

Si disattiva con `[app] auto_quit = false` in config.toml, con `selecta --keep-running` o con
SELECTA_AUTO_QUIT=0. Nel container Docker è spenta salvo SELECTA_AUTO_QUIT=1.
Le variabili SELECTA_AUTO_QUIT_PAGE_TIMEOUT / _GRACE / _FIRST_PAGE (secondi) servono ai test.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

log = logging.getLogger("selecta")

AUTO_QUIT_ENV = "SELECTA_AUTO_QUIT"
HEARTBEAT_SECONDS = 10  # la pagina batte ogni 10 s (frontend/src/lifecycle.ts)
MAX_PAGES = 64  # identificativi di pagina tenuti in memoria (oltre, si scartano i più vecchi)
_MIN_SECONDS, _MAX_SECONDS = 0.5, 86400.0


@dataclass(frozen=True)
class Timing:
    page_timeout: float = 90.0
    grace: float = 20.0
    first_page: float = 300.0
    poll: float = 1.0


def _env_seconds(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    if value != value:  # NaN
        return default
    return min(max(value, _MIN_SECONDS), _MAX_SECONDS)


def timing_from_env() -> Timing:
    d = Timing()
    page = _env_seconds("SELECTA_AUTO_QUIT_PAGE_TIMEOUT", d.page_timeout)
    grace = _env_seconds("SELECTA_AUTO_QUIT_GRACE", d.grace)
    first = _env_seconds("SELECTA_AUTO_QUIT_FIRST_PAGE", d.first_page)
    poll = min(d.poll, page / 4, grace / 4)
    return Timing(page_timeout=page, grace=grace, first_page=first, poll=max(poll, 0.1))


def env_auto_quit() -> bool | None:
    """SELECTA_AUTO_QUIT: «1» attiva, «0» disattiva, assente (o altro) = non deciso."""
    value = os.environ.get(AUTO_QUIT_ENV, "").strip()
    return {"1": True, "0": False}.get(value)


class Lifecycle:
    """Pagine aperte, lavori in corso e decisione di chiudere il server."""

    def __init__(
        self,
        enabled: bool,
        request_exit: Callable[[], None] | None = None,
        timing: Timing | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.enabled = enabled
        self.timing = timing or timing_from_env()
        self._request_exit = request_exit
        self._clock = clock
        self._busy: Callable[[], list[str]] = list
        self._pages: dict[str, float] = {}
        self._lock = threading.Lock()
        self._started = clock()
        self._seen_page = False
        self._quiet_since: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._exiting = threading.Event()

    # --- collegamenti, impostati dal server e dall'app ---

    def set_exit(self, request_exit: Callable[[], None]) -> None:
        self._request_exit = request_exit

    def set_busy(self, busy: Callable[[], list[str]]) -> None:
        self._busy = busy

    def busy(self) -> list[str]:
        try:
            return list(self._busy())
        except Exception:  # meglio restare accesi che chiudere per un errore nel controllo
            log.exception("Busy check failed")
            return ["unknown"]

    def extend_first_page(self, seconds: float) -> None:
        """Browser non aperto: più tempo prima di chiudere se nessuna pagina arriva."""
        self.timing = replace(self.timing, first_page=max(self.timing.first_page, seconds))

    # --- pagine ---

    def heartbeat(self, page: str) -> None:
        with self._lock:
            self._pages.pop(page, None)
            self._pages[page] = self._clock()
            while len(self._pages) > MAX_PAGES:
                del self._pages[next(iter(self._pages))]
            self._seen_page = True

    def bye(self, page: str) -> None:
        with self._lock:
            self._pages.pop(page, None)

    def open_pages(self) -> int:
        with self._lock:
            return len(self._pages)

    @property
    def exiting(self) -> bool:
        return self._exiting.is_set()

    # --- decisione ---

    def should_exit(self) -> bool:
        now = self._clock()
        with self._lock:
            limit = now - self.timing.page_timeout
            for page in [p for p, seen in self._pages.items() if seen < limit]:
                del self._pages[page]
            pages = len(self._pages)
            seen = self._seen_page
        if pages or self.busy():
            self._quiet_since = None
            return False
        if not seen:
            return now - self._started >= self.timing.first_page
        if self._quiet_since is None:
            self._quiet_since = now
        return now - self._quiet_since >= self.timing.grace

    def _watch(self) -> None:
        while not self._stop.wait(self.timing.poll):
            if self.should_exit():
                log.info("No Selecta page open and nothing running: stopping")
                self.exit_now()
                return

    def start(self) -> None:
        if not self.enabled or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._watch, name="selecta-autoquit", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def exit_now(self, delay: float = 0.0) -> None:
        """Ferma il server (dopo `delay` secondi: la risposta a Quit parte prima)."""
        if self._exiting.is_set():
            return
        self._exiting.set()
        self._stop.set()
        callback = self._request_exit
        if callback is None:
            return
        if delay <= 0:
            callback()
        else:
            timer = threading.Timer(delay, callback)
            timer.daemon = True
            timer.start()
