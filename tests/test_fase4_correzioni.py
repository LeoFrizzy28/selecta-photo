"""Fase 4, primo giro di correzioni dopo C4 e revisione: un test per ciascun punto."""

import os
import stat
import sys
import threading
import time
import tomllib
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))  # scene_sintetiche sta accanto a questo file

from scene_sintetiche import ATTESI, SCENE, varianti  # noqa: E402

from selecta import config as cfgmod  # noqa: E402
from selecta import db, defects, metrics  # noqa: E402
from selecta.app import create_app  # noqa: E402
from selecta.config import ConfigError, MetricsConfig  # noqa: E402
from selecta.defects import classify  # noqa: E402

ORIGIN_OK = f"http://127.0.0.1:{cfgmod.DEFAULT_PORT}"
CFG = MetricsConfig()


def _analizza(img_bgr: np.ndarray, cfg=CFG) -> metrics.Metrics:
    """Stessa strada dell'app: JPEG come l'anteprima, poi `decode_gray` e `compute`."""
    ok, buf = cv2.imencode(".jpg", img_bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])
    assert ok
    return metrics.compute(metrics.decode_gray(buf, cfg.analysis_size), cfg)


def _riga(m: metrics.Metrics) -> dict:
    return {
        "sharpness": m.sharpness,
        "motion_ratio": m.motion_ratio,
        "motion_agreement": m.motion_agreement,
        "histogram": m.histogram,
    }


@pytest.fixture(scope="module")
def set_di_prova():
    """28 foto: 4 scene x 7 varianti, con esiti calcolati come nell'API."""
    nomi, misure = [], []
    for scena, crea in SCENE.items():
        for variante, img in varianti(crea()).items():
            nomi.append((scena, variante))
            misure.append(_analizza(img))
    items = [(i, m.phash, m.signature) for i, m in enumerate(misure)]
    gruppi = metrics.find_duplicates(
        items, CFG.duplicate_max_distance, CFG.duplicate_max_pixel_diff
    )
    esiti = {}
    for i, (nome, m) in enumerate(zip(nomi, misure, strict=True)):
        esiti[nome] = {
            "difetti": {d["kind"] for d in classify(_riga(m), gruppi.get(i), CFG)},
            "gruppo": gruppi.get(i),
            "nitidezza": m.sharpness,
        }
    return esiti


# ---------- B1: set di prova (regressione) ----------


@pytest.mark.parametrize("scena", sorted(SCENE))
@pytest.mark.parametrize("variante", sorted(ATTESI))
def test_b1_set_di_prova_tabella_degli_esiti(set_di_prova, scena, variante):
    esito = set_di_prova[(scena, variante)]
    assert esito["difetti"] == ATTESI[variante], (scena, variante, esito)


@pytest.mark.parametrize("scena", sorted(SCENE))
def test_b1_duplicati_a_coppie_nitida_e_ricompressa(set_di_prova, scena):
    gruppi = {v: set_di_prova[(scena, v)]["gruppo"] for v in ATTESI}
    assert gruppi["nitida"] is not None
    assert gruppi["nitida"] == gruppi["duplicato"]
    stesso = [v for v, g in gruppi.items() if g == gruppi["nitida"]]
    assert sorted(stesso) == ["duplicato", "nitida"]


@pytest.mark.parametrize("scena", sorted(SCENE))
def test_b1_foto_scure_a_fuoco_non_sfocate(set_di_prova, scena):
    """Contrasto normalizzato: buia e sottoesposta restano vicine alla nitida."""
    nitida = set_di_prova[(scena, "nitida")]["nitidezza"]
    for v in ("buia", "sottoesposta"):
        assert set_di_prova[(scena, v)]["nitidezza"] > CFG.blur_threshold
        assert set_di_prova[(scena, v)]["nitidezza"] > nitida * 0.4


