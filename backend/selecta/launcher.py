"""Voce di Selecta nel menu delle applicazioni su Linux (facoltativa, con consenso).

Il `selecta.desktop` dell'archivio avvia l'eseguibile che gli sta accanto (`%k`): funziona dal
doppio clic nella cartella estratta, ma KDE chiede conferma ogni volta e l'app non compare nel
menu né si fissa alla barra. Una voce in `$XDG_DATA_HOME/applications` (di solito
`~/.local/share/applications`) con `Exec` a percorso ASSOLUTO risolve tutti e tre: questo modulo
la genera, solo se l'utente lo chiede (avviso nella pagina, Settings o
`selecta --install-launcher`), e la toglie (`selecta --uninstall-launcher`).

Regole:
- il percorso dell'eseguibile lo calcola solo il server (`find_executable`), mai il client;
- `Exec` tra virgolette e con gli escape della Desktop Entry Specification (`exec_value`);
- scrittura atomica (file temporaneo nella stessa cartella + `os.replace`), permessi 0644, mai
  attraverso un collegamento simbolico; si rimuove solo una voce con `X-Selecta-Launcher=true`;
- poi, senza garanzie, `update-desktop-database` e `kbuildsycoca6`/`kbuildsycoca5`;
- nel log solo «launcher installed/removed/updated», senza percorsi.

Lo stato della domanda sta in `[app] launcher` di config.toml (`config.LAUNCHER_STATES`).
Su Windows, macOS e nel container Docker non si fa nulla.
"""

from __future__ import annotations

import contextlib
import logging
import os
import stat
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from .desktop_icon import ICON_NAME, _data_home

log = logging.getLogger("selecta")

DESKTOP_FILENAME = "selecta.desktop"
MARKER_KEY = "X-Selecta-Launcher"
MARKER_LINE = f"{MARKER_KEY}=true"
EXECUTABLE_NAME = "selecta"
REFRESH_TIMEOUT = 8.0  # secondi per ogni comando di aggiornamento dei menu
ACTIONS = ("install", "decline", "remove")

# Una sola operazione alla volta sulla voce (endpoint, avvio).
_LOCK = threading.Lock()


class LauncherError(Exception):
    """Errore con un messaggio in inglese per l'utente, senza percorsi. `kind` per l'API."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def applications_dir() -> Path:
    return _data_home() / "applications"


def entry_path() -> Path:
    return applications_dir() / DESKTOP_FILENAME


# ---------- eseguibile ----------


def _runnable(path: Path) -> bool:
    try:
        return path.is_file() and os.access(path, os.X_OK)
    except OSError:
        return False


def find_executable() -> Path | None:
    """Percorso assoluto del comando `selecta` in uso, o None se non si trova.

    - Eseguibile PyInstaller: il file `selecta` reale (link risolti) accanto a `_internal`.
    - pip/pipx: lo script `selecta` con cui è stato avviato questo processo (`sys.argv[0]`),
      altrimenti quello installato accanto all'interprete in uso (stesso ambiente). Non si
      cerca nel PATH: potrebbe essere un'altra installazione.
    In ogni caso il file deve esistere ed essere eseguibile.
    """
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        if exe.name == EXECUTABLE_NAME and (exe.parent / "_internal").is_dir() and _runnable(exe):
            return exe
        return None
    candidates = []
    argv0 = sys.argv[0] if sys.argv else ""
    if argv0 and os.path.basename(argv0) == EXECUTABLE_NAME:
        candidates.append(Path(os.path.abspath(argv0)))
    if sys.executable:
        candidates.append(Path(os.path.abspath(sys.executable)).parent / EXECUTABLE_NAME)
    for path in candidates:
        if _runnable(path):
            return path
    return None


# ---------- contenuto ----------


def _check_path_text(path: str) -> None:
    if not os.path.isabs(path):
        raise LauncherError("launcher_failed", "The Selecta executable path is not absolute.")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in path):
        raise LauncherError(
            "launcher_failed", "The Selecta executable path contains control characters."
        )
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        raise LauncherError(
            "launcher_failed", "The Selecta executable path is not valid UTF-8."
        ) from None


def exec_value(path: str) -> str:
    """Valore di `Exec=` per un solo argomento, secondo la Desktop Entry Specification.

    1. argomento tra virgolette doppie; dentro, `"`, `` ` ``, `$` e `\\` con `\\` davanti;
    2. `%` -> `%%` (codici di campo);
    3. escape delle stringhe del file: ogni `\\` diventa `\\\\` (quindi un `\\` letterale nel
       percorso si scrive con quattro).
    """
    _check_path_text(path)
    quoted = '"' + "".join("\\" + ch if ch in '"`$\\' else ch for ch in path) + '"'
    return quoted.replace("%", "%%").replace("\\", "\\\\")


