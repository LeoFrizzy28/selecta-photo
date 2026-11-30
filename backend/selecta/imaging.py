"""Lettura EXIF essenziale e creazione delle anteprime.

Gli originali sono aperti solo in lettura. Le anteprime sono JPEG con lato lungo
`thumb_size` (1024 px), orientamento EXIF già applicato, senza metadati personali (EXIF/GPS).
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PIL import ExifTags, Image, ImageOps

from .config import data_dir

PREVIEW_QUALITY = 85
# Formati JPEG accettati. «MPO» (Multi-Picture Object) è un JPEG con fotogrammi aggiuntivi
# (anteprima o seconda immagine): lo scrivono per esempio i droni DJI e molte fotocamere nei
# loro .JPG. Si usa solo il primo fotogramma, che è il JPEG normale (Fase 11: prima venivano
# rifiutati come «Not a JPEG file», anche come JPEG compagni dei RAW).
JPEG_FORMATS = frozenset({"JPEG", "MPO"})
_EXIF_IFD = 0x8769  # sotto-directory con i dati di scatto (tempo, diaframma, ISO, ...)


@dataclass
class PhotoMeta:
    taken_at: str | None = None
    camera: str | None = None
    lens: str | None = None
    shutter: str | None = None
    aperture: str | None = None
    iso: int | None = None


class UnreadableImage(Exception):
    """Il file non è un JPEG leggibile (corrotto, troncato, troppo grande)."""


def preview_dir() -> Path:
    return data_dir() / "cache" / "previews"


def preview_key(path: Path, thumb_size: int) -> str:
    """Impronta economica (percorso, dimensione, data di modifica): niente lettura del file.

    Se l'originale cambia, la chiave cambia e l'anteprima viene rifatta; se non cambia,
    l'anteprima in cache è riusata (anche da una sessione nuova sulla stessa cartella).
    """
    st = os.stat(path)
    raw = f"{path}|{st.st_size}|{st.st_mtime_ns}|{thumb_size}"
    return hashlib.sha256(raw.encode("utf-8", "surrogateescape")).hexdigest()


def preview_relpath(key: str) -> str:
    return f"cache/previews/{key[:2]}/{key}.jpg"


def _as_number(value) -> float | None:
    if isinstance(value, tuple) and len(value) == 2:  # razionale (numeratore, denominatore)
        value = value[0] / value[1] if value[1] else None
    try:
        return float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _format_shutter(value) -> str | None:
    seconds = _as_number(value)
    if seconds is None or seconds <= 0:
        return None
    if seconds >= 1:
        return f"{seconds:g}s"
    return f"1/{round(1 / seconds)}"


def _format_aperture(value) -> str | None:
    number = _as_number(value)
    return None if number is None or number <= 0 else f"f/{number:.1f}".replace(".0", "")


def _text(value) -> str | None:
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    if not isinstance(value, str):
        return None
    value = value.replace("\x00", "").strip()
    return value or None


def _format_date(value) -> str | None:
    text = _text(value)  # "2024:05:01 10:20:30" -> "2024-05-01T10:20:30"
    if not text or len(text) < 19 or text[4] != ":" or text[7] != ":":
        return None
    return f"{text[:4]}-{text[5:7]}-{text[8:10]}T{text[11:19]}"


def read_meta(img: Image.Image) -> PhotoMeta:
    """EXIF essenziale; un campo mancante o malformato resta `None`, non è un errore."""
    try:
        exif = img.getexif()
    except Exception:  # EXIF danneggiato: la foto resta valida, solo senza metadati
        return PhotoMeta()
    return meta_from_exif(exif)


def meta_from_exif(exif: Image.Exif) -> PhotoMeta:
    """Campi di `PhotoMeta` da un blocco EXIF già letto (JPEG o intestazione TIFF di un RAW)."""
    meta = PhotoMeta()
    try:
        ifd = exif.get_ifd(_EXIF_IFD)
    except Exception:
        return meta
    tag = ExifTags.Base
    make, model = _text(exif.get(tag.Make)), _text(exif.get(tag.Model))
    if model and make and not model.lower().startswith(make.lower()):
        model = f"{make} {model}"
    meta.camera = model or make
    meta.taken_at = _format_date(ifd.get(tag.DateTimeOriginal) or exif.get(tag.DateTime))
    meta.lens = _text(ifd.get(tag.LensModel))
    meta.shutter = _format_shutter(ifd.get(tag.ExposureTime))
    meta.aperture = _format_aperture(ifd.get(tag.FNumber))
    iso = ifd.get(tag.ISOSpeedRatings)
    if isinstance(iso, tuple | list):
        iso = iso[0] if iso else None
    iso = _as_number(iso)
    meta.iso = int(iso) if iso and iso > 0 else None
    return meta


def read_meta_from_file(path: Path) -> PhotoMeta:
    """Legge solo l'intestazione del file (senza decodificare i pixel)."""
    try:
        with Image.open(path) as img:
            if img.format not in JPEG_FORMATS:
                raise UnreadableImage("Not a JPEG file")
            return read_meta(img)
    except UnreadableImage:
        raise
    except Exception as exc:
        raise UnreadableImage("Cannot read image") from exc