def test_b1a_normalizzazione_del_contrasto_invariante_al_guadagno():
    rng = np.random.default_rng(3)
    base = cv2.GaussianBlur(rng.uniform(0, 255, (300, 400)).astype(np.float32), (0, 0), 1.0)
    base = cv2.normalize(base, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)  # piena scala
    scura = np.clip(base.astype(np.float32) * 0.12, 0, 255).astype(np.uint8)
    a = metrics.sharpness(metrics.normalize_contrast(base, CFG.contrast_max_gain))
    b = metrics.sharpness(metrics.normalize_contrast(scura, CFG.contrast_max_gain))
    assert b > a * 0.5


def test_b1a_guadagno_limitato_su_immagine_quasi_piatta():
    piatta = np.full((200, 200), 128, np.uint8)
    piatta[::7, ::7] = 130  # due livelli di differenza: il rumore non diventa dettaglio
    norm = metrics.normalize_contrast(piatta, CFG.contrast_max_gain)
    assert float(norm.max() - norm.min()) <= 2 * CFG.contrast_max_gain + 1e-3


@pytest.mark.parametrize("angolo", [0, 30, 45, 60, 90, 120, 135, 160])
def test_b1b_mosso_rilevato_a_ogni_angolo(angolo):
    """Angolo continuo + media circolare: anche le diagonali danno un accordo alto."""
    img = SCENE["4"]()
    k = np.zeros((25, 25), np.float32)
    cv2.line(k, (0, 12), (24, 12), 1.0, 1)
    rot = cv2.getRotationMatrix2D((12, 12), angolo, 1.0)
    k = cv2.warpAffine(k, rot, (25, 25))
    mossa = cv2.filter2D(img, -1, k / k.sum())
    m = _analizza(mossa)
    assert m.motion_ratio is not None
    assert m.motion_ratio < CFG.motion_ratio_threshold, (angolo, m.motion_ratio)
    assert m.motion_agreement >= CFG.motion_direction_agreement, (angolo, m.motion_agreement)


def test_b1b_mosso_su_sfondo_liscio():
    """Elicottero su cielo: le zone di cielo non contano, il mosso resta rilevato."""
    m = _analizza(varianti(SCENE["1"]())["mossa"])
    assert m.motion_ratio is not None and m.motion_ratio < CFG.motion_ratio_threshold


def test_b1c_shadow_level_predefinito_25():
    assert MetricsConfig().shadow_level == 25


def test_b1d_complete_linkage_niente_catene():
    """A~B e B~C ma A lontana da C: con la catena sarebbero un solo gruppo."""
    lato = metrics.SIGNATURE_SIDE
    a = np.full(lato * lato, 100, np.uint8)
    b, c = a.copy(), a.copy()
    b[:] = 108
    c[:] = 116  # A-B = 8, B-C = 8, A-C = 16 (soglia 12)
    items = [(1, 0, a.tobytes()), (2, 0, b.tobytes()), (3, 0, c.tobytes())]
    gruppi = metrics.find_duplicates(items, 4, 12)
    assert gruppi[1] == gruppi[2]
    assert 3 not in gruppi  # C resta sola: non è vicina a tutte le foto del gruppo


def test_b1d_complete_linkage_gruppo_di_tre():
    lato = metrics.SIGNATURE_SIDE
    s = [np.full(lato * lato, v, np.uint8).tobytes() for v in (100, 103, 106)]
    gruppi = metrics.find_duplicates([(i, 0, s[i]) for i in range(3)], 4, 12)
    assert len(set(gruppi.values())) == 1 and len(gruppi) == 3


# ---------- strumenti per i test API ----------


@pytest.fixture
def client():
    with TestClient(create_app()) as c:
        yield c


def _post(client, url):
    return client.post(url, headers={"Origin": ORIGIN_OK})


def _sessione_analizzata(client, cartella: Path) -> int:
    """Tre foto della scena 4 (nitida, sfocata, mossa) importate e analizzate."""
    cartella.mkdir(parents=True, exist_ok=True)
    for nome, img in varianti(SCENE["4"]()).items():
        if nome in ("nitida", "sfocata", "mossa"):
            assert cv2.imwrite(str(cartella / f"{nome}.jpg"), img)
    r = client.post("/api/sessions", json={"folder": str(cartella)}, headers={"Origin": ORIGIN_OK})
    assert r.status_code == 201
    sid = r.json()["id"]
    _attendi(client, sid)
    return sid


