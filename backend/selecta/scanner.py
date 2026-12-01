"""Scansione di una cartella alla ricerca di JPEG e RAW (sola lettura).

Fase 11: i RAW (estensioni in `raw.RAW_EXTENSIONS`) si elencano solo se `rawpy` è installato
(`include_raw`); `pair_photos` unisce un RAW e un JPEG con lo stesso nome nella stessa
cartella in una sola foto (vedi `docs/raw.md`).
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from .raw import RAW_EXTENSIONS

JPEG_EXTENSIONS = {".jpg", ".jpeg"}
# Sottocartella dove Selecta esporta la selezione: UNICA definizione del nome in tutto il backend.
# La scansione la ignora sempre, così le foto già selezionate non vengono contate due volte.
EXPORT_DIR_NAME = "Selecta_selection"
# Names used by earlier test builds for the export folder. Scanning and import still ignore
# them (with everything inside, scene subfolders included); Selecta never writes into them,
# never moves or deletes them, and never migrates their content.
LEGACY_EXPORT_DIR_NAMES = ("Selecta_selezione",)
_IGNORED_DIRS = frozenset(n.casefold() for n in (EXPORT_DIR_NAME, *LEGACY_EXPORT_DIR_NAMES))


def is_export_dir_name(name: str) -> bool:
    """Cartella di esportazione (attuale o di una versione di prova), senza distinzione tra
    maiuscole e minuscole: la scansione non ci entra mai."""
    return name.casefold() in _IGNORED_DIRS


def _kind(entry: os.DirEntry, include_raw: bool) -> str | None:
    """ "jpeg", "raw" oppure None. Solo file regolari (niente collegamenti, FIFO, cartelle)."""
    name = entry.name
    if name.startswith("."):  # file nascosti e "._*" di macOS
        return None
    ext = os.path.splitext(name)[1].lower()
    if ext in JPEG_EXTENSIONS:
        kind = "jpeg"
    elif include_raw and ext in RAW_EXTENSIONS:
        kind = "raw"
    else:
        return None
    return kind if entry.is_file(follow_symlinks=False) else None


def scan_jpegs(root: Path, recursive: bool = True) -> Iterator[Path]:
    """Elenca i JPEG sotto `root` (vedi `scan_photos`)."""
    return scan_photos(root, recursive, include_raw=False)


def scan_photos(root: Path, recursive: bool = True, include_raw: bool = True) -> Iterator[Path]:
    """Elenca JPEG (e RAW con `include_raw`) sotto `root`, in ordine stabile. Non segue i link
    simbolici delle cartelle e salta sempre la cartella di esportazione (`EXPORT_DIR_NAME`, anche
    con i nomi vecchi `LEGACY_EXPORT_DIR_NAMES`).

    Non apre mai i file: legge solo i nomi.
    """
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue  # sottocartella illeggibile: la saltiamo, il resto prosegue
        subdirs: list[Path] = []
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if recursive and not is_export_dir_name(entry.name):
                        subdirs.append(Path(entry.path))
                elif _kind(entry, include_raw) is not None:
                    yield Path(entry.path)
            except OSError:
                continue
        stack.extend(reversed(subdirs))  # visita le sottocartelle in ordine alfabetico


def count_jpegs_bounded(
    root: Path,
    recursive: bool,
    *,
    max_seconds: float,
    max_entries: int,
    max_count: int,
    clock: Callable[[], float] = time.monotonic,
    scandir: Callable = os.scandir,
    stop: threading.Event | None = None,
    include_raw: bool = False,
) -> tuple[int, bool]:
    """(numero di JPEG, conteggio interrotto) per la stima di New Session (Fase 9).

    A differenza di `scan_jpegs` non ordina le voci (il conteggio non ne ha bisogno) e
    controlla scadenza (orologio monotonico), numero di voci visitate (file e cartelle) e
    richiesta di interruzione **a ogni voce** e prima di aprire ogni cartella: anche una
    cartella con migliaia di sottocartelle vuote o un disco lento non superano `max_seconds`.
    Quando un limite scatta restituisce il conteggio parziale con `True`.

    Fase 11: con `include_raw` conta anche i RAW e una coppia RAW+JPEG vale una foto (stessa
    regola di `pair_photos`, cartella per cartella).
    """
    end = clock() + max_seconds
    count = visited = 0
    stack = [root]

    def over() -> bool:
        return visited >= max_entries or clock() > end or (stop is not None and stop.is_set())

    while stack:
        if over():
            return count, True
        current = stack.pop()
        stems: dict[str, list[int]] = {}  # nome senza estensione -> [RAW, JPEG] in questa cartella
        try:
            with scandir(current) as it:
                for entry in it:
                    visited += 1
                    if over():
                        return count, True
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if recursive and not is_export_dir_name(entry.name):
                                stack.append(Path(entry.path))
                        elif (kind := _kind(entry, include_raw)) is not None:
                            n = stems.setdefault(_stem_key(entry.name), [0, 0])
                            before = _photos_for(n)
                            n[0 if kind == "raw" else 1] += 1
                            count += _photos_for(n) - before
                            if count >= max_count:
                                return count, True
                    except OSError:
                        continue
        except OSError:
            continue  # sottocartella illeggibile: la saltiamo
    return count, False


def _stem_key(name: str) -> str:
    return os.path.splitext(name)[0].casefold()


def _photos_for(n: list[int]) -> int:
    """Foto che risultano da [RAW, JPEG] con lo stesso nome: 1 per una coppia esatta."""
    raws, jpegs = n
    return 1 if raws == 1 and jpegs == 1 else raws + jpegs


@dataclass
class ScanItem:
    """Una foto da importare: il file principale e, per una coppia, il JPEG compagno."""

    path: Path  # file principale (il RAW in una coppia)
    kind: str  # "jpeg" | "raw"
    companion: Path | None = None  # JPEG con lo stesso nome (solo per i RAW)
    unpaired: bool = False  # RAW con lo stesso nome di altri file: non unito, da segnalare


def pair_photos(paths: list[Path]) -> list[ScanItem]:
    """Unisce RAW e JPEG con lo stesso nome (senza estensione e senza distinzione tra
    maiuscole e minuscole) nella stessa cartella. Ordine: quello di `paths`.

    - un RAW e un JPEG: una sola foto, RAW principale e JPEG compagno;
    - più RAW con lo stesso nome (es. foto.CR2 e foto.DNG) o più JPEG (foto.jpg e foto.JPG
      su un disco che distingue le maiuscole) accanto a un RAW: nessuna unione «a caso», ogni
      file resta una foto separata e quelli coinvolti sono segnati `unpaired`;
    - nomi senza RAW: come prima della Fase 11.
    """
    groups: dict[tuple[str, str], list[Path]] = {}
    for p in paths:
        groups.setdefault((str(p.parent), _stem_key(p.name)), []).append(p)
    companion_of: dict[Path, Path] = {}
    paired_jpegs: set[Path] = set()
    unpaired: set[Path] = set()
    for members in groups.values():
        raws = [p for p in members if p.suffix.lower() in RAW_EXTENSIONS]
        if not raws or len(members) == 1:
            continue
        jpegs = [p for p in members if p not in raws]
        if len(raws) == 1 and len(jpegs) == 1:
            companion_of[raws[0]] = jpegs[0]
            paired_jpegs.add(jpegs[0])
        else:
            unpaired.update(members)
    out: list[ScanItem] = []
    for p in paths:
        if p in paired_jpegs:
            continue
        kind = "raw" if p.suffix.lower() in RAW_EXTENSIONS else "jpeg"
        out.append(ScanItem(p, kind, companion_of.get(p), p in unpaired))
    return out