def render(executable: Path) -> str:
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.5\n"
        "Name=Selecta\n"
        "GenericName=Photo culling\n"
        "Comment=Local AI photo culling: opens in your browser\n"
        f"Exec={exec_value(str(executable))}\n"
        f"Icon={ICON_NAME}\n"
        "Terminal=false\n"
        "Categories=Graphics;Photography;\n"
        "StartupNotify=false\n"
        f"{MARKER_LINE}\n"
    )


# Spazi che GLib (g_ascii_isspace) toglie intorno a chiavi e valori: solo ASCII.
_ASCII_SPACE = " \t\n\r\v\f"


def _entry_keys(text: str) -> dict[str, str]:
    """Chiavi del gruppo [Desktop Entry] (le traduzioni `Chiave[xx]` restano separate).

    Le righe si dividono SOLO su «\\n» (con un «\\r» finale tolto), come GLib e KDE:
    `str.splitlines()` spezzerebbe anche su U+2028, U+0085, VT, FF, FS..., e una voce altrui con
    `Comment=x<U+2028>X-Selecta-Launcher=true` sembrerebbe nostra.
    """
    out: dict[str, str] = {}
    group = None
    for raw in text.split("\n"):
        line = raw.removesuffix("\r").strip(_ASCII_SPACE)
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            group = line[1:-1]
            continue
        if group == "Desktop Entry" and "=" in line:
            key, value = line.split("=", 1)
            out[key.strip(_ASCII_SPACE)] = value.strip(_ASCII_SPACE)  # vince l'ultima, come GLib
    return out


def is_ours(text: str) -> bool:
    return _entry_keys(text).get(MARKER_KEY) == "true"


# ---------- file ----------


def _lstat(path: Path) -> os.stat_result | None:
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def _refuse_link(path: Path) -> os.stat_result | None:
    """lstat della destinazione; errore se è un collegamento simbolico o non è un file."""
    st = _lstat(path)
    if st is None:
        return None
    if stat.S_ISLNK(st.st_mode):
        raise LauncherError(
            "launcher_symlink",
            "The applications menu entry is a symbolic link: Selecta does not follow it. "
            "Remove the link by hand and try again.",
        )
    if not stat.S_ISREG(st.st_mode):
        raise LauncherError(
            "launcher_failed", "The applications menu entry exists but is not a regular file."
        )
    return st


def read_entry(path: Path | None = None) -> str | None:
    """Testo della voce esistente (None se manca), letto senza seguire link."""
    path = path or entry_path()
    if _refuse_link(path) is None:
        return None
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise LauncherError(
            "launcher_failed", f"Could not read the menu entry ({exc.__class__.__name__})."
        ) from None
    with os.fdopen(fd, "rb") as fh:
        return fh.read(1 << 20).decode("utf-8", "replace")


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _refuse_link(path)
    # mkstemp usa O_CREAT|O_EXCL: non segue link e non riusa file esistenti.
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".selecta-", suffix=".desktop.tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fchmod(fh.fileno(), 0o644)
            os.fsync(fh.fileno())
        _refuse_link(path)  # di nuovo, subito prima: os.replace sostituirebbe il link stesso
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def refresh_menus(folder: Path) -> None:
    """Aggiorna le cache dei menu, se gli strumenti ci sono. Errori e tempi scaduti ignorati."""
    from .browser import clean_env, which_absolute

    env = clean_env()  # senza LD_LIBRARY_PATH dell'eseguibile PyInstaller (browser.py)
    commands: list[list[str]] = []
    if exe := which_absolute("update-desktop-database", env):
        commands.append([exe, str(folder)])
    kbuild = which_absolute("kbuildsycoca6", env) or which_absolute("kbuildsycoca5", env)
    if kbuild:
        commands.append([kbuild])
    for argv in commands:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                argv,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=REFRESH_TIMEOUT,
                check=False,
                close_fds=True,
            )


def _ensure_icon() -> None:
    """Icone nel tema dell'utente. Solo dentro `install()`, cioè con il consenso: anche per
    pip/pipx, dove le icone stanno nel pacchetto (`desktop_icon.packaged_icons_dir`)."""
    from .desktop_icon import install as install_icon

    with contextlib.suppress(Exception):
        install_icon(with_consent=True)  # un errore non ferma la voce del menu


