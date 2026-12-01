"""Comando `selecta` (Fase 12): avvia il server su 127.0.0.1 e apre il browser.

Senza argomenti (doppio clic sull'eseguibile) fa tutto da solo: server, browser, chiusura quando
l'ultima pagina si chiude. Opzioni facoltative: --port, --data-dir, --no-browser,
--keep-running, --version, --check-connection (diagnosi di rete e certificati, netcheck.py),
--install-launcher / --uninstall-launcher (voce nel menu delle applicazioni, solo Linux,
launcher.py).
SELECTA_NO_BROWSER=1 equivale a --no-browser (test, CI).
Non esiste un'opzione per ascoltare su altre interfacce: il server è solo locale (vedi
`server.HOST`). L'immagine Docker, che deve ascoltare dentro il container, avvia uvicorn
direttamente (docs/distribution.md).
"""

from __future__ import annotations

import argparse
import logging
import multiprocessing
import os
import platform
import sys
from pathlib import Path

from . import __version__
from .config import DATA_DIR_ENV, MAX_PORT, MIN_PORT

NO_BROWSER_ENV = "SELECTA_NO_BROWSER"
log = logging.getLogger("selecta")


def _port(value: str) -> int:
    try:
        port = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a number") from None
    if not MIN_PORT <= port <= MAX_PORT:
        raise argparse.ArgumentTypeError(f"must be between {MIN_PORT} and {MAX_PORT}")
    return port


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="selecta",
        description="Selecta: local AI photo culling. The server listens only on 127.0.0.1.",
    )
    # Anche la versione di Python: nell'eseguibile è quella inclusa (il test di fumo la controlla).
    parser.add_argument(
        "--version",
        action="version",
        version=f"selecta {__version__} (Python {platform.python_version()})",
    )
    parser.add_argument(
        "--port",
        type=_port,
        help="port on 127.0.0.1 (default: the one in config.toml, or the next free one)",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        help="folder for config.toml, the database and the preview cache",
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="do not open the browser at startup"
    )
    parser.add_argument(
        "--keep-running",
        action="store_true",
        help="do not stop when the last Selecta page is closed (stop with Quit or Ctrl+C)",
    )
    parser.add_argument(
        "--check-connection",
        nargs="*",
        metavar="URL",
        help="check the HTTPS connection to the AI providers (or to the given addresses) "
        "and exit; no API key is sent",
    )
    launcher = parser.add_mutually_exclusive_group()
    launcher.add_argument(
        "--install-launcher",
        action="store_true",
        help="Linux only: add Selecta to your applications menu (writes selecta.desktop in "
        "your applications folder, usually ~/.local/share/applications) and exit",
    )
    launcher.add_argument(
        "--uninstall-launcher",
        action="store_true",
        help="Linux only: remove the applications menu entry created by Selecta and exit",
    )
    return parser


def _announce(url: str, already_running: bool) -> None:
    if already_running:
        msg = f"Selecta is already running at {url}: opening it"
        print(msg, flush=True)
        log.info(msg)
        return
    msg = f"Selecta {__version__} is running at {url}"
    print(msg, flush=True)
    print("Close the Selecta page or click Quit to stop (Ctrl+C here).", flush=True)
    log.info(msg)


def _ensure_std_streams() -> None:
    """Eseguibile senza console (Windows windowed, Selecta.app): stdout/stderr possono essere
    None e uvicorn o print fallirebbero. Si scrive nel nulla; gli errori vanno nel file di log."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115


def _show_error(message: str) -> None:
    """Errore di avvio senza console: finestra di messaggio su Windows (nessuna dipendenza)."""
    if sys.platform != "win32" or sys.stderr is None or sys.stderr.isatty():
        return
    if not getattr(sys, "frozen", False):
        return
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "Selecta", 0x10)  # MB_ICONERROR
    except Exception:
        pass


def main(argv: list[str] | None = None) -> None:
    # Prima di tutto: nell'eseguibile PyInstaller il processo figlio dei RAW («spawn») riavvia
    # questo stesso programma; freeze_support lo riconosce, esegue il figlio ed esce.
    multiprocessing.freeze_support()
    no_console = sys.stdout is None
    _ensure_std_streams()
    args = build_parser().parse_args(argv)
    launcher_command = args.install_launcher or args.uninstall_launcher
    if launcher_command and not sys.platform.startswith("linux"):
        # Prima di creare la cartella dati e il log: su Windows e macOS non si scrive nulla.
        print("Selecta: --install-launcher and --uninstall-launcher are Linux only.", flush=True)
        sys.exit(1)
    if args.data_dir is not None:
        # La cartella dati passa per la variabile d'ambiente già usata da config.data_dir():
        # la eredita anche il processo figlio.
        os.environ[DATA_DIR_ENV] = str(args.data_dir.expanduser().resolve())
    from . import applog
    from .config import data_dir
    from .server import run  # import qui: --version e --help restano rapidi

    handler = applog.install(data_dir())
    if args.check_connection is not None:
        from .netcheck import check

        try:
            ok = check(args.check_connection)
        finally:
            applog.remove(handler)
        sys.exit(0 if ok else 1)
    if launcher_command:
        from . import launcher

        try:
            code = launcher.cli_install() if args.install_launcher else launcher.cli_uninstall()
        finally:
            applog.remove(handler)
        sys.exit(code)
    from .desktop_icon import install as install_icon
    from .launcher import sync_at_startup

    install_icon()  # solo eseguibile Linux: logo per selecta.desktop (desktop_icon.py)
    sync_at_startup()  # solo Linux, se accettata: voce del menu con l'Exec attuale (launcher.py)
    open_browser = not args.no_browser and os.environ.get(NO_BROWSER_ENV, "") != "1"
    try:
        run(
            port=args.port,
            open_browser=open_browser,
            announce=_announce,
            keep_running=args.keep_running,
        )
    except KeyboardInterrupt:
        pass
    except SystemExit as exc:
        if isinstance(exc.code, str):
            log.error("%s", exc.code)
            if no_console:
                _show_error(exc.code)
        raise
    except Exception:
        log.exception("Selecta stopped because of an unexpected error")
        if no_console:
            _show_error("Selecta stopped because of an unexpected error. See logs/selecta.log.")
        raise
    finally:
        log.info("Selecta process exits")
        applog.remove(handler)


if __name__ == "__main__":  # pragma: no cover
    main(sys.argv[1:])
