"""Scene sintetiche per il test di regressione della Fase 4 (generate in memoria, niente file).

Quattro scene a 1024 px di lato lungo, con texture fine (grana, erba, intonaco), e le sette
varianti del set di prova del controllore: nitida, duplicato (JPEG qualità 80), sfocata
(gaussiana sigma 5), mossa (kernel orizzontale di 25 px), bruciata (x2,2 + 90), buia
(x0,5 - 60), sottoesposta (x0,12).
"""

from __future__ import annotations

import cv2
import numpy as np

W, H = 1024, 683


def _texture(rng, sigma: float, ampiezza: float, shape=(H, W)) -> np.ndarray:
    """Rumore filtrato: dettaglio fine senza direzione privilegiata."""
    t = cv2.GaussianBlur(rng.normal(0, 1, shape).astype(np.float32), (0, 0), sigma)
    return t / (t.std() + 1e-6) * ampiezza


def _scritta(img: np.ndarray, testo: str, org, scala: float, colore, spessore: int) -> None:
    """putText vuole uint8: si disegna su una maschera e si copia sull'immagine float."""
    m = np.zeros(img.shape[:2], np.uint8)
    cv2.putText(m, testo, org, cv2.FONT_HERSHEY_SIMPLEX, scala, 255, spessore)
    img[m > 0] = colore