def create_preview(path: Path, dest: Path, thumb_size: int) -> PhotoMeta:
    """Crea l'anteprima in `dest` (scrittura atomica) e restituisce l'EXIF dell'originale.

    Memoria costante: una sola immagine alla volta, decodificata già ridotta (`draft`).
    """
    return preview_from(path, dest, thumb_size)


# Fase 11: orientamento dei RAW (`sizes.flip` di LibRaw) -> trasformazione di Pillow.
_FLIP = {
    3: Image.Transpose.ROTATE_180,
    5: Image.Transpose.ROTATE_90,  # 90° in senso antiorario
    6: Image.Transpose.ROTATE_270,  # 90° in senso orario
}


def preview_from(source, dest: Path, thumb_size: int, flip: int = 0) -> PhotoMeta:
    """Anteprima da un JPEG: percorso dell'originale oppure byte già in memoria (`BytesIO`,
    l'anteprima estratta da un RAW). Decodifica ridotta (`draft`), limiti di Pillow contro le
    immagini bomba sempre attivi (`Image.MAX_IMAGE_PIXELS` non si tocca).

    `flip`: orientamento del RAW, applicato solo se il JPEG non ha un orientamento EXIF.
    """
    tmp_name = None
    try:
        with Image.open(source) as img:  # apertura in sola lettura
            if img.format not in JPEG_FORMATS:
                raise UnreadableImage("Not a JPEG file")
            meta = read_meta(img)
            icc = img.info.get("icc_profile")
            try:
                has_orientation = img.getexif().get(ExifTags.Base.Orientation, 1) != 1
            except Exception:
                has_orientation = False
            img.draft("RGB", (thumb_size, thumb_size))  # decodifica già ridotta (1/2, 1/4, 1/8)
            img.load()  # i file troncati falliscono qui
            oriented = ImageOps.exif_transpose(img)  # copia con orientamento applicato
            if not has_orientation and flip in _FLIP:
                rotated = oriented.transpose(_FLIP[flip])
                oriented.close()
                oriented = rotated
            try:
                if oriented.mode != "RGB":
                    oriented = oriented.convert("RGB")
                oriented.thumbnail((thumb_size, thumb_size), Image.Resampling.LANCZOS)
                dest.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=".tmp-", suffix=".jpg")
                with os.fdopen(fd, "wb") as fh:
                    oriented.save(fh, "JPEG", quality=PREVIEW_QUALITY, icc_profile=icc)
                os.replace(tmp_name, dest)
                tmp_name = None
            finally:
                oriented.close()
        return meta
    except UnreadableImage:
        raise
    except Exception as exc:  # Pillow: OSError, SyntaxError, DecompressionBombError, ...
        raise UnreadableImage("Cannot read image") from exc
    finally:
        if tmp_name:
            Path(tmp_name).unlink(missing_ok=True)
