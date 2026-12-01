"""Apertura del browser predefinito (Fase 12), affidabile anche dall'eseguibile PyInstaller.

Difetto trovato nella prova manuale (Fedora KDE, archivio linux-x64): il bootloader di
PyInstaller imposta LD_LIBRARY_PATH sulla cartella `_internal` (l'originale, se c'era, resta in
LD_LIBRARY_PATH_ORIG). I programmi esterni la ereditano e caricano le librerie dell'archivio
(libstdc++ e libssl di Ubuntu 22.04) al posto di quelle del sistema: su KDE `xdg-open` chiama
`kde-open`, che si ferma con «GLIBCXX_3.4.32 not found» e il browser non si apre, in silenzio.

Rimedio:
1. `clean_env()`: ambiente originale per i processi esterni. Per LD_LIBRARY_PATH (e le varianti
   macOS/AIX) si ripristina `<VAR>_ORIG`; se manca, si tolgono le cartelle dell'eseguibile e,
   se non resta nulla, la variabile. Via anche le variabili interne del bootloader (`_PYI_*`,
   `_MEIPASS2`), che confonderebbero un altro programma PyInstaller. LD_PRELOAD il bootloader
   non lo tocca: resta quello dell'utente.
2. Strategie in ordine, ognuna con l'esito controllato (codice di uscita) e registrata nel log:
   Linux xdg-open, gio open, kde-open, kde-open5, $BROWSER, webbrowser di Python; macOS `open`,
   $BROWSER, webbrowser; Windows os.startfile (ShellExecute), $BROWSER, webbrowser.
3. Se nessuna riesce: avviso nel log con l'indirizzo e notifica di sistema, se disponibile
   (notify-send, osascript, finestra di messaggio su Windows). Nessuna dipendenza nuova.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from collections.abc import Callable, Mapping
from pathlib import Path

log = logging.getLogger("selecta.browser")

# Variabili dei percorsi delle librerie che il bootloader può modificare (Linux, macOS, AIX).
LIBRARY_VARS = ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH", "LIBPATH")
# Un programma che non torna entro questo tempo si considera avviato (un browser che resta
# aperto in primo piano); xdg-open, gio e kde-open tornano in meno di un secondo.
WAIT_SECONDS = 10.0
NOTIFY_TITLE = "Selecta is running"
NOTIFY_BODY = "Open {url} in your browser."


def _bundle_dirs() -> list[str]:
    """Cartelle dell'eseguibile PyInstaller (vuoto se non è un eseguibile impacchettato)."""
    if not getattr(sys, "frozen", False):
        return []
    dirs = {os.path.dirname(os.path.abspath(sys.executable))}
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.add(os.path.abspath(meipass))
    return sorted(dirs)


def _inside(entry: str, dirs: list[str]) -> bool:
    if not entry:
        return True  # voce vuota: equivale alla cartella corrente
    path = os.path.abspath(entry)
    return any(path == d or path.startswith(d.rstrip(os.sep) + os.sep) for d in dirs)


def clean_env(
    env: Mapping[str, str] | None = None, bundle_dirs: list[str] | None = None
) -> dict[str, str]:
    """Ambiente per un programma esterno, senza le modifiche del bootloader di PyInstaller."""
    out = dict(os.environ if env is None else env)
    dirs = _bundle_dirs() if bundle_dirs is None else bundle_dirs
    for var in LIBRARY_VARS:
        orig = out.pop(f"{var}_ORIG", None)
        if orig is not None:
            out[var] = orig
        elif var in out and dirs:
            kept = [e for e in out[var].split(os.pathsep) if not _inside(e, dirs)]
            if kept:
                out[var] = os.pathsep.join(kept)
            else:
                del out[var]
        if var in out and not out[var]:
            del out[var]
    for name in list(out):
        if name.startswith("_PYI_") or name == "_MEIPASS2":
            del out[name]
    return out


def absolute_path_entries(path: str | None) -> str:
    """PATH con le sole voci assolute: una voce vuota o relativa (es. «::» o «.») farebbe
    eseguire un file della cartella corrente."""
    entries = (path or "").split(os.pathsep)
    return os.pathsep.join(e for e in entries if e and os.path.isabs(e))


def which_absolute(name: str, env: Mapping[str, str] | None = None) -> str | None:
    """Come `shutil.which`, ma solo nelle voci assolute del PATH di `env` (o del processo) e
    solo con un risultato assoluto. None se non si trova."""
    path = absolute_path_entries((os.environ if env is None else env).get("PATH"))
    if not path:
        return None
    found = shutil.which(name, path=path)
    return found if found is not None and os.path.isabs(found) else None


def _first_line(path: Path) -> str:
    with contextlib.suppress(OSError):
        for line in path.read_text("utf-8", "replace").splitlines():
            if line.strip():
                return line.strip()[:300]
    return ""


