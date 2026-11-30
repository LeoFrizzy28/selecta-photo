"""rawpy simulato per i test della Fase 11 (gira nel processo figlio di `selecta.raw`).

Legge i file di `raw_sintetici.make_raw` senza LibRaw e permette di provare i casi difficili:
- un file che contiene `CRASH` fa morire il processo (come un crash di LibRaw);
- un file che contiene `HANG` blocca il processo (come un ciclo infinito su dati anomali);
- un file che contiene `SPIN` occupa la CPU per sempre (ciclo infinito che consuma CPU);
- un file che contiene `NOMEM` dà `MemoryError` (limite di memoria del figlio superato);
- un file che contiene `HUGERAW` dichiara un sensore enorme (`raw_width × raw_height`) con
  un'area utile normale: il controllo della memoria di LibRaw lo deve rifiutare prima di
  `postprocess`;
- un file che non inizia con un'intestazione TIFF è «non supportato» (estensione falsa,
  file troncato).

Ogni chiamata a `postprocess` si annota (una riga JSON) nel file indicato dalla variabile
d'ambiente `FINTO_RAWPY_LOG`: i test controllano così che non si sviluppi mai a piena
risoluzione (`half_size=True`) e che non si sviluppi affatto quando c'è un'anteprima
incorporata sufficiente.
"""

from __future__ import annotations

import enum
import json
import os
import signal
import time
from collections import namedtuple

import numpy as np


class LibRawError(Exception):
    pass


class LibRawFileUnsupportedError(LibRawError):
    pass


class LibRawNoThumbnailError(LibRawError):
    pass


class ThumbFormat(enum.Enum):
    JPEG = 1
    BITMAP = 2


Thumbnail = namedtuple("Thumbnail", ["format", "data"])
ImageSizes = namedtuple("ImageSizes", ["raw_height", "raw_width", "height", "width", "flip"])

# Dimensioni simulate del sensore: piccole, così anche uno sviluppo «sbagliato» a piena
# risoluzione resta leggero, ma riconoscibile dal registro.
WIDTH, HEIGHT = 2400, 1600


def _log(entry: dict) -> None:
    target = os.environ.get("FINTO_RAWPY_LOG")
    if target:
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")


class RawPy:
    def __init__(self, data: bytes) -> None:
        self.data = data
        flip = 6 if b"FLIP6" in data else 0
        raw_h, raw_w = (60_000, 60_000) if b"HUGERAW" in data else (HEIGHT, WIDTH)
        self.sizes = ImageSizes(raw_h, raw_w, HEIGHT, WIDTH, flip)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self) -> None:
        pass

    def extract_thumb(self):
        start = self.data.find(b"\xff\xd8\xff")
        if start < 0:
            raise LibRawNoThumbnailError("no thumbnail")
        end = self.data.find(b"\xff\xd9", start)
        if end < 0:
            raise LibRawNoThumbnailError("no thumbnail")
        _log({"op": "extract_thumb"})
        return Thumbnail(ThumbFormat.JPEG, self.data[start : end + 2])

    def postprocess(self, **kwargs):
        _log({"op": "postprocess", **{k: v for k, v in kwargs.items() if k != "user_flip"}})
        half = bool(kwargs.get("half_size"))
        h, w = (HEIGHT // 2, WIDTH // 2) if half else (HEIGHT, WIDTH)
        img = np.zeros((h, w, 3), dtype=np.uint8)
        img[:, :, 0] = 30
        img[:, :, 1] = 160
        img[:, :, 2] = 90
        return img


def imread(path):
    with open(path, "rb") as fh:
        data = fh.read()
    if b"CRASH" in data:
        os.kill(os.getpid(), signal.SIGKILL)  # muore come un crash del codice nativo
    if b"HANG" in data:
        time.sleep(3600)
    if b"SPIN" in data:
        while True:
            pass
    if b"NOMEM" in data:
        raise MemoryError  # come LibRaw oltre RLIMIT_AS
    if data[:4] not in (b"II*\x00", b"MM\x00*"):
        raise LibRawFileUnsupportedError("unsupported")
    return RawPy(data)
