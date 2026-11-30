#!/usr/bin/env python3
"""Prova di lettura degli XMP di Selecta in darktable (criterio 1 della Fase 10, C4).

Uso:
    python scripts/prova_xmp_darktable.py <cartella_vuota_o_nuova> [--darktable]

Crea nella cartella due sottocartelle, `full` (foto.jpg.xmp) e `adobe` (foto.xmp), ciascuna
con quattro JPEG sintetici e il loro XMP scritto con lo stesso codice dell'app
(`selecta.xmp.render` e `XMP_MARKS`): una foto per ogni caso della mappatura.

Controlli:
- sempre: ogni XMP si rilegge con un parser XML (xmpmeta/RDF, CreatorTool, Rating, Label);
- se `exiftool` è installato: stampa Rating, Label e CreatorTool letti da exiftool;
- con `--darktable` e `darktable-cli` installato: importa ogni JPEG in una libreria darktable
  TEMPORANEA (dentro la cartella indicata, con `--configdir` separata: la libreria vera non si
  tocca, nessuna finestra) e stampa stelle ed etichetta lette da darktable.

Per la prova manuale nel programma vero: apri la sottocartella `full` (o `adobe`) con
darktable (Importa > aggiungi alla libreria) e controlla stelle ed etichette colore come
nella tabella stampata. Nessun accesso alla rete; nessuna foto dell'utente.
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from selecta.xmp import XMP_MARKS, render, xmp_name  # noqa: E402

XMP_NS = "{http://ns.adobe.com/xap/1.0/}"
# Colori di darktable nella tabella color_labels (0 = rosso, 1 = giallo, 2 = verde, ...).
DT_COLORS = {0: "Red", 1: "Yellow", 2: "Green", 3: "Blue", 4: "Purple"}


def crea(base: Path) -> None:
    for naming in ("full", "adobe"):
        d = base / naming
        d.mkdir(parents=True, exist_ok=False)
        for i, key in enumerate(XMP_MARKS):
            name = f"{key}.jpg"
            rng = np.random.default_rng(i)
            img = rng.integers(0, 255, size=(120, 160, 3), dtype=np.uint8)
            Image.fromarray(img).save(d / name, quality=85)
            target = xmp_name(name, naming)
            assert target is not None
            (d / target).write_bytes(render(XMP_MARKS[key]))


def controlla_xml(base: Path) -> None:
    for p in sorted(base.rglob("*.xmp")):
        root = ET.parse(p).getroot()
        desc = root.find(
            "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}RDF/"
            "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}Description"
        )
        assert root.tag == "{adobe:ns:meta/}xmpmeta" and desc is not None, p
        v = {k.removeprefix(XMP_NS): x for k, x in desc.attrib.items() if k.startswith(XMP_NS)}
        print(f"XML ok  {p.relative_to(base)}: {v}")


def exiftool(base: Path) -> None:
    exe = shutil.which("exiftool")
    if exe is None:
        print("exiftool non installato: controllo saltato")
        return
    for p in sorted(base.rglob("*.xmp")):
        out = subprocess.run(  # noqa: S603
            [exe, "-s", "-XMP:Rating", "-XMP:Label", "-XMP:CreatorTool", str(p)],
            capture_output=True,
            text=True,
            check=False,
        )
        print(f"exiftool {p.relative_to(base)}: {' | '.join(out.stdout.split(chr(10)))}")


def darktable(base: Path) -> None:
    exe = shutil.which("darktable-cli")
    if exe is None:
        print("darktable-cli non installato: controllo saltato")
        return
    for naming in ("full", "adobe"):
        lib = base / f"darktable-{naming}.db"
        cfg = base / f"darktable-config-{naming}"
        out = base / f"darktable-out-{naming}"
        cfg.mkdir()
        out.mkdir()
        for jpg in sorted((base / naming).glob("*.jpg")):
            subprocess.run(  # noqa: S603
                [
                    exe,
                    str(jpg),
                    str(out),
                    "--core",
                    "--library",
                    str(lib),
                    "--configdir",
                    str(cfg),
                    "--conf",
                    "write_sidecar_files=never",
                ],
                capture_output=True,
                timeout=300,
                check=False,
            )
        conn = sqlite3.connect(lib)
        labels: dict[int, list[str]] = {}
        for imgid, color in conn.execute("SELECT imgid, color FROM color_labels"):
            labels.setdefault(imgid, []).append(DT_COLORS.get(color, str(color)))
        print(f"\ndarktable, naming «{naming}»: file, atteso, letto")
        ok = True
        for imgid, filename, rating in conn.execute(
            "SELECT id, filename, flags & 7 FROM images ORDER BY filename"
        ):
            mark = XMP_MARKS[filename.removesuffix(".jpg")]
            letto = (rating, labels.get(imgid, []))
            atteso = (mark.rating, [mark.label])
            ok &= letto == atteso
            print(f"  {filename:18} {atteso}  {letto}  {'OK' if letto == atteso else 'DIVERSO'}")
        conn.close()
        print(f"  esito «{naming}»: {'tutto corretto' if ok else 'NON corretto'}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cartella", type=Path)
    ap.add_argument("--darktable", action="store_true", help="prova con darktable-cli")
    args = ap.parse_args()
    base: Path = args.cartella
    if base.exists() and any(base.iterdir()):
        print("La cartella deve essere vuota o nuova.")
        return 2
    crea(base)
    controlla_xml(base)
    exiftool(base)
    if args.darktable:
        darktable(base)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
