"""File RAW sintetici per i test della Fase 11 (creati al volo, niente file nel repository).

`make_raw` scrive un piccolo TIFF/DNG valido: IFD0 con un sensore CFA 16 bit non compresso,
marca e modello, EXIF (data, tempo, diaframma, ISO, obiettivo) e, a scelta, un'anteprima JPEG
incorporata in una SubIFD (come fanno le fotocamere). LibRaw (rawpy) lo legge davvero: la
stessa struttura serve sia ai test con rawpy vero sia a quelli con rawpy simulato.
"""

from __future__ import annotations

import io
import struct
from pathlib import Path

import numpy as np
from PIL import Image

# Tipi TIFF
_BYTE, _ASCII, _SHORT, _LONG, _RATIONAL, _SRATIONAL = 1, 2, 3, 4, 5, 10
_SIZES = {_BYTE: 1, _ASCII: 1, _SHORT: 2, _LONG: 4, _RATIONAL: 8, _SRATIONAL: 8}


def noise_image(seed: int, width: int, height: int) -> Image.Image:
    """Rumore con dettaglio (nitido per l'analisi locale), diverso per ogni `seed`."""
    rng = np.random.default_rng(seed)
    small = rng.integers(0, 255, size=(height // 8, width // 8, 3), dtype=np.uint8)
    return Image.fromarray(small).resize((width, height), Image.Resampling.NEAREST)


def jpeg_bytes(
    width: int,
    height: int,
    color=(200, 120, 40),
    exif: dict | None = None,
    quality: int = 80,
    img: Image.Image | None = None,
) -> bytes:
    """JPEG a tinta unita con una banda chiara (o l'immagine `img`), con EXIF facoltativo."""
    if img is None:
        img = Image.new("RGB", (width, height), color)
        band = Image.new("RGB", (max(1, width // 4), height), (240, 240, 240))
        img.paste(band, (width // 3, 0))
    buf = io.BytesIO()
    kwargs = {}
    if exif:
        e = Image.Exif()
        for k, v in exif.items():
            if k in (0x010F, 0x0110, 0x0132):
                e[k] = v
        sub = {k: v for k, v in exif.items() if k not in (0x010F, 0x0110, 0x0132)}
        if sub:
            e.get_ifd(0x8769).update(sub)
        kwargs["exif"] = e.tobytes()
    img.save(buf, "JPEG", quality=quality, **kwargs)
    return buf.getvalue()


def _pack_value(typ: int, values) -> bytes:
    if typ == _ASCII:
        data = values.encode("ascii") + b"\x00"
        return data
    if typ == _BYTE:
        return bytes(values)
    if typ == _SHORT:
        return struct.pack(f"<{len(values)}H", *values)
    if typ == _LONG:
        return struct.pack(f"<{len(values)}I", *values)
    if typ == _RATIONAL:
        return b"".join(struct.pack("<II", n, d) for n, d in values)
    if typ == _SRATIONAL:
        return b"".join(struct.pack("<ii", n, d) for n, d in values)
    raise ValueError(typ)


class _Tiff:
    """Costruttore TIFF little-endian minimo: IFD con dati esterni e blob (strisce)."""

    def __init__(self) -> None:
        self.buf = bytearray(b"II*\x00\x00\x00\x00\x00")

    def blob(self, data: bytes) -> int:
        if len(self.buf) % 2:
            self.buf += b"\x00"
        off = len(self.buf)
        self.buf += data
        return off

    def ifd(self, entries: list[tuple[int, int, object]]) -> int:
        """Scrive una IFD (voci ordinate per tag) e restituisce il suo offset."""
        packed = []
        for tag, typ, values in sorted(entries, key=lambda e: e[0]):
            data = _pack_value(typ, values)
            count = len(data) // _SIZES[typ] if typ != _ASCII else len(data)
            packed.append((tag, typ, count, data))
        # i dati più lunghi di 4 byte vanno fuori dalla IFD
        external = {}
        for tag, _typ, _count, data in packed:
            if len(data) > 4:
                external[tag] = self.blob(data)
        if len(self.buf) % 2:
            self.buf += b"\x00"
        off = len(self.buf)
        self.buf += struct.pack("<H", len(packed))
        for tag, typ, count, data in packed:
            if tag in external:
                field = struct.pack("<I", external[tag])
            else:
                field = data.ljust(4, b"\x00")
            self.buf += struct.pack("<HHI", tag, typ, count) + field
        self.buf += struct.pack("<I", 0)
        return off

    def set_first_ifd(self, off: int) -> None:
        self.buf[4:8] = struct.pack("<I", off)


def make_raw(
    path: Path,
    *,
    make: str = "Canon",
    model: str = "EOS R6",
    preview: bytes | None = None,
    preview_size: tuple[int, int] | None = None,
    sensor: tuple[int, int] = (256, 192),
    date: str | None = "2026:05:01 10:20:30",
    iso: int = 400,
    lens: str | None = "RF24-105mm F4 L IS USM",
    marker: bytes = b"",
) -> Path:
    """Scrive un DNG minimo con il nome dato (l'estensione decide il «formato» per Selecta).

    `preview`: JPEG da incorporare (None = nessuna anteprima incorporata).
    `marker`: byte aggiunti in fondo (per il rawpy simulato: `CRASH`, `HANG`, `FLIP6`).
    """
    w, h = sensor
    t = _Tiff()
    # sensore: motivo RGGB con un gradiente, 16 bit (valori fino a 4095)
    row_bytes = bytearray()
    for y in range(h):
        for x in range(w):
            base = 600 + (x * 3000) // max(1, w)
            row_bytes += struct.pack("<H", min(4095, base + (y % 2) * 200 + (x % 2) * 100))
    cfa_off = t.blob(bytes(row_bytes))

    sub_offsets: list[int] = []
    if preview is not None:
        pw, ph = preview_size or Image.open(io.BytesIO(preview)).size
        jpg_off = t.blob(preview)
        sub_offsets.append(
            t.ifd(
                [
                    (254, _LONG, [1]),
                    (256, _LONG, [pw]),
                    (257, _LONG, [ph]),
                    (258, _SHORT, [8, 8, 8]),
                    (259, _SHORT, [7]),
                    (262, _SHORT, [6]),
                    (273, _LONG, [jpg_off]),
                    (277, _SHORT, [3]),
                    (278, _LONG, [ph]),
                    (279, _LONG, [len(preview)]),
                ]
            )
        )

    exif_entries = [
        (33434, _RATIONAL, [(1, 250)]),
        (33437, _RATIONAL, [(28, 10)]),
        (34855, _SHORT, [iso]),
    ]
    if date:
        exif_entries.append((36867, _ASCII, date))
    if lens:
        exif_entries.append((42036, _ASCII, lens))
    exif_off = t.ifd(exif_entries)

    ifd0 = [
        (254, _LONG, [0]),
        (256, _LONG, [w]),
        (257, _LONG, [h]),
        (258, _SHORT, [16]),
        (259, _SHORT, [1]),
        (262, _SHORT, [32803]),
        (271, _ASCII, make),
        (272, _ASCII, model),
        (273, _LONG, [cfa_off]),
        (274, _SHORT, [1]),
        (277, _SHORT, [1]),
        (278, _LONG, [h]),
        (279, _LONG, [w * h * 2]),
        (284, _SHORT, [1]),
        (33421, _SHORT, [2, 2]),
        (33422, _BYTE, [0, 1, 1, 2]),
        (34665, _LONG, [exif_off]),
        (50706, _BYTE, [1, 4, 0, 0]),
        (50707, _BYTE, [1, 1, 0, 0]),
        (50708, _ASCII, f"{make} {model}"),
        (50717, _LONG, [4095]),
        (
            50721,
            _SRATIONAL,
            [(1, 1), (0, 1), (0, 1), (0, 1), (1, 1), (0, 1), (0, 1), (0, 1), (1, 1)],
        ),
        (50728, _RATIONAL, [(1, 2), (1, 1), (1, 2)]),
        (50778, _SHORT, [21]),
    ]
    if date:
        ifd0.append((306, _ASCII, date))
    if sub_offsets:
        ifd0.append((330, _LONG, sub_offsets))
    t.set_first_ifd(t.ifd(ifd0))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(t.buf) + marker)
    return path