def run_command(
    argv: list[str], env: dict[str, str], wait: float = WAIT_SECONDS
) -> tuple[bool, str]:
    """Avvia `argv` staccato dal server; (riuscito, dettaglio per il log)."""
    exe = which_absolute(argv[0], env)
    if exe is None:
        return False, "not installed"
    with tempfile.NamedTemporaryFile(prefix="selecta-browser-", delete=False) as err:
        err_path = Path(err.name)
    try:
        with open(err_path, "wb") as err_file:
            kwargs: dict = {
                "env": env,
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": err_file,
                "close_fds": True,
            }
            if sys.platform == "win32":
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            else:
                kwargs["start_new_session"] = True  # non muore con il server
            try:
                proc = subprocess.Popen([exe, *argv[1:]], **kwargs)
            except OSError as exc:
                return False, f"cannot start ({exc.__class__.__name__})"
            try:
                code = proc.wait(timeout=wait)
            except subprocess.TimeoutExpired:
                return True, f"still running after {wait:g} s"
        if code == 0:
            return True, "exit code 0"
        reason = _first_line(err_path)
        return False, f"exit code {code}" + (f": {reason}" if reason else "")
    finally:
        with contextlib.suppress(OSError):
            err_path.unlink()


def _browser_env_commands(env: Mapping[str, str], url: str) -> list[tuple[str, list[str]]]:
    """Comandi di $BROWSER (elenco separato da os.pathsep, `%s` = indirizzo)."""
    out = []
    for item in env.get("BROWSER", "").split(os.pathsep):
        item = item.strip()
        if not item:
            continue
        import shlex

        try:
            parts = shlex.split(item)
        except ValueError:
            continue
        if not parts:
            continue
        args = [p.replace("%s", url) for p in parts]
        if not any("%s" in p for p in parts):
            args.append(url)
        out.append((f"$BROWSER ({Path(parts[0]).name})", args))
    return out


def strategies(url: str, env: Mapping[str, str]) -> list[tuple[str, list[str] | None]]:
    """(nome, comando) in ordine; comando None = strategia interna (startfile, webbrowser)."""
    out: list[tuple[str, list[str] | None]] = []
    if sys.platform == "win32":
        out.append(("os.startfile", None))
    elif sys.platform == "darwin":
        out.append(("open", ["open", url]))
    else:
        out += [
            ("xdg-open", ["xdg-open", url]),
            ("gio open", ["gio", "open", url]),
            ("kde-open", ["kde-open", url]),
            ("kde-open5", ["kde-open5", url]),
        ]
    out += _browser_env_commands(env, url)
    out.append(("python webbrowser", None))
    return out


def _internal(
    name: str, url: str, env: dict[str, str], runner: Callable[..., tuple[bool, str]]
) -> tuple[bool, str]:
    try:
        if name == "os.startfile":
            os.startfile(url)  # type: ignore[attr-defined]  # solo Windows
            return True, "started"
        controller = webbrowser.get()
        # Browser da riga di comando (la maggior parte su Linux): stesso avvio con l'ambiente
        # ripulito. Gli altri (macOS osascript, Windows) li apre webbrowser stesso.
        cmd, args = getattr(controller, "name", None), getattr(controller, "args", None)
        if isinstance(cmd, str) and isinstance(args, list):
            return runner([cmd, *(a.replace("%s", url) for a in args)], env)
        ok = controller.open(url)
        return bool(ok), "started" if ok else "no browser found"
    except webbrowser.Error:
        return False, "no browser found"
    except Exception as exc:  # qualunque errore: si passa alla strategia successiva
        return False, f"error ({exc.__class__.__name__})"


def open_url(url: str, runner: Callable[..., tuple[bool, str]] | None = None) -> bool:
    """Apre `url` nel browser predefinito; True se una strategia è riuscita."""
    runner = run_command if runner is None else runner  # letto qui: i test lo sostituiscono
    env = clean_env()
    for name, argv in strategies(url, env):
        if argv is not None:
            ok, detail = runner(argv, env)
        else:
            ok, detail = _internal(name, url, env, runner)
        if detail == "not installed":
            log.info("Browser: %s not available", name)
            continue
        log.info("Browser: %s %s (%s)", name, "succeeded" if ok else "failed", detail)
        if ok:
            return True
    log.warning("Could not open the browser: open %s by hand", url)
    notify(url, env)
    return False


def notify(url: str, env: dict[str, str] | None = None) -> None:
    """Notifica di sistema con l'indirizzo, solo con gli strumenti già presenti."""
    env = clean_env() if env is None else env
    body = NOTIFY_BODY.format(url=url)
    if sys.platform == "win32":
        if getattr(sys, "frozen", False):

            def box() -> None:
                with contextlib.suppress(Exception):
                    import ctypes

                    ctypes.windll.user32.MessageBoxW(None, body, NOTIFY_TITLE, 0x40)

            threading.Thread(target=box, name="selecta-notify", daemon=True).start()
            log.info("Notification: message box shown")
        return
    if sys.platform == "darwin":
        script = (
            f"display notification {_applescript(body)} with title {_applescript(NOTIFY_TITLE)}"
        )
        argv = ["osascript", "-e", script]
    else:
        argv = ["notify-send", "--app-name=Selecta", NOTIFY_TITLE, body]
    ok, detail = run_command(argv, env, wait=5.0)
    log.info("Notification: %s %s (%s)", argv[0], "sent" if ok else "failed", detail)


def _applescript(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def wait_and_open(
    started: Callable[[], bool],
    stopping: Callable[[], bool],
    url: str,
    on_fail: Callable[[], None] | None = None,
) -> None:
    """Thread: aspetta che il server sia pronto, poi apre il browser."""  # fmt: skip

    def run() -> None:
        while not stopping():
            if started():
                if not open_url(url) and on_fail is not None:
                    on_fail()
                return
            time.sleep(0.1)

    threading.Thread(target=run, name="selecta-browser", daemon=True).start()