def _attendi(client, sid, timeout=60):
    fine = time.time() + timeout
    while time.time() < fine:
        p = client.get(f"/api/sessions/{sid}/progress").json()
        if p["status"] == "done" and p["analysis"]["status"] in ("done", "failed"):
            return p
        time.sleep(0.05)
    raise AssertionError("analisi non terminata")


# ---------- B1: metriche calcolate con una versione precedente ----------


def test_b1_metriche_di_versione_precedente_si_ricalcolano(tmp_path):
    with TestClient(create_app()) as c:
        sid = _sessione_analizzata(c, tmp_path / "foto")
    conn = db.connect()
    try:
        conn.execute("UPDATE photo_metrics SET algo_version = 1")
        conn.commit()
    finally:
        conn.close()
    with TestClient(create_app()) as c:  # riavvio: le metriche vecchie non valgono più
        p = c.get(f"/api/sessions/{sid}/progress").json()
        assert p["analysis"]["status"] == "interrupted"
        assert all(f["metrics"] is None for f in c.get(f"/api/sessions/{sid}/photos").json())
        assert _post(c, f"/api/sessions/{sid}/analyze").status_code == 202
        _attendi(c, sid)
        foto = c.get(f"/api/sessions/{sid}/photos").json()
    assert all(f["metrics"] is not None for f in foto)
    conn = db.connect()
    try:
        versioni = {r[0] for r in conn.execute("SELECT algo_version FROM photo_metrics")}
    finally:
        conn.close()
    assert versioni == {metrics.METRICS_VERSION}


# ---------- I1: id fuori dall'intervallo di SQLite ----------

ENORME = "99999999999999999999999"


@pytest.mark.parametrize("valore", [ENORME, str(2**63), "0", "-1"])
@pytest.mark.parametrize(
    "metodo,url",
    [
        ("GET", "/api/sessions/{v}"),
        ("GET", "/api/sessions/{v}/photos"),
        ("POST", "/api/sessions/{v}/analyze"),
        ("GET", "/api/sessions/{v}/progress"),
        ("GET", "/api/sessions/{v}/photos/1/preview"),
        ("GET", "/api/sessions/1/photos/{v}/preview"),
    ],
)
def test_i1_id_fuori_intervallo_422_senza_ripetere_l_input(client, metodo, url, valore):
    r = client.request(metodo, url.format(v=valore), headers={"Origin": ORIGIN_OK})
    assert r.status_code == 422
    assert valore not in r.text


@pytest.mark.parametrize(
    "metodo,url",
    [
        ("GET", "/api/sessions/{v}"),
        ("GET", "/api/sessions/{v}/photos"),
        ("POST", "/api/sessions/{v}/analyze"),
        ("GET", "/api/sessions/{v}/progress"),
        ("GET", "/api/sessions/{v}/photos/1/preview"),
        ("GET", "/api/sessions/1/photos/{v}/preview"),
    ],
)
def test_i1_id_massimo_valido_da_404(client, metodo, url):
    r = client.request(metodo, url.format(v=2**63 - 1), headers={"Origin": ORIGIN_OK})
    assert r.status_code == 404


# ---------- I2: chiavi [metrics] aggiunte ai file delle fasi 1-3 ----------

CONFIG_FASE3 = """# configurazione scritta a mano
[app]
port = 8123
language = "en"

[provider]
name = "openai"
api_key = "chiave-finta"
model = "m"
endpoint = ""

[analysis]
thumb_size = 1024
batch_size = 10
"""


def _scrivi_config(testo: str) -> Path:
    path = cfgmod.config_path()
    path.write_text(testo, encoding="utf-8")
    os.chmod(path, 0o600)
    return path


