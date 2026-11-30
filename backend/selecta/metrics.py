"""Metriche tecniche locali (Fase 4): nitidezza, mosso, esposizione, hash percettivo.

Tutte le funzioni lavorano su un'immagine in scala di grigi (`numpy.uint8`) già portata a un
lato lungo fisso (`MetricsConfig.analysis_size`, vedi `load_gray`): così i valori non dipendono
dalla dimensione dell'anteprima. Qui non ci sono soglie: le metriche restituiscono numeri grezzi;
la classificazione (sfocata, mossa, bruciata, ...) sta in `defects.py` e usa le soglie di
`config.toml`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

NORMALIZE_SIGMA = 1.0  # sfocatura fissa applicata dopo il ridimensionamento (px a scala di analisi)
HASH_SIZE = 8  # lato del blocco DCT usato per l'hash percettivo (8x8 = 64 bit)
PHASH_SIDE = 32  # lato della miniatura su cui si calcola la DCT dell'hash percettivo
SIGNATURE_SIDE = 64  # lato della miniatura usata per la verifica dei duplicati sui pixel
# Versione dell'algoritmo: le metriche salvate con una versione diversa si ricalcolano.
# 2 = contrasto normalizzato, nitidezza sulle zone migliori, mosso sul dettaglio fine,
#     firma 64x64.
METRICS_VERSION = 2
SHARPNESS_GRID = 8  # la nitidezza si valuta su una griglia 8x8 di zone
MOTION_GRID = 4  # il mosso si valuta su una griglia 4x4 di zone
MOTION_HIGHPASS_SIGMA = 1.5  # il mosso si misura sul dettaglio più fine di questa scala (px)


class UnreadablePreview(Exception):
    """L'anteprima non si decodifica (file mancante o danneggiato)."""


@dataclass
class Metrics:
    sharpness: float
    motion_ratio: float | None  # mediana del rapporto min/max tra direzioni (None = non valutabile)
    motion_agreement: float | None  # accordo sulla direzione più debole (media circolare, 0-1)
    mean_luma: float  # luminosità media 0-1
    histogram: bytes  # istogramma a 256 livelli (uint32 little-endian): le quote si leggono dopo
    phash: int  # hash percettivo a 64 bit
    signature: bytes  # miniatura 32x32 in grigi (1024 byte)


def load_gray(path: Path, size: int) -> np.ndarray:
    """Legge l'anteprima dal disco e la passa a `decode_gray`.

    Lettura in memoria (`np.fromfile`) per non dipendere dalla codifica dei percorsi.
    """
    try:
        data = np.fromfile(path, dtype=np.uint8)
    except (OSError, ValueError):
        raise UnreadablePreview from None
    return decode_gray(data, size)


def decode_gray(data: np.ndarray, size: int) -> np.ndarray:
    """Decodifica un JPEG in grigi e porta il lato lungo a `size` px (qualunque sia l'origine)."""
    try:
        img = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    except cv2.error:
        raise UnreadablePreview from None
    if img is None or img.size == 0:
        raise UnreadablePreview
    h, w = img.shape
    scale = size / max(h, w)
    new = (max(8, round(w * scale)), max(8, round(h * scale)))
    if new != (w, h):
        interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
        img = cv2.resize(img, new, interpolation=interp)
    return img


def normalize_contrast(gray: np.ndarray, max_gain: float) -> np.ndarray:
    """Porta i livelli tra il 1° e il 99° percentile su tutta la scala 0-255 (float32).

    Nitidezza e mosso misurano i gradienti, che scalano con il contrasto: senza questo passo
    una foto a fuoco ma scura o sottoesposta (livelli compressi in 0-30) avrebbe gradienti
    piccoli e risulterebbe «sfocata». I percentili (invece di minimo e massimo) ignorano i
    pochi pixel estremi (riflessi, pixel caldi). Il guadagno è limitato a `max_gain` per non
    trasformare in «dettaglio» il rumore di un'immagine quasi piatta (nebbia, muro bianco).
    """
    g = gray.astype(np.float32)
    lo, hi = np.percentile(g, (1, 99))
    span = float(hi - lo)
    if span < 1.0:
        return g
    return (g - float(lo)) * min(255.0 / span, max_gain)


