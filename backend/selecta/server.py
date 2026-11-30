"""Avvio del server: ascolta SOLO su 127.0.0.1 (l'indirizzo non è configurabile).

Fase 12: il socket si apre qui (non in uvicorn) per scegliere una porta libera senza corse tra
«controllo» e «ascolto»: la porta controllata è quella su cui il server poi ascolta.
Una sola istanza per cartella dati (instance.py): il secondo avvio apre il browser su quella già
attiva ed esce. Chiusura automatica e Quit: lifecycle.py.
"""

from __future__ import annotations

import errno
import logging
import socket
import sys
from collections.abc import Callable

import uvicorn

from . import __version__, applog
from .browser import open_url, wait_and_open
from .config import ConfigError, config_path, data_dir, load_config
from .instance import InstanceLock, wait_running
from .lifecycle import Lifecycle, env_auto_quit

HOST = "127.0.0.1"

# Se la porta di config.toml è occupata si provano le successive, poi una scelta dal sistema.
PORT_ATTEMPTS = 20
# Il secondo avvio aspetta fino a 60 s che il primo risponda (primo avvio lento: antivirus,
# verifica della firma su macOS).
ALREADY_RUNNING_WAIT = 60
# Browser non aperto: 15 minuti (invece di 5) per aprire a mano l'indirizzo della notifica.
FIRST_PAGE_AFTER_FAILURE = 900.0

log = logging.getLogger("selecta")


class PortInUse(Exception):
    """La porta chiesta esplicitamente (--port) è occupata."""


def build_config(port: int, app=None) -> uvicorn.Config:
    # Nessun parametro `host` dall'esterno: non esiste modo di aprire il server alla rete.
    from .app import create_app

    return uvicorn.Config(
        app or create_app(),
        host=HOST,
        port=port,
        log_level="info",
        server_header=False,
        timeout_graceful_shutdown=10,  # Quit e chiusura automatica non aspettano oltre
    )


def bind_socket(port: int) -> socket.socket:
    """Socket TCP su 127.0.0.1:`port`, già legato. `OSError` se la porta è occupata.

    POSIX: SO_REUSEADDR (come uvicorn) permette di riavviare subito dopo un arresto, ma non di
    legarsi a una porta su cui un altro processo è in ascolto. Windows: SO_REUSEADDR lo
    permetterebbe (furto della porta), quindi lì si usa SO_EXCLUSIVEADDRUSE.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((HOST, port))
        sock.set_inheritable(False)
    except BaseException:
        sock.close()
        raise
    return sock


def _in_use(err: OSError) -> bool:
    return err.errno in (errno.EADDRINUSE, errno.EACCES) or getattr(err, "winerror", None) in (
        10048,  # WSAEADDRINUSE
        10013,  # WSAEACCES (porta riservata o esclusiva)
    )


def choose_socket(preferred: int, strict: bool) -> socket.socket:
    """Socket legato sulla porta preferita o, se occupata e `strict` è falso, su una libera.

    `strict` (porta chiesta con --port): se è occupata si esce con un errore chiaro.
    """
    candidates = [preferred] if strict else [preferred + i for i in range(PORT_ATTEMPTS)]
    for port in candidates:
        if port > 65535:
            break
        try:
            return bind_socket(port)
        except OSError as err:
            if not _in_use(err):
                raise
    if strict:
        raise PortInUse(str(preferred))
    return bind_socket(0)  # porta scelta dal sistema


def _open_browser(url: str) -> bool:
    """Browser predefinito con l'ambiente ripulito dal bootloader e più strategie (browser.py)."""
    return open_url(url)


def auto_quit_enabled(config_value: bool, keep_running: bool) -> bool:
    """--keep-running vince su tutto, poi SELECTA_AUTO_QUIT, poi `[app] auto_quit`."""
    if keep_running:
        return False
    env = env_auto_quit()
    return config_value if env is None else env


def run(
    port: int | None = None,
    open_browser: bool = False,
    announce: Callable[[str, bool], None] | None = None,
    keep_running: bool = False,
) -> None:
    """Avvia il server su 127.0.0.1.

    `port`: porta esplicita (errore se occupata); None = porta di config.toml o la prima libera.
    Se Selecta è già attivo per questa cartella dati, apre il browser su quell'istanza ed esce
    (`announce(url, True)`). `keep_running`: niente chiusura automatica.
    """
    try:
        cfg = load_config()
    except ConfigError as err:
        # Messaggio chiaro invece di un traceback (il testo dell'errore non contiene la chiave).
        raise SystemExit(
            f"Selecta cannot start: {err}. Fix or delete {config_path()} and retry."
        ) from None
    folder = data_dir()
    lock = InstanceLock.acquire(folder)
    if lock is None:
        url = wait_running(folder, ALREADY_RUNNING_WAIT)
        if url is None:
            raise SystemExit(
                "Selecta cannot start: another Selecta is running for this user but does not "
                "answer. Wait a minute and retry, or end the other Selecta process."
            )
        if announce is not None:
            announce(url, True)
        if open_browser:
            _open_browser(url)
        return
    try:
        try:
            sock = choose_socket(
                port if port is not None else cfg.app.port, strict=port is not None
            )
        except PortInUse:
            raise SystemExit(
                f"Selecta cannot start: port {port} is already in use. "
                "Choose another one with --port, or omit --port to pick a free one."
            ) from None
        real_port = sock.getsockname()[1]
        url = f"http://{HOST}:{real_port}/"
        from .app import create_app

        lifecycle = Lifecycle(enabled=auto_quit_enabled(cfg.app.auto_quit, keep_running))
        server = uvicorn.Server(build_config(real_port, app=create_app(lifecycle=lifecycle)))
        applog.attach_uvicorn()  # dopo la Config, che riconfigura i logger di uvicorn

        def request_exit() -> None:
            server.should_exit = True

        lifecycle.set_exit(request_exit)
        lock.publish(url, real_port, __version__)
        if announce is not None:
            announce(url, False)
        if open_browser:
            # Se nessuna strategia riesce: indirizzo nel log, notifica e più tempo per aprirlo
            # a mano prima della chiusura automatica.
            wait_and_open(
                lambda: server.started,
                lambda: server.should_exit,
                url,
                on_fail=lambda: lifecycle.extend_first_page(FIRST_PAGE_AFTER_FAILURE),
            )
        try:
            server.run(sockets=[sock])
        finally:
            sock.close()
    finally:
        lock.release()


if __name__ == "__main__":
    run()