def test_i2_file_senza_metrics_riceve_la_sezione_completa():
    path = _scrivi_config(CONFIG_FASE3)
    cfg = cfgmod.load_config()
    testo = path.read_text(encoding="utf-8")
    assert testo.startswith(CONFIG_FASE3)  # quello che c'era resta identico, commenti compresi
    letto = tomllib.loads(testo)
    nomi = {f.name for f in cfgmod.fields(MetricsConfig)}
    assert set(letto["metrics"]) == nomi
    assert cfg.metrics == MetricsConfig()
    assert cfg.app.port == 8123 and cfg.provider.api_key == "chiave-finta"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not list(path.parent.glob(".config-*.tmp"))  # scrittura atomica, nessun residuo
    # seconda lettura: nulla da aggiungere, il file non cambia
    prima = path.read_bytes()
    cfgmod.load_config()
    assert path.read_bytes() == prima


def test_i2_chiavi_gia_presenti_restano_quelle_dell_utente():
    path = _scrivi_config(
        CONFIG_FASE3 + "\n[metrics]\n# la mia soglia\nblur_threshold = 77.5\nshadow_level = 10\n"
    )
    cfg = cfgmod.load_config()
    testo = path.read_text(encoding="utf-8")
    assert "# la mia soglia" in testo
    letto = tomllib.loads(testo)["metrics"]
    assert letto["blur_threshold"] == 77.5 and letto["shadow_level"] == 10
    assert set(letto) == {f.name for f in cfgmod.fields(MetricsConfig)}
    assert cfg.metrics.blur_threshold == 77.5 and cfg.metrics.shadow_level == 10
    assert cfg.metrics.crushed_fraction == MetricsConfig().crushed_fraction


def test_i2_forma_non_riconosciuta_non_si_riscrive():
    """Tabella inline: non si sa dove inserire le chiavi, il file resta com'è e si usa."""
    testo = CONFIG_FASE3 + "metrics_extra = 1\n"
    testo = testo.replace("[app]", "metrics = { blur_threshold = 70.0 }\n\n[app]")
    path = _scrivi_config(testo)
    cfg = cfgmod.load_config()
    nuovo = path.read_text(encoding="utf-8")
    # [metrics] non si tocca; dalla Fase 5 si aggiunge in coda solo la sezione [grouping].
    assert nuovo.startswith(testo)
    assert nuovo[len(testo) :].lstrip().startswith("[grouping]")
    assert "\n[metrics]" not in nuovo
    assert cfg.metrics.blur_threshold == 70.0


def test_i2_soglie_documentate_in_italiano():
    doc = (Path(__file__).parents[1] / "docs" / "soglie-analisi-locale.md").read_text("utf-8")
    for f in cfgmod.fields(MetricsConfig):
        assert f"`{f.name}`" in doc, f.name
    assert "config.toml" in doc


# ---------- M1: cache dei gruppi di duplicati ----------


def test_m1_duplicati_in_cache_e_invalidati(client, tmp_path, monkeypatch):
    sid = _sessione_analizzata(client, tmp_path / "foto")
    chiamate = []
    originale = defects.find_duplicates

    def conta(*args, **kwargs):
        chiamate.append(1)
        return originale(*args, **kwargs)

    monkeypatch.setattr(defects, "find_duplicates", conta)
    defects.clear_duplicate_cache()
    client.get(f"/api/sessions/{sid}/photos")
    client.get(f"/api/sessions/{sid}/photos")
    assert len(chiamate) == 1  # seconda richiesta: dalla cache
    client.app.state.config.metrics.duplicate_max_distance = 5  # soglie diverse
    client.get(f"/api/sessions/{sid}/photos")
    assert len(chiamate) == 2
    conn = db.connect()
    try:
        conn.execute(
            "DELETE FROM photo_metrics WHERE photo_id IN "
            "(SELECT id FROM photos WHERE session_id = ? LIMIT 1)",
            (sid,),
        )
        conn.commit()
    finally:
        conn.close()
    client.get(f"/api/sessions/{sid}/photos")  # metriche cambiate
    assert len(chiamate) == 3
    assert _post(client, f"/api/sessions/{sid}/analyze").status_code == 202
    _attendi(client, sid)
    client.get(f"/api/sessions/{sid}/photos")  # analisi rifatta
    assert len(chiamate) == 4


# ---------- M2: stato dell'analisi nella sessione e nell'elenco ----------


