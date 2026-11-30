"""Test della Fase 4: metriche locali (nitidezza, mosso, esposizione, duplicati), soglie, API."""

import math
import sqlite3
import time
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from selecta import config as cfgmod
from selecta import db, metrics
from selecta.app import create_app
from selecta.config import MetricsConfig
from selecta.defects import classify

ORIGIN_OK = f"http://127.0.0.1:{cfgmod.DEFAULT_PORT}"
CFG = MetricsConfig()


# ---------- immagini sintetiche ----------


def scena(seed=1, w=1536, h=1152) -> np.ndarray:
    """Scena nitida e ricca di dettagli in tutte le direzioni (grigi, uint8)."""
    rng = np.random.default_rng(seed)
    img = np.tile(np.linspace(80, 170, w, dtype=np.float32), (h, 1))
    for _ in range(140):
        x, y = int(rng.integers(0, w)), int(rng.integers(0, h))
        r = int(rng.integers(12, 90))
        v = int(rng.integers(20, 240))
        if rng.random() < 0.5:
            cv2.circle(img, (x, y), r, v, -1)
        else:
            cv2.rectangle(img, (x, y), (x + r, y + int(rng.integers(12, 90))), v, -1)
    img += rng.normal(0, 14, img.shape).astype(np.float32)  # grana: dettaglio fine
    return np.clip(img, 0, 255).astype(np.uint8)


def sfocata(img, sigma=7.0):
    return cv2.GaussianBlur(img, (0, 0), sigma)


def mossa(img, lunghezza=41, angolo=0.0):
    """Mosso rettilineo: media lungo una linea inclinata di `angolo` gradi."""
    k = np.zeros((lunghezza, lunghezza), np.float32)
    c = lunghezza // 2
    dx, dy = math.cos(math.radians(angolo)), math.sin(math.radians(angolo))
    cv2.line(
        k,
        (round(c - dx * c), round(c - dy * c)),
        (round(c + dx * c), round(c + dy * c)),
        1.0,
        1,
        cv2.LINE_AA,  # traccia continua: un mosso vero non è una scaletta di pixel
    )
    return cv2.filter2D(img, -1, k / k.sum())


def a_dimensione(img, lato_lungo):
    h, w = img.shape
    s = lato_lungo / max(h, w)
    return cv2.resize(img, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA)


def salva(img, path: Path, qualita=90) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    assert cv2.imwrite(str(path), img, [cv2.IMWRITE_JPEG_QUALITY, qualita])
    return path


def gray(img, lato=512):
    return a_dimensione(img, lato)


def mb(g, cfg=CFG):
    """Mosso come in `metrics.compute`: sul contrasto normalizzato, soglie di config."""
    norm = metrics.normalize_contrast(g, cfg.contrast_max_gain)
    return metrics.motion_blur(norm, cfg.motion_min_detail, cfg.motion_min_tiles)


# ---------- nitidezza ----------


def test_nitidezza_nitida_maggiore_di_sfocata():
    nitida = metrics.sharpness(gray(scena()))
    sfoc = metrics.sharpness(gray(sfocata(scena())))
    assert nitida > CFG.blur_threshold > sfoc
    assert nitida > 5 * sfoc


def test_nitidezza_indipendente_dalla_dimensione_dell_anteprima(tmp_path):
    base = scena()
    valori = []
    for lato in (640, 768, 1024, 1600):
        p = salva(a_dimensione(base, lato), tmp_path / f"s{lato}.jpg", 95)
        valori.append(metrics.sharpness(metrics.load_gray(p, CFG.analysis_size)))
    assert max(valori) / min(valori) < 1.3  # stessa scena, stessa nitidezza (±30%)
    for v in valori:
        assert v > CFG.blur_threshold


