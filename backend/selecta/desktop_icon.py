"""Icona di Selecta per il gestore di file su Linux (Fase 12).

`selecta.desktop` sta nell'archivio estratto in una cartella qualsiasi: il campo `Icon=` vuole un
percorso assoluto (sconosciuto prima dell'estrazione) oppure un nome del tema di icone. Il
`.desktop` usa il nome `io.github.leofrizzy28.selecta` e l'eseguibile, a ogni avvio da Linux,
copia il logo dell'archivio nel tema dell'utente (`$XDG_DATA_HOME/icons/hicolor`, di solito
`~/.local/share/icons/hicolor`): dal primo avvio in poi Dolphin, GNOME e i menu mostrano il
logo, senza comandi. Si scrive solo se il file manca o è diverso; un errore non ferma l'avvio.

Le icone hanno una sola fonte nel repository, `backend/selecta/icons` (dati del pacchetto: sono
anche nella wheel). Con pip/pipx non si copiano all'avvio: solo quando l'utente aggiunge Selecta
al menu (`launcher.install`, con consenso: `with_consent=True`), prendendole dal pacchetto.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

log = logging.getLogger("selecta")

ICON_NAME = "io.github.leofrizzy28.selecta"
# file dell'archivio -> cartella del tema hicolor
ICON_FILES = (("selecta.svg", "scalable/apps", ".svg"), ("selecta.png", "256x256/apps", ".png"))


def _data_home() -> Path:
    value = os.environ.get("XDG_DATA_HOME", "")
    return Path(value) if os.path.isabs(value) else Path.home() / ".local" / "share"


def packaged_icons_dir() -> Path:
    """Cartella delle icone dentro il pacchetto `selecta` (pip/pipx e sorgenti)."""
    return Path(__file__).resolve().parent / "icons"


def install(app_dir: Path | None = None, with_consent: bool = False) -> list[Path]:
    """Copia le icone nel tema dell'utente; restituisce i file scritti. Solo Linux.

    - eseguibile PyInstaller: a ogni avvio, dalle icone accanto al binario;
    - pip/pipx: solo con `with_consent` (voce del menu), dalle icone del pacchetto.
    """
    if sys.platform != "linux":
        return []
    if getattr(sys, "frozen", False):
        src_dir = app_dir or Path(sys.executable).resolve().parent
    elif with_consent:
        src_dir = app_dir or packaged_icons_dir()
    else:
        return []
    written = []
    for name, sub, ext in ICON_FILES:
        src = src_dir / name
        dst = _data_home() / "icons" / "hicolor" / sub / f"{ICON_NAME}{ext}"
        try:
            data = src.read_bytes()
            if dst.is_file() and dst.read_bytes() == data:
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, dst)
            written.append(dst)
        except OSError as exc:
            log.warning("Could not install the desktop icon (%s)", exc.__class__.__name__)
            return written
    if written:
        log.info("Desktop icon installed in the user's icon theme")
    return written
