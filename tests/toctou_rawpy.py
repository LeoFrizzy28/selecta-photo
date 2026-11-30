"""rawpy vero, ma `imread` simula una corsa vinta tra il controllo e l'apertura.

Adattato dalle prove del controllo C3 della Fase 11 (`modulo_toctou.py`). Dopo i controlli del
figlio e prima che LibRaw apra il file, il RAW della cartella (`TOCTOU_ORIG`) viene sostituito
da un collegamento simbolico verso un'immagine fuori dalla cartella (`TOCTOU_TARGET`). Se il
figlio passa a LibRaw lo stesso file che ha aperto e controllato, l'immagine esterna non si legge.
"""

from __future__ import annotations

import os

import rawpy

ThumbFormat = rawpy.ThumbFormat


def imread(path):
    orig, target = os.environ["TOCTOU_ORIG"], os.environ["TOCTOU_TARGET"]
    if not os.path.islink(orig):
        os.unlink(orig)
        os.symlink(target, orig)
    return rawpy.imread(path)