SAFE_LOCATION_HINT = "Move Selecta to your home folder (for example ~/Applications) and try again."


def location_problem(path: Path, lstat=os.lstat, uid: int | None = None) -> str | None:
    """Perché il percorso (risolto) dell'eseguibile non è sicuro per una voce del menu, o None.

    Una voce del menu esegue quel file a ogni clic: se lui o una cartella che lo contiene può
    essere sostituito da un altro utente, la voce eseguirebbe il suo programma. Si rifiuta se
    il file o un antenato:
    (a) è una cartella con sticky bit (/tmp, /var/tmp, /dev/shm: chiunque vi crea file);
    (b) non appartiene all'utente o a root;
    (c) è scrivibile dal gruppo o da altri.
    Un collegamento simbolico non ha bit di modo propri (sempre 0777): per lui si controlla solo
    il proprietario; conta la cartella che lo contiene, controllata come le altre.
    `lstat` e `uid` si sostituiscono nei test.
    """
    uid = os.getuid() if uid is None else uid
    for item in (path, *path.parents):
        try:
            st = lstat(item)
        except OSError:
            return "cannot be checked"
        if stat.S_ISDIR(st.st_mode) and st.st_mode & stat.S_ISVTX:
            return "is inside a shared temporary folder"
        if st.st_uid not in (uid, 0):
            return "is inside a folder that belongs to another user"
        if not stat.S_ISLNK(st.st_mode) and st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            return "is inside a folder that other users can write to"
    return None


def check_location(exe: Path) -> None:
    """Errore `launcher_unsafe_location` se il percorso non è sicuro (location_problem),
    `launcher_bad_path` se contiene `%` (GNOME non carica la voce, anche con l'escape `%%`).

    Si controllano il percorso risolto e gli antenati di quello NON risolto: `Exec` contiene il
    secondo, e un collegamento dentro una cartella condivisa (es. /tmp/link -> ~/Apps) potrebbe
    essere sostituito da un altro utente anche se il bersaglio è sicuro."""
    resolved = Path(os.path.realpath(exe))
    lexical = Path(os.path.abspath(exe))
    if "%" in str(exe) or "%" in str(resolved):
        raise LauncherError(
            "launcher_bad_path",
            "The path of the Selecta executable contains a % sign, which some desktops do not "
            "accept in a menu entry: rename the folder without % and try again.",
        )
    reason = location_problem(resolved)
    if reason is None and lexical.parent != lexical:
        reason = location_problem(lexical.parent)
    if reason is not None:
        raise LauncherError(
            "launcher_unsafe_location",
            f"The Selecta executable {reason}, so a menu entry pointing to it would not be "
            f"safe. {SAFE_LOCATION_HINT}",
        )


def install(executable: Path | None = None) -> Path:
    """Scrive (o riscrive) la voce del menu. Restituisce il percorso del file."""
    if not is_linux():
        raise LauncherError("launcher_unsupported", "The applications menu entry is Linux only.")
    exe = executable or find_executable()
    if exe is None:
        raise LauncherError(
            "launcher_no_executable",
            "Could not find the selecta executable in use: no menu entry was written.",
        )
    check_location(exe)  # prima di toccare il disco
    text = render(exe)  # prima di toccare il disco: un percorso non valido non scrive nulla
    target = entry_path()
    current = read_entry(target)
    if current is not None and not is_ours(current):
        raise LauncherError(
            "launcher_not_ours",
            "An applications menu entry named selecta.desktop already exists and was not "
            "created by Selecta: it was left untouched.",
        )
    _ensure_icon()
    try:
        _write_atomic(target, text)
    except OSError as exc:
        raise LauncherError(
            "launcher_failed", f"Could not write the menu entry ({exc.__class__.__name__})."
        ) from None
    refresh_menus(target.parent)
    log.info("launcher installed")
    return target


def uninstall() -> bool:
    """Rimuove la voce se è di Selecta. False se non c'era; errore se è di altri."""
    if not is_linux():
        raise LauncherError("launcher_unsupported", "The applications menu entry is Linux only.")
    target = entry_path()
    current = read_entry(target)
    if current is None:
        return False
    if not is_ours(current):
        raise LauncherError(
            "launcher_not_ours",
            f"The applications menu entry was not created by Selecta (no {MARKER_LINE}): "
            "it was left untouched.",
        )
    try:
        os.unlink(target)  # unlink non segue link; e _refuse_link li ha già esclusi
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise LauncherError(
            "launcher_failed", f"Could not remove the menu entry ({exc.__class__.__name__})."
        ) from None
    refresh_menus(target.parent)
    log.info("launcher removed")
    return True


