"""Selettore di cartelle: elenca solo sottocartelle (mai file) per scegliere la cartella foto.

Come le sessioni, richiede la protezione CSRF (`require_same_origin`): il bind su 127.0.0.1 da
solo non basta, perché un sito aperto nel browser può chiamare il server locale. Il server
ascolta solo su 127.0.0.1 (vedi server.py) e il middleware Host rifiuta gli altri host.
"""

from __future__ import annotations

import os
import stat
import string
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query

from .security import require_same_origin

MAX_ENTRIES = 5000

router = APIRouter(prefix="/api/fs", dependencies=[Depends(require_same_origin)])


def _bad() -> HTTPException:
    return HTTPException(status_code=400, detail="Folder is not valid")


def _is_hidden(entry: os.DirEntry) -> bool:
    if entry.name.startswith("."):
        return True
    try:
        attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 0x2))


def _roots() -> list[dict]:
    """Radici: le unità su Windows, `/` altrove."""
    if os.name == "nt":
        drives = [f"{c}:\\" for c in string.ascii_uppercase if os.path.exists(f"{c}:\\")]
        return [{"name": d, "path": d} for d in drives]
    return [{"name": "/", "path": "/"}]


def _parent(path: Path) -> str | None:
    parent = path.parent
    return None if parent == path else str(parent)


@router.get("/browse")
def browse(path: str | None = Query(default=None, max_length=4096), hidden: bool = False) -> dict:
    if path is None or path == "":
        if os.name == "nt":
            return {"path": "", "parent": None, "entries": _roots()}
        path = "/"
    if "\x00" in path:
        raise _bad()
    try:
        path.encode("utf-8")
        p = Path(path)
        if not p.is_absolute():
            raise _bad()
        resolved = Path(os.path.realpath(p))
        entries: list[dict] = []
        with os.scandir(resolved) as it:
            for entry in it:
                if not hidden and _is_hidden(entry):
                    continue
                try:
                    if not entry.is_dir():  # segue i link simbolici; i file sono esclusi
                        continue
                    child = str(resolved / entry.name)
                    child.encode("utf-8")
                except (OSError, UnicodeError):
                    continue
                entries.append({"name": entry.name, "path": child})
                if len(entries) >= MAX_ENTRIES:
                    break
    except HTTPException:
        raise
    except (OSError, ValueError, UnicodeError):  # permessi, non esiste, non è una cartella...
        raise _bad() from None
    entries.sort(key=lambda e: e["name"].lower())
    return {"path": str(resolved), "parent": _parent(resolved), "entries": entries}