def sharpness(
    gray: np.ndarray,
    center_only: bool = False,
    center_fraction: float = 0.5,
    top_fraction: float = 0.15,
) -> float:
    """Nitidezza: varianza del Laplaciano nelle zone più dettagliate (più alta = più nitida).

    `gray` è già normalizzata nel contrasto (`normalize_contrast`). L'immagine (o la sola zona
    centrale, se richiesto) si divide in una griglia `SHARPNESS_GRID` x `SHARPNESS_GRID`; si
    calcola la varianza del Laplaciano di ogni zona e si fa la media della quota
    `top_fraction` di zone con il valore più alto. Così conta dove c'è il soggetto a fuoco:
    un aereo nitido su un grande cielo liscio, o un ritratto con lo sfondo sfocato, non
    risultano «sfocati» per colpa delle zone vuote.

    Prima del Laplaciano si applica una sfocatura fissa (`NORMALIZE_SIGMA`): il ricampionamento
    "area" liscia di più o di meno a seconda del fattore di riduzione, e senza questo passo la
    stessa scena darebbe valori diversi da anteprime di dimensioni diverse.
    """
    gray = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), NORMALIZE_SIGMA)
    if center_only:
        h, w = gray.shape
        ch, cw = max(8, int(h * center_fraction)), max(8, int(w * center_fraction))
        top, left = (h - ch) // 2, (w - cw) // 2
        gray = gray[top : top + ch, left : left + cw]
    lap = cv2.Laplacian(gray, cv2.CV_32F).astype(np.float64)
    grid = SHARPNESS_GRID if min(lap.shape) >= SHARPNESS_GRID * 4 else 1
    h, w = lap.shape
    h, w = h - h % grid, w - w % grid
    tiles = lap[:h, :w].reshape(grid, h // grid, grid, w // grid).var(axis=(1, 3)).ravel()
    k = max(1, round(len(tiles) * top_fraction))
    return float(np.sort(tiles)[-k:].mean())


def _tile_tensors(gray: np.ndarray) -> np.ndarray:
    """Tensore di struttura medio di ogni zona della griglia: righe (Jxx, Jyy, Jxy).

    L'energia dei bordi nella direzione θ è `Jxx·cos²θ + Jyy·sin²θ + 2·Jxy·sinθ·cosθ`: è
    esatta per ogni angolo (gradienti di Sobel), quindi un mosso in diagonale pesa come uno
    orizzontale. Con differenze semplici a 0°/45°/90°/135° il dettaglio fine in diagonale
    risultava sottostimato.
    """
    g = gray.astype(np.float32)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3) / 8
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3) / 8
    grid = MOTION_GRID
    h, w = g.shape
    h, w = h - h % grid, w - w % grid
    out = np.empty((grid * grid, 3), dtype=np.float64)
    for k, prod in enumerate((gx * gx, gy * gy, gx * gy)):
        out[:, k] = prod[:h, :w].reshape(grid, h // grid, grid, w // grid).mean(axis=(1, 3)).ravel()
    return out


def motion_blur(
    gray: np.ndarray, min_detail: float, min_tiles: int
) -> tuple[float | None, float | None]:
    """Mosso: (rapporto mediano min/max dell'energia direzionale, accordo sulla direzione).

    Si misura sul dettaglio fine (`gray` meno la sua versione sfocata con sigma
    `MOTION_HIGHPASS_SIGMA`): i gradienti lisci (cielo sfumato, vignettatura, prato in ombra)
    spariscono e non vengono scambiati per una direzione. La sfocatura di fuoco cancella il
    dettaglio fine in tutte le direzioni (le zone restano sotto `min_detail` e non contano);
    il mosso lo cancella solo lungo la direzione del movimento.

    Per ogni zona l'energia in funzione dell'angolo è `a + b·cos2θ + c·sin2θ` (dal tensore di
    struttura): il rapporto min/max è `(a-r)/(a+r)` con `r = √(b²+c²)` e la direzione più
    debole è un angolo continuo, quindi un mosso in diagonale non si divide tra due direzioni
    vicine. L'accordo è la media circolare (lunghezza del vettore medio, 0-1) degli angoli
    doppi delle zone: 1 = tutte la stessa direzione. Con meno di `min_tiles` zone dettagliate
    il mosso non si giudica (`None, None`).
    """
    g = gray.astype(np.float32)
    detail = g - cv2.GaussianBlur(g, (0, 0), MOTION_HIGHPASS_SIGMA)
    t = _tile_tensors(detail)
    a = (t[:, 0] + t[:, 1]) / 2
    b = (t[:, 0] - t[:, 1]) / 2
    c = t[:, 2]
    r = np.hypot(b, c)
    keep = (a + r) >= min_detail  # energia nella direzione più forte
    if int(keep.sum()) < max(1, min_tiles):
        return None, None
    a, b, c, r = a[keep], b[keep], c[keep], r[keep]
    ratios = np.clip((a - r) / (a + r), 0.0, 1.0)
    # Direzione più debole: dove a + b·cos2θ + c·sin2θ è minima, cioè 2θ opposto a (b, c).
    unit = -(b + 1j * c) / np.maximum(r, 1e-12)
    unit[r <= 0] = 0
    return float(np.median(ratios)), float(abs(unit.mean()))


def histogram(gray: np.ndarray) -> np.ndarray:
    """Istogramma a 256 livelli (conteggi dei pixel)."""
    return np.bincount(gray.ravel(), minlength=256).astype("<u4")


def histogram_to_bytes(hist: np.ndarray) -> bytes:
    return hist.astype("<u4").tobytes()


def exposure_shares(
    hist_blob: bytes, highlight_level: int, shadow_level: int
) -> tuple[float, float]:
    """(quota di pixel bruciati, quota di ombre chiuse) dall'istogramma salvato.

    Bruciati: livello >= `highlight_level`; ombre chiuse: livello <= `shadow_level`. Si calcolano
    alla lettura, così le soglie di `config.toml` valgono subito senza rifare l'analisi.
    """
    if len(hist_blob) != 256 * 4:  # blob assente o danneggiato: nessun giudizio
        return 0.0, 0.0
    hist = np.frombuffer(hist_blob, dtype="<u4").astype(np.float64)
    total = hist.sum()
    if total <= 0:
        return 0.0, 0.0
    return float(hist[highlight_level:].sum() / total), float(
        hist[: shadow_level + 1].sum() / total
    )


def _small(gray: np.ndarray, side: int) -> np.ndarray:
    return cv2.resize(gray, (side, side), interpolation=cv2.INTER_AREA)


def signature(gray: np.ndarray) -> bytes:
    """Miniatura 64x64 in grigi: serve a verificare i candidati duplicati sui pixel."""
    return _small(gray, SIGNATURE_SIDE).tobytes()


def phash(gray: np.ndarray) -> int:
    """Hash percettivo a 64 bit: DCT di una miniatura 32x32, bit = coefficiente > mediana."""
    small = _small(gray, PHASH_SIDE).astype(np.float32)
    low = cv2.dct(small)[:HASH_SIZE, :HASH_SIZE].ravel()
    # Il coefficiente DC (luminosità media) è escluso dalla mediana: dominerebbe il confronto.
    median = np.median(low[1:])
    bits = low > median
    value = 0
    for b in bits:
        value = (value << 1) | int(b)
    return value


def compute(gray: np.ndarray, cfg) -> Metrics:
    """Tutte le metriche di una foto; `cfg` è una `MetricsConfig`."""
    norm = normalize_contrast(gray, cfg.contrast_max_gain)  # solo per nitidezza e mosso
    ratio, agreement = motion_blur(norm, cfg.motion_min_detail, cfg.motion_min_tiles)
    hist = histogram(gray)
    mean = float((hist * np.arange(256)).sum() / hist.sum() / 255.0)
    return Metrics(
        sharpness=sharpness(
            norm,
            cfg.sharpness_center_only,
            cfg.sharpness_center_fraction,
            cfg.sharpness_top_fraction,
        ),
        motion_ratio=ratio,
        motion_agreement=agreement,
        mean_luma=mean,
        histogram=histogram_to_bytes(hist),
        phash=phash(gray),
        signature=signature(gray),
    )


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def find_duplicates(
    items: list[tuple[int, int, bytes]], max_distance: int, max_pixel_diff: int
) -> dict[int, int]:
    """Gruppi di duplicati: `{photo_id: id del gruppo}` solo per le foto con almeno un gemello.

    Due foto sono «vicine» se l'hash percettivo dista al massimo `max_distance` bit **e** le
    miniature 64x64 non differiscono di oltre `max_pixel_diff` livelli in nessun punto. La
    seconda verifica evita i falsi positivi di scatti simili ma diversi (stessa scena con il
    soggetto spostato) e di immagini piatte, che hanno tutte lo stesso hash.

    Raggruppamento a complete-linkage: una foto entra in un gruppo solo se è vicina a **tutte**
    le foto del gruppo. Con la catena (A vicina a B, B vicina a C) finivano insieme foto
    lontane tra loro, ad esempio la nitida e la mossa tramite una variante intermedia. Le foto
    si esaminano nell'ordine dato (per id), quindi il risultato è stabile.
    """
    n = len(items)
    if n < 2:
        return {}
    hashes = np.fromiter((it[1] for it in items), dtype=np.uint64, count=n)
    sigs: dict[int, np.ndarray] = {}

    def sig(i: int) -> np.ndarray:
        if i not in sigs:
            sigs[i] = np.frombuffer(items[i][2], dtype=np.uint8).astype(np.int16)
        return sigs[i]

    near: dict[int, set[int]] = {}
    chunk = 512  # confronto a blocchi: memoria limitata anche con migliaia di foto
    for start in range(0, n, chunk):
        block = hashes[start : start + chunk, None] ^ hashes[None, :]
        dist = np.bitwise_count(block)
        rows, cols = np.nonzero(dist <= max_distance)
        for r, c in zip(rows.tolist(), cols.tolist(), strict=True):
            i = start + r
            if c <= i:
                continue
            a, b = sig(i), sig(c)
            if a.shape == b.shape and int(np.abs(a - b).max()) <= max_pixel_diff:
                near.setdefault(i, set()).add(c)
                near.setdefault(c, set()).add(i)

    groups: list[list[int]] = []
    group_of: dict[int, int] = {}
    for i in sorted(near):
        for gi in sorted({group_of[j] for j in near[i] if j in group_of}):
            if all(m in near[i] for m in groups[gi]):
                groups[gi].append(i)
                group_of[i] = gi
                break
        else:
            group_of[i] = len(groups)
            groups.append([i])

    result: dict[int, int] = {}
    for gid, members in enumerate(g for g in groups if len(g) > 1):
        for i in members:
            result[items[i][0]] = gid + 1
    return result