def test_nitidezza_zona_centrale():
    # Centro nitido, bordi sfocati: la sola zona centrale vede la nitidezza vera.
    img = sfocata(scena(), 9)
    h, w = img.shape
    nitida = scena()
    img[h // 4 : 3 * h // 4, w // 4 : 3 * w // 4] = nitida[h // 4 : 3 * h // 4, w // 4 : 3 * w // 4]
    g = gray(img)
    intera = metrics.sharpness(g)
    centro = metrics.sharpness(g, center_only=True, center_fraction=0.4)
    assert centro > 2 * intera
    # e viceversa: centro sfocato, bordi nitidi
    img2 = nitida.copy()
    img2[h // 4 : 3 * h // 4, w // 4 : 3 * w // 4] = sfocata(nitida, 9)[
        h // 4 : 3 * h // 4, w // 4 : 3 * w // 4
    ]
    g2 = gray(img2)
    assert metrics.sharpness(g2, center_only=True, center_fraction=0.4) < CFG.blur_threshold


def test_immagine_piatta_ha_nitidezza_zero():
    assert metrics.sharpness(np.full((300, 400), 128, np.uint8)) == 0.0


# ---------- mosso ----------


@pytest.mark.parametrize("angolo", [0, 90, 45, 135])
def test_mosso_rilevato_in_ogni_direzione(angolo):
    g = gray(mossa(scena(), 41, angolo))
    ratio, agree = mb(g)
    assert ratio is not None and ratio < CFG.motion_ratio_threshold
    assert agree >= CFG.motion_direction_agreement


def test_scena_nitida_non_e_mossa():
    ratio, agree = mb(gray(scena()))
    assert ratio > 0.6 and agree < CFG.motion_direction_agreement  # isotropa, nessuna direzione


def test_sfocatura_di_fuoco_non_e_mosso():
    # senza dettaglio fine il mosso non si giudica (None) oppure il rapporto resta alto
    ratio, _ = mb(gray(sfocata(scena(), 5)))
    assert ratio is None or ratio > CFG.motion_ratio_threshold


def test_mosso_non_dipende_dalla_dimensione(tmp_path):
    base = mossa(scena(), 41, 0)
    for lato in (640, 1600):
        p = salva(a_dimensione(base, lato), tmp_path / f"m{lato}.jpg", 95)
        ratio, agree = mb(metrics.load_gray(p, CFG.analysis_size))
        assert ratio < CFG.motion_ratio_threshold and agree >= CFG.motion_direction_agreement


def test_senza_dettaglio_il_mosso_non_si_giudica():
    assert mb(np.full((300, 400), 90, np.uint8)) == (None, None)


# ---------- esposizione ----------


def quote(img, cfg=CFG):
    h = metrics.histogram(img)
    return metrics.exposure_shares(
        metrics.histogram_to_bytes(h), cfg.highlight_level, cfg.shadow_level
    )


def test_esposizione_bruciata():
    img = scena()
    img[: img.shape[0] // 4] = 255  # un quarto del fotogramma bianco
    alte, basse = quote(img)
    assert alte == pytest.approx(0.25, abs=0.03)
    assert alte > CFG.clipped_fraction
    assert basse < CFG.crushed_fraction


def test_esposizione_ombre_chiuse():
    img = scena()
    img[: img.shape[0] // 2] = 0
    alte, basse = quote(img)
    assert basse == pytest.approx(0.5, abs=0.03)
    assert basse > CFG.crushed_fraction


def test_esposizione_normale_senza_difetti():
    img = np.clip(scena().astype(np.float32) * 0.6 + 40, 30, 215).astype(np.uint8)
    alte, basse = quote(img)
    assert alte < CFG.clipped_fraction and basse < CFG.crushed_fraction


def test_esposizione_quote_indipendenti_dalla_dimensione():
    img = scena()
    img[: img.shape[0] // 4] = 255
    assert quote(a_dimensione(img, 512))[0] == pytest.approx(
        quote(a_dimensione(img, 1024))[0], abs=0.02
    )


def test_istogramma_non_valido_non_solleva():
    assert metrics.exposure_shares(b"abc", 250, 5) == (0.0, 0.0)


# ---------- hash percettivo e duplicati ----------


def voce(i, g):
    return (i, metrics.phash(g), metrics.signature(g))


def test_hash_stabile_per_la_stessa_scena_ricompressa(tmp_path):
    base = scena()
    a = metrics.load_gray(salva(a_dimensione(base, 1024), tmp_path / "a.jpg", 95), 512)
    b = metrics.load_gray(salva(a_dimensione(base, 700), tmp_path / "b.jpg", 60), 512)
    assert metrics.hamming(metrics.phash(a), metrics.phash(b)) <= CFG.duplicate_max_distance


def test_duplicati_trovati_e_scene_diverse_no(tmp_path):
    base = scena(1)
    a = metrics.load_gray(salva(a_dimensione(base, 1024), tmp_path / "a.jpg", 95), 512)
    b = metrics.load_gray(salva(a_dimensione(base, 800), tmp_path / "b.jpg", 70), 512)
    altra = gray(scena(2))
    gruppi = metrics.find_duplicates(
        [voce(1, a), voce(2, b), voce(3, altra)],
        CFG.duplicate_max_distance,
        CFG.duplicate_max_pixel_diff,
    )
    assert gruppi[1] == gruppi[2]
    assert 3 not in gruppi


def test_scatti_simili_ma_diversi_non_sono_duplicati():
    # Stessa scena, ma un oggetto si è spostato (raffica): non è un duplicato.
    base = scena(1)
    a = base.copy()
    b = base.copy()
    cv2.rectangle(a, (300, 300), (700, 520), 255, -1)
    cv2.rectangle(b, (420, 300), (820, 520), 255, -1)
    ga, gb = gray(a), gray(b)
    assert metrics.hamming(metrics.phash(ga), metrics.phash(gb)) <= 12  # hash vicini...
    gruppi = metrics.find_duplicates(
        [voce(1, ga), voce(2, gb)], CFG.duplicate_max_distance, CFG.duplicate_max_pixel_diff
    )
    assert gruppi == {}  # ...ma la verifica sui pixel li distingue


def test_piccolo_soggetto_spostato_non_e_duplicato():
    # Cielo uniforme con un velivolo piccolo che si sposta tra due scatti.
    cielo = np.full((768, 1024), 170, np.uint8)
    a, b = cielo.copy(), cielo.copy()
    cv2.rectangle(a, (300, 360), (390, 390), 40, -1)
    cv2.rectangle(b, (560, 360), (650, 390), 40, -1)
    gruppi = metrics.find_duplicates(
        [voce(1, gray(a)), voce(2, gray(b))],
        CFG.duplicate_max_distance,
        CFG.duplicate_max_pixel_diff,
    )
    assert gruppi == {}


def test_immagini_piatte_di_luminosita_diversa_non_sono_duplicate():
    # Tutte le immagini piatte hanno lo stesso hash: conta la verifica sui pixel.
    chiaro = np.full((300, 400), 220, np.uint8)
    scuro = np.full((300, 400), 30, np.uint8)
    assert metrics.phash(chiaro) == metrics.phash(scuro)
    assert metrics.find_duplicates([voce(1, chiaro), voce(2, scuro)], 4, 12) == {}
    assert metrics.find_duplicates([voce(1, chiaro), voce(2, chiaro.copy())], 4, 12) != {}


def test_gruppi_di_tre_e_foto_isolate():
    base = gray(scena(1))
    items = [voce(10, base), voce(11, base.copy()), voce(12, base.copy()), voce(13, gray(scena(5)))]
    gruppi = metrics.find_duplicates(items, 4, 12)
    assert set(gruppi) == {10, 11, 12}
    assert len(set(gruppi.values())) == 1


def test_duplicati_con_poche_foto():
    assert metrics.find_duplicates([], 4, 12) == {}
    assert metrics.find_duplicates([voce(1, gray(scena()))], 4, 12) == {}


def test_hash_a_64_bit():
    h = metrics.phash(gray(scena()))
    assert 0 <= h < 2**64
    assert len(metrics.signature(gray(scena()))) == metrics.SIGNATURE_SIDE**2


def test_confronto_a_blocchi_con_molte_foto():
    # Oltre un blocco (512): nessun errore e raggruppamento corretto.
    rng = np.random.default_rng(0)
    items = []
    for i in range(700):
        items.append(
            (i, int(rng.integers(0, 2**63)) * 2, bytes(rng.integers(0, 255, 1024, dtype=np.uint8)))
        )
    items.append((999, items[5][1], items[5][2]))  # copia esatta della foto 5
    assert metrics.find_duplicates(items, 4, 12) == {5: 1, 999: 1}


# ---------- caricamento ----------


def test_load_gray_normalizza_il_lato_lungo(tmp_path):
    for lato in (300, 1024, 2000):
        p = salva(a_dimensione(scena(), lato), tmp_path / f"{lato}.jpg")
        g = metrics.load_gray(p, 512)
        assert max(g.shape) == 512
        assert g.dtype == np.uint8


@pytest.mark.parametrize("contenuto", [b"", b"non e' un'immagine", b"\xff\xd8\xff\xe0troncato"])
def test_load_gray_file_illeggibile(tmp_path, contenuto):
    p = tmp_path / "x.jpg"
    p.write_bytes(contenuto)
    with pytest.raises(metrics.UnreadablePreview):
        metrics.load_gray(p, 512)


def test_load_gray_file_mancante(tmp_path):
    with pytest.raises(metrics.UnreadablePreview):
        metrics.load_gray(tmp_path / "manca.jpg", 512)


def test_load_gray_percorso_non_ascii(tmp_path):
    p = salva(scena(), tmp_path / "caffè ✈ è.jpg")
    assert metrics.load_gray(p, 256).shape[1] == 256


# ---------- soglie: nel file di impostazioni, non nel codice ----------


def test_soglie_predefinite_scritte_in_config_toml():
    cfg = cfgmod.load_config()
    testo = cfgmod.config_path().read_text()
    assert "[metrics]" in testo
    assert "blur_threshold" in testo and "duplicate_max_distance" in testo
    assert cfg.metrics == MetricsConfig()


def test_soglie_modificabili_dal_file():
    cfgmod.load_config()
    path = cfgmod.config_path()
    path.write_text(
        path.read_text().replace("blur_threshold = 50.0", "blur_threshold = 123.5") + ""
    )
    assert cfgmod.load_config().metrics.blur_threshold == 123.5


def test_soglie_si_salvano_e_si_rileggono():
    cfg = cfgmod.Config()
    cfg.metrics.sharpness_center_only = True
    cfg.metrics.duplicate_max_distance = 7
    cfgmod.save_config(cfg)
    letta = cfgmod.load_config().metrics
    assert letta.sharpness_center_only is True and letta.duplicate_max_distance == 7


@pytest.mark.parametrize(
    "riga",
    [
        "blur_threshold = -1",
        "blur_threshold = nan",
        "clipped_fraction = 0",
        "clipped_fraction = 1.5",
        "highlight_level = 3",
        "shadow_level = 300",
        "duplicate_max_distance = 99",
        "analysis_size = 10",
        "motion_min_detail = inf",
    ],
)
def test_soglie_non_valide_rifiutate(riga):
    cfgmod.load_config()
    path = cfgmod.config_path()
    nome = riga.split("=")[0].strip()
    righe = [r for r in path.read_text().splitlines() if not r.startswith(nome + " ")]
    path.write_text("\n".join(righe) + f"\n{riga}\n")
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.load_config()


def test_soglie_di_tipo_sbagliato_tornano_al_predefinito():
    cfgmod.load_config()
    path = cfgmod.config_path()
    path.write_text(path.read_text() + 'sharpness_center_only = "si"\n')
    # chiave duplicata nella tabella: TOML non valido, errore di configurazione (senza dettagli)
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.load_config()
    path.write_text('[metrics]\nblur_threshold = "alta"\nsharpness_center_only = 3\n')
    assert cfgmod.load_config().metrics == MetricsConfig()


def test_classificazione_usa_le_soglie_della_configurazione():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    h = metrics.histogram_to_bytes(metrics.histogram(gray(scena())))
    riga = conn.execute(
        "SELECT 8.0 AS sharpness, NULL AS motion_ratio, NULL AS motion_agreement, ? AS histogram",
        (h,),
    ).fetchone()
    assert classify(riga, None, CFG)[0]["kind"] == "blurry"  # 8 < soglia predefinita
    alta = MetricsConfig(blur_threshold=5.0)
    assert classify(riga, None, alta) == []  # soglia più bassa: niente difetto
    d = classify(riga, 3, CFG)
    assert [x["kind"] for x in d] == ["blurry", "duplicate"]
    assert d[0]["value"] == 8.0 and d[0]["threshold"] == CFG.blur_threshold


def test_mosso_sostituisce_sfocata():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    riga = conn.execute(
        "SELECT 5.0 AS sharpness, 0.1 AS motion_ratio, 0.95 AS motion_agreement, NULL AS histogram"
    ).fetchone()
    assert [x["kind"] for x in classify(riga, None, CFG)] == ["motion"]


# ---------- API ----------


@pytest.fixture
def client():
    with TestClient(create_app()) as c:
        yield c


def crea_sessione(client, cartella):
    r = client.post("/api/sessions", json={"folder": str(cartella)}, headers={"Origin": ORIGIN_OK})
    assert r.status_code == 201
    return r.json()["id"]


def attendi_analisi(client, sid, timeout=120):
    fine = time.time() + timeout
    while time.time() < fine:
        p = client.get(f"/api/sessions/{sid}/progress").json()
        if p["status"] == "done" and p["analysis"]["status"] in ("done", "failed"):
            return p
        assert p["status"] in ("processing", "new", "done")
        time.sleep(0.05)
    raise AssertionError("analisi non terminata")


def set_di_prova(cartella: Path):
    """Foto nitide, mosse, sfocate, bruciate, chiuse e duplicate (JPEG su disco)."""
    salva(a_dimensione(scena(1), 1600), cartella / "nitida.jpg")
    salva(a_dimensione(mossa(scena(11), 41, 0), 1600), cartella / "mossa.jpg")
    salva(a_dimensione(sfocata(scena(12), 8), 1600), cartella / "sfocata.jpg")
    bruciata = scena(3)
    bruciata[: bruciata.shape[0] // 3] = 255
    salva(a_dimensione(bruciata, 1600), cartella / "bruciata.jpg")
    chiusa = scena(4)
    chiusa[: chiusa.shape[0] * 2 // 3] = 0
    salva(a_dimensione(chiusa, 1600), cartella / "chiusa.jpg")
    salva(a_dimensione(scena(7), 1600), cartella / "dup_a.jpg", 92)
    salva(a_dimensione(scena(7), 1200), cartella / "dup_b.jpg", 70)  # stessa scena, ricompressa
    salva(a_dimensione(scena(9), 1600), cartella / "altra.jpg")


def test_set_di_prova_classificato_correttamente(client, tmp_path):
    cartella = tmp_path / "foto"
    set_di_prova(cartella)
    sid = crea_sessione(client, cartella)
    p = attendi_analisi(client, sid)
    assert p["analysis"] == {"status": "done", "analyzed": 8, "total": 8}
    foto = client.get(f"/api/sessions/{sid}/photos").json()
    difetti = {f["name"]: {d["kind"] for d in f["defects"]} for f in foto}
    assert difetti["nitida.jpg"] == set()
    assert difetti["altra.jpg"] == set()
    assert difetti["mossa.jpg"] == {"motion"}
    assert difetti["sfocata.jpg"] == {"blurry"}
    assert "clipped" in difetti["bruciata.jpg"]
    assert "crushed" in difetti["chiusa.jpg"]
    assert difetti["dup_a.jpg"] == {"duplicate"} == difetti["dup_b.jpg"]
    gruppi = {f["name"]: d["value"] for f in foto for d in f["defects"] if d["kind"] == "duplicate"}
    assert gruppi["dup_a.jpg"] == gruppi["dup_b.jpg"]
    for f in foto:
        assert f["metrics"] is not None and f["metrics"]["sharpness"] >= 0


def test_metriche_salvate_in_photo_metrics(client, tmp_path):
    cartella = tmp_path / "foto"
    set_di_prova(cartella)
    sid = crea_sessione(client, cartella)
    attendi_analisi(client, sid)
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT m.* FROM photo_metrics m JOIN photos p ON p.id = m.photo_id "
            "WHERE p.session_id = ?",
            (sid,),
        ).fetchall()
    finally:
        conn.close()
    assert len(rows) == 8
    for r in rows:
        assert len(r["phash"]) == 16 and len(r["signature"]) == metrics.SIGNATURE_SIDE**2
        assert len(r["histogram"]) == 256 * 4


def test_soglie_del_file_applicate_dopo_riavvio(tmp_path):
    cartella = tmp_path / "foto"
    set_di_prova(cartella)
    with TestClient(create_app()) as c:
        sid = crea_sessione(c, cartella)
        attendi_analisi(c, sid)
        prima = {f["name"] for f in c.get(f"/api/sessions/{sid}/photos").json() if f["defects"]}
    path = cfgmod.config_path()
    path.write_text(path.read_text().replace("blur_threshold = 50.0", "blur_threshold = 0.0"))
    with TestClient(create_app()) as c:  # nuovo avvio: legge le soglie, non rifà l'analisi
        dopo = {
            f["name"]: {d["kind"] for d in f["defects"]}
            for f in c.get(f"/api/sessions/{sid}/photos").json()
        }
    assert "sfocata.jpg" in prima
    assert "blurry" not in dopo["sfocata.jpg"]


def test_progress_riporta_l_analisi(client, tmp_path):
    cartella = tmp_path / "foto"
    set_di_prova(cartella)
    sid = crea_sessione(client, cartella)
    p = attendi_analisi(client, sid)
    assert set(p["analysis"]) == {"status", "analyzed", "total"}
    assert p["status"] == "done"


def test_originali_non_modificati_dall_analisi(client, tmp_path):
    cartella = tmp_path / "foto"
    set_di_prova(cartella)
    prima = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in cartella.iterdir()}
    sid = crea_sessione(client, cartella)
    attendi_analisi(client, sid)
    dopo = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in cartella.iterdir()}
    assert prima == dopo  # nessun file aggiunto, nessuno modificato


def test_anteprima_illeggibile_saltata_senza_fermare_le_altre(client, tmp_path):
    cartella = tmp_path / "foto"
    set_di_prova(cartella)
    sid = crea_sessione(client, cartella)
    attendi_analisi(client, sid)
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT id, preview_path FROM photos WHERE session_id = ?", (sid,)
        ).fetchall()
        conn.execute("DELETE FROM photo_metrics")
        conn.commit()
    finally:
        conn.close()
    (cfgmod.data_dir() / rows[0]["preview_path"]).write_bytes(b"rotta")
    r = client.post(f"/api/sessions/{sid}/analyze", headers={"Origin": ORIGIN_OK})
    assert r.status_code == 202
    p = attendi_analisi(client, sid)
    assert p["analysis"]["analyzed"] == 7  # l'anteprima rotta è saltata, le altre analizzate
    foto = client.get(f"/api/sessions/{sid}/photos").json()
    assert sum(f["metrics"] is None for f in foto) == 1


def test_analyze_riprende_solo_le_foto_mancanti(client, tmp_path):
    cartella = tmp_path / "foto"
    set_di_prova(cartella)
    sid = crea_sessione(client, cartella)
    attendi_analisi(client, sid)
    conn = db.connect()
    try:
        conn.execute(
            "DELETE FROM photo_metrics WHERE photo_id IN "
            "(SELECT id FROM photos WHERE session_id = ? LIMIT 3)",
            (sid,),
        )
        conn.commit()
    finally:
        conn.close()
    assert (
        client.post(f"/api/sessions/{sid}/analyze", headers={"Origin": ORIGIN_OK}).status_code
        == 202
    )
    p = attendi_analisi(client, sid)
    assert p["analysis"]["analyzed"] == 8


def test_analyze_sessione_inesistente_404(client):
    r = client.post("/api/sessions/9999/analyze", headers={"Origin": ORIGIN_OK})
    assert r.status_code == 404


@pytest.mark.parametrize(
    "headers", [{"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"}]
)
def test_analyze_cross_site_403(client, tmp_path, headers):
    cartella = tmp_path / "foto"
    set_di_prova(cartella)
    sid = crea_sessione(client, cartella)
    attendi_analisi(client, sid)
    assert client.post(f"/api/sessions/{sid}/analyze", headers=headers).status_code == 403


def test_photos_sessione_senza_analisi_ha_metrics_null(client, tmp_path):
    cartella = tmp_path / "foto"
    set_di_prova(cartella)
    sid = crea_sessione(client, cartella)
    attendi_analisi(client, sid)
    conn = db.connect()
    try:
        conn.execute("DELETE FROM photo_metrics")
        conn.commit()
    finally:
        conn.close()
    foto = client.get(f"/api/sessions/{sid}/photos").json()
    assert all(f["metrics"] is None and f["defects"] == [] for f in foto)


def test_risposte_senza_percorsi_e_senza_chiave(client, tmp_path):
    cartella = tmp_path / "foto"
    set_di_prova(cartella)
    sid = crea_sessione(client, cartella)
    attendi_analisi(client, sid)
    for url in (f"/api/sessions/{sid}/photos", f"/api/sessions/{sid}/progress"):
        assert str(cartella) not in client.get(url).text


def test_righe_metriche_danneggiate_non_fanno_cadere_l_api(client, tmp_path):
    cartella = tmp_path / "foto"
    set_di_prova(cartella)
    sid = crea_sessione(client, cartella)
    attendi_analisi(client, sid)
    conn = db.connect()
    try:
        ids = [r[0] for r in conn.execute("SELECT id FROM photos WHERE session_id = ?", (sid,))]
        conn.execute("UPDATE photo_metrics SET phash = 'zz' WHERE photo_id = ?", (ids[0],))
        conn.execute("UPDATE photo_metrics SET phash = ? WHERE photo_id = ?", ("f" * 40, ids[1]))
        conn.execute("UPDATE photo_metrics SET signature = x'00' WHERE photo_id = ?", (ids[2],))
        conn.execute("UPDATE photo_metrics SET histogram = x'0102' WHERE photo_id = ?", (ids[3],))
        conn.execute(
            "UPDATE photo_metrics SET phash = NULL, histogram = NULL WHERE photo_id = ?", (ids[4],)
        )
        conn.commit()
    finally:
        conn.close()
    r = client.get(f"/api/sessions/{sid}/photos")
    assert r.status_code == 200 and len(r.json()) == 8


def test_migrazione_da_schema_precedente(tmp_path):
    """Un database della Fase 3 (senza le colonne nuove) viene portato allo schema 4."""
    vecchio = cfgmod.data_dir() / cfgmod.DB_FILENAME
    conn = sqlite3.connect(vecchio)
    # Schema minimo "vecchio": mancano le colonne delle fasi 2-4 (la migrazione le aggiunge).
    conn.executescript(
        "CREATE TABLE sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, folder TEXT NOT NULL,"
        " status TEXT NOT NULL DEFAULT 'new');"
        "CREATE TABLE photo_metrics (photo_id INTEGER PRIMARY KEY, sharpness REAL,"
        " blurred INTEGER, exposure REAL, phash TEXT);"
        "INSERT INTO sessions (folder, status) VALUES ('/x', 'done');"
    )
    conn.commit()
    conn.close()
    db.init_db()
    conn = db.connect()
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(photo_metrics)")}
        assert {"motion_ratio", "motion_agreement", "histogram", "signature"} <= cols
        sess = conn.execute("SELECT analysis_status, analyzed, status FROM sessions").fetchone()
        assert tuple(sess) == ("pending", 0, "done")  # i dati esistenti restano
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    finally:
        conn.close()


# ---------- prestazioni ----------


def test_analisi_di_300_anteprime_in_tempi_ragionevoli(tmp_path):
    base = scena(1, 1024, 768)
    cartella = tmp_path / "prev"
    cartella.mkdir()
    for i in range(6):
        salva(scena(i, 1024, 768), cartella / f"{i}.jpg")
    files = sorted(cartella.iterdir())
    t0 = time.perf_counter()
    for i in range(300):
        g = metrics.load_gray(files[i % len(files)], CFG.analysis_size)
        metrics.compute(g, CFG)
    secondi = time.perf_counter() - t0
    assert base is not None
    assert secondi < 30, f"300 anteprime in {secondi:.1f}s"


def test_riavvio_segna_interrotte_le_analisi_rimaste_a_meta(client, tmp_path):
    from selecta.importer import mark_interrupted

    conn = db.connect()
    try:
        for stato, analisi in (("done", "running"), ("done", "pending"), ("done", "done")):
            conn.execute(
                "INSERT INTO sessions (folder, status, analysis_status) VALUES ('/x', ?, ?)",
                (stato, analisi),
            )
        conn.commit()
        mark_interrupted()
        stati = [r[0] for r in conn.execute("SELECT analysis_status FROM sessions ORDER BY id")]
    finally:
        conn.close()
    assert stati == ["interrupted", "interrupted", "done"]