def test_m2_sessione_ed_elenco_riportano_l_analisi(client, tmp_path):
    sid = _sessione_analizzata(client, tmp_path / "foto")
    s = client.get(f"/api/sessions/{sid}").json()
    assert s["analysis_status"] == "done" and s["analyzed"] == 3
    voce = next(x for x in client.get("/api/sessions").json() if x["id"] == sid)
    assert voce["analysis_status"] == "done" and voce["analyzed"] == 3


# ---------- M3: motion_min_tiles in config.toml ----------


def test_m3_motion_min_tiles_in_config():
    assert MetricsConfig().motion_min_tiles == 4
    cfgmod.load_config()
    path = cfgmod.config_path()
    assert "motion_min_tiles = 4" in path.read_text()
    for cattivo in ("0", "17", "-3"):
        righe = [r for r in path.read_text().splitlines() if not r.startswith("motion_min_tiles")]
        path.write_text("\n".join(righe) + f"\nmotion_min_tiles = {cattivo}\n")
        with pytest.raises(ConfigError):
            cfgmod.load_config()


def test_m3_motion_min_tiles_usato_dall_analisi():
    m = varianti(SCENE["4"]())["mossa"]
    ok, buf = cv2.imencode(".jpg", m)
    norm = metrics.normalize_contrast(metrics.decode_gray(buf, 512), 10.0)
    assert metrics.motion_blur(norm, 4.0, 4)[0] is not None
    assert metrics.motion_blur(norm, 4.0, 16)[0] is not None  # tutte le zone hanno dettaglio
    cielo = np.full((384, 512), 120, np.uint8)
    cielo[:96, :128] = varianti(SCENE["4"]())["mossa"][:96, :128, 0]  # una sola zona dettagliata
    norm = metrics.normalize_contrast(cielo, 10.0)
    assert metrics.motion_blur(norm, 4.0, 1)[0] is not None
    assert metrics.motion_blur(norm, 4.0, 16) == (None, None)  # troppe poche zone valide


# ---------- M4: stato queued finché il worker è occupato ----------


def test_m4_analyze_in_coda_finche_il_worker_e_occupato(client, tmp_path):
    sid = _sessione_analizzata(client, tmp_path / "foto")
    conn = db.connect()
    try:
        conn.execute("DELETE FROM photo_metrics")
        conn.commit()
    finally:
        conn.close()
    via = threading.Event()
    client.app.state.jobs._pool.submit(via.wait, 30)  # worker occupato da un altro job
    try:
        r = _post(client, f"/api/sessions/{sid}/analyze")
        assert r.status_code == 202 and r.json() == {"analysis_status": "queued"}
        assert client.get(f"/api/sessions/{sid}/progress").json()["analysis"]["status"] == "queued"
        assert client.get(f"/api/sessions/{sid}").json()["analysis_status"] == "queued"
        # una seconda richiesta non accoda un altro job
        assert _post(client, f"/api/sessions/{sid}/analyze").json() == {"analysis_status": "queued"}
    finally:
        via.set()
    p = _attendi(client, sid)
    assert p["analysis"] == {"status": "done", "analyzed": 3, "total": 3}


def test_m4_riavvio_con_analisi_in_coda_la_segna_interrotta():
    from selecta.importer import mark_interrupted

    db.init_db()
    conn = db.connect()
    try:
        conn.execute(
            "INSERT INTO sessions (folder, status, analysis_status) VALUES ('/x', 'done', 'queued')"
        )
        conn.commit()
        mark_interrupted()
        stato = conn.execute("SELECT analysis_status FROM sessions").fetchone()[0]
    finally:
        conn.close()
    assert stato == "interrupted"


# ---------- M5: un solo campo motion_min_detail ----------


def test_m5_motion_min_detail_dichiarato_una_volta():
    sorgente = Path(cfgmod.__file__).read_text(encoding="utf-8")
    assert sorgente.count("motion_min_detail: float") == 1
    nomi = [f.name for f in cfgmod.fields(MetricsConfig)]
    assert len(nomi) == len(set(nomi))