# ---------- stato in config.toml ----------


def set_state(state: str):
    """Salva `[app] launcher` rileggendo config.toml sotto il blocco comune. Restituisce la
    configurazione salvata."""
    from .config import CONFIG_LOCK, LAUNCHER_STATES, load_config, save_config

    if state not in LAUNCHER_STATES:
        raise ValueError("unknown launcher state")
    with CONFIG_LOCK:
        cfg = load_config()
        if cfg.app.launcher != state:
            cfg.app.launcher = state
            save_config(cfg)
    return cfg


def supported(desktop_host: bool) -> bool:
    """Si può offrire la voce: Linux, comando `selecta` (non Docker: `desktop_host` falso,
    lo stesso criterio che spegne la chiusura automatica) ed eseguibile trovato."""
    return desktop_host and is_linux() and find_executable() is not None


def status(desktop_host: bool, state: str) -> dict:
    return {"supported": supported(desktop_host), "state": state}


def apply_action(action: str) -> str:
    """Azione dalla pagina (nessun dato del client oltre al nome). Restituisce il nuovo stato."""
    from .config import load_config

    with _LOCK:
        if action == "install":
            load_config()  # prima di scrivere: un config.toml rotto non lascia una voce orfana
            install()
            set_state("accepted")
            return "accepted"
        if action == "decline":
            set_state("declined")
            return "declined"
        if action == "remove":
            uninstall()
            set_state("declined")
            return "declined"
    raise ValueError("unknown action")


def sync_at_startup() -> None:
    """All'avvio del comando `selecta` su Linux, se l'utente aveva accettato:
    - voce nostra con un Exec diverso dal percorso attuale (archivio spostato, nuova versione
      estratta altrove): si riscrive;
    - voce cancellata a mano: non si ricrea e non si chiede più (stato «declined»);
    - voce di altri: non si tocca.
    Nessun errore ferma l'avvio."""
    if not is_linux():
        return
    try:
        from .config import load_config

        if load_config().app.launcher != "accepted":
            return
        with _LOCK:
            current = read_entry()
            if current is None:
                set_state("declined")
                log.info("launcher entry missing: not recreated")
                return
            if not is_ours(current):
                return
            exe = find_executable()
            if exe is None:
                return
            if _entry_keys(current).get("Exec") == exec_value(str(exe)):
                return
            check_location(exe)  # nuovo percorso non sicuro: la voce resta com'era
            _write_atomic(entry_path(), render(exe))
            refresh_menus(applications_dir())
            log.info("launcher updated")
    except Exception as exc:  # mai bloccare l'avvio; nessun percorso nel log
        log.warning("Could not check the applications menu entry (%s)", exc.__class__.__name__)


# ---------- comandi ----------


def cli_install() -> int:
    if not is_linux():
        print("--install-launcher is Linux only: nothing was written.", file=sys.stderr)
        return 1
    from .config import ConfigError, load_config

    try:
        load_config()  # prima di scrivere: un config.toml rotto non lascia una voce orfana
    except ConfigError as exc:
        print(f"Selecta was not added to the applications menu: {exc}", file=sys.stderr)
        return 1
    try:
        with _LOCK:
            path = install()
    except LauncherError as exc:
        print(f"Selecta was not added to the applications menu: {exc}", file=sys.stderr)
        return 1
    try:
        set_state("accepted")
    except Exception as exc:
        print(f"Warning: could not save the choice in config.toml ({exc})", file=sys.stderr)
    print(f"Selecta added to the applications menu: {path}")
    print("Remove it any time with: selecta --uninstall-launcher")
    return 0


def cli_uninstall() -> int:
    if not is_linux():
        print("--uninstall-launcher is Linux only: nothing was changed.", file=sys.stderr)
        return 1
    try:
        with _LOCK:
            removed = uninstall()
    except LauncherError as exc:
        print(f"Nothing removed: {exc}", file=sys.stderr)
        return 1
    try:
        set_state("declined")
    except Exception as exc:
        print(f"Warning: could not save the choice in config.toml ({exc})", file=sys.stderr)
    if removed:
        print("Selecta removed from the applications menu.")
    else:
        print("Selecta was not in the applications menu: nothing to remove.")
    return 0