def _cielo(rng, alto, basso) -> np.ndarray:
    img = np.zeros((H, W, 3), np.float32)
    for c in range(3):
        img[:, :, c] = np.linspace(alto[c], basso[c], H, dtype=np.float32)[:, None]
    nuvole = np.zeros((H, W), np.float32)
    for _ in range(14):
        centro = (int(rng.integers(0, W)), int(rng.integers(0, H // 2)))
        assi = (int(rng.integers(60, 200)), int(rng.integers(15, 45)))
        cv2.ellipse(nuvole, centro, assi, 0, 0, 360, float(rng.uniform(20, 45)), -1)
    nuvole = cv2.GaussianBlur(nuvole, (0, 0), 12)
    img += nuvole[:, :, None]
    img += _texture(rng, 0.8, 2.5)[:, :, None]  # grana del sensore
    return img


def elicottero(seed=11) -> np.ndarray:
    """Elicottero scuro e dettagliato su cielo quasi liscio (BGR)."""
    rng = np.random.default_rng(seed)
    img = _cielo(rng, (190, 150, 105), (215, 190, 165))
    corpo = np.zeros((H, W), np.uint8)
    cv2.ellipse(corpo, (470, 360), (210, 105), 0, 0, 360, 255, -1)  # fusoliera
    cv2.rectangle(corpo, (620, 335), (930, 375), 255, -1)  # trave di coda
    cv2.ellipse(corpo, (930, 315), (25, 70), 15, 0, 360, 255, -1)  # deriva
    cv2.rectangle(corpo, (300, 470), (640, 482), 255, -1)  # pattino
    for x in (360, 560):
        cv2.line(corpo, (x, 440), (x - 10, 476), 255, 8)
    m = corpo > 0
    base = np.array([55, 70, 60], np.float32)
    dettagli = _texture(rng, 1.0, 14)
    for c in range(3):
        img[:, :, c][m] = base[c] + dettagli[m]
    # finestrini, pannelli, scritte: bordi in tutte le direzioni
    cv2.ellipse(img, (360, 330), (85, 55), 0, 180, 360, (190, 160, 120), -1)
    for i in range(9):
        x = 400 + i * 28
        cv2.line(img, (x, 290), (x + 6, 450), (25, 30, 28), 2)
    for i in range(6):
        cv2.circle(img, (440 + i * 32, 400), 9, (150, 170, 175), -1)
    cv2.line(img, (90, 245), (880, 225), (35, 35, 35), 5)  # pale del rotore
    cv2.line(img, (480, 180), (470, 300), (35, 35, 35), 5)
    cv2.circle(img, (475, 240), 20, (40, 40, 40), -1)
    _scritta(img, "I-SLCT", (520, 380), 1.4, (230, 230, 230), 4)
    return np.clip(img, 0, 255).astype(np.uint8)


def aliante(seed=22) -> np.ndarray:
    """Aliante bianco su prato, in scala di grigi (restituita a 3 canali uguali)."""
    rng = np.random.default_rng(seed)
    g = np.zeros((H, W), np.float32)
    orizzonte = 300
    g[:orizzonte] = np.linspace(200, 175, orizzonte, dtype=np.float32)[:, None]
    g[:orizzonte] += _texture(rng, 0.8, 2.5, (orizzonte, W))
    prato = np.full((H - orizzonte, W), 105, np.float32)
    prato += _texture(rng, 1.0, 22, prato.shape)  # erba fine
    prato += _texture(rng, 8.0, 14, prato.shape)  # chiazze
    for _ in range(900):  # fili d'erba con inclinazioni varie
        x, y = int(rng.integers(0, W)), int(rng.integers(0, H - orizzonte))
        a = np.radians(rng.uniform(20, 160))
        lung = rng.uniform(6, 22)
        p2 = (int(x + lung * np.cos(a)), int(y - lung * np.sin(a)))
        cv2.line(prato, (x, y), p2, float(rng.uniform(50, 170)), 1)
    g[orizzonte:] = prato
    for x in range(0, W, 37):  # alberi all'orizzonte
        cv2.circle(g, (x, orizzonte), int(rng.integers(14, 30)), float(rng.uniform(40, 80)), -1)
    # aliante: ali lunghe, fusoliera, impennaggi, ombra sul prato
    cv2.ellipse(g, (520, 420), (300, 14), -4, 0, 360, 235, -1)
    cv2.ellipse(g, (520, 425), (170, 26), -4, 0, 360, 240, -1)
    cv2.ellipse(g, (450, 418), (40, 16), -4, 0, 360, 70, -1)  # tettuccio
    cv2.line(g, (680, 410), (700, 360), 235, 10)
    cv2.line(g, (660, 365), (740, 360), 235, 7)
    cv2.ellipse(g, (520, 560), (260, 10), -4, 0, 360, 45, -1)
    _scritta(g, "D-1234", (470, 440), 0.9, 30, 2)
    g = np.clip(g, 0, 255).astype(np.uint8)
    return cv2.merge([g, g, g])


def strada(seed=33) -> np.ndarray:
    """Facciate colorate con finestre, persiane, insegne (BGR)."""
    rng = np.random.default_rng(seed)
    img = np.zeros((H, W, 3), np.float32)
    x = 0
    while x < W:
        larg = int(rng.integers(140, 260))
        colore = rng.uniform(70, 210, 3).astype(np.float32)
        img[:, x : x + larg] = colore
        for fy in range(40, H - 120, 95):
            for fx in range(x + 20, x + larg - 40, 60):
                cv2.rectangle(img, (fx, fy), (fx + 32, fy + 55), (40, 45, 50), -1)
                cv2.rectangle(img, (fx, fy), (fx + 32, fy + 55), (230, 230, 225), 2)
                cv2.line(img, (fx + 16, fy), (fx + 16, fy + 55), (230, 230, 225), 1)
        x += larg
    img[H - 110 :] = (95, 95, 100)  # strada
    for _ in range(25):
        c = (int(rng.integers(0, W)), int(rng.integers(H - 110, H)))
        cv2.circle(img, c, int(rng.integers(3, 9)), (60, 60, 60), -1)
    for _ in range(4):
        cx = int(rng.integers(60, W - 200))
        cv2.ellipse(img, (cx, 300), (90, 30), 0, 0, 360, (40, 40, 200), -1)
        _scritta(img, "BAR", (cx - 45, 312), 1.1, (240, 240, 240), 3)
    img += _texture(rng, 0.9, 9)[:, :, None]  # intonaco
    img += _texture(rng, 0.7, 2.5, (H, W, 3))  # grana cromatica
    return np.clip(img, 0, 255).astype(np.uint8)


def frutta(seed=44) -> np.ndarray:
    """Banco di frutta: forme rotonde colorate a orientamento casuale (BGR)."""
    rng = np.random.default_rng(seed)
    img = np.zeros((H, W, 3), np.float32)
    img[:] = (60, 90, 120)
    for _ in range(170):
        c = (int(rng.integers(0, W)), int(rng.integers(0, H)))
        assi = (int(rng.integers(18, 60)), int(rng.integers(18, 60)))
        colore = tuple(float(v) for v in rng.uniform(30, 230, 3))
        cv2.ellipse(img, c, assi, float(rng.uniform(0, 180)), 0, 360, colore, -1)
        luce = (c[0] - assi[0] // 3, c[1] - assi[1] // 3)
        cv2.circle(img, luce, max(3, min(assi) // 4), (235, 235, 235), -1)
    img += _texture(rng, 1.0, 10)[:, :, None]  # buccia, cassette
    img += _texture(rng, 0.7, 2.5, (H, W, 3))
    return np.clip(img, 0, 255).astype(np.uint8)


SCENE = {"1": elicottero, "2": aliante, "3": strada, "4": frutta}


def _jpeg(img: np.ndarray, qualita: int) -> np.ndarray:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, qualita])
    assert ok
    return cv2.imdecode(buf, cv2.IMREAD_COLOR)


def _lineare(img: np.ndarray, gain: float, offset: float) -> np.ndarray:
    return np.clip(img.astype(np.float32) * gain + offset, 0, 255).astype(np.uint8)


def varianti(img: np.ndarray) -> dict[str, np.ndarray]:
    """Le sette varianti del set di prova (BGR uint8, 1024 px)."""
    k = np.zeros((25, 25), np.float32)
    k[12, :] = 1 / 25  # kernel orizzontale di 25 px
    return {
        "nitida": img,
        "duplicato": _jpeg(img, 80),
        "sfocata": cv2.GaussianBlur(img, (0, 0), 5),
        "mossa": cv2.filter2D(img, -1, k),
        "bruciata": _lineare(img, 2.2, 90),
        "buia": _lineare(img, 0.5, -60),
        "sottoesposta": _lineare(img, 0.12, 0),
    }


# Esiti attesi (con le soglie predefinite di config.toml).
ATTESI = {
    "nitida": {"duplicate"},
    "duplicato": {"duplicate"},
    "sfocata": {"blurry"},
    "mossa": {"motion"},
    "bruciata": {"clipped"},
    "buia": {"crushed"},
    "sottoesposta": {"crushed"},
}
