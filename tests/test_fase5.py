"""Test della Fase 5: raggruppamento per scene, endpoint, unione e divisione manuali."""

import sys
import time
import tomllib
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))  # scene_sintetiche sta accanto a questo file

from scene_sintetiche import aliante, elicottero, frutta, strada  # noqa: E402

from selecta import config as cfgmod  # noqa: E402
from selecta import db, groups  # noqa: E402
from selecta.app import create_app  # noqa: E402
from selecta.config import GroupingConfig  # noqa: E402
from selecta.groups import Shot, group_shots, parse_taken, recommended  # noqa: E402
from selecta.metrics import METRICS_VERSION  # noqa: E402

ORIGIN_OK = f"http://127.0.0.1:{cfgmod.DEFAULT_PORT}"
CROSS = {"Sec-Fetch-Site": "cross-site", "Origin": "http://evil.example"}
CFG = GroupingConfig()
GRANDE = 2**63  # un id oltre il massimo di SQLite


# ---------- strumenti ----------


def hist_di(luma: int) -> np.ndarray:
    """Istogramma normalizzato concentrato attorno a una luminosità (0-255)."""
    h = np.zeros(256)
    h[max(0, luma - 8) : luma + 8] = 1.0
    return h / h.sum()


def shot(i, taken, phash=0xAAAA_AAAA_AAAA_AAAA, luma=100, sharp=100.0) -> Shot:
    return Shot(i, taken, phash, hist_di(luma), sharp)


def ids(gruppi) -> list[list[int]]:
    return [[s.id for s in g] for g in gruppi]


def t(secondi: float) -> float:
    return 1_700_000_000.0 + secondi


# ---------- 1. algoritmo (puro) ----------


def test_raffica_di_12_scatti_nello_stesso_secondo_e_un_solo_gruppo():
    scatti = [shot(i, t(0)) for i in range(1, 13)]  # stesso orario EXIF (precisione al secondo)
    assert ids(group_shots(scatti, CFG)) == [list(range(1, 13))]


def test_raffica_di_12_scatti_in_pochi_secondi_e_un_solo_gruppo():
    # 12 scatti in 6 secondi, con il soggetto che si sposta: l'hash cambia un poco ad ogni scatto
    scatti = [shot(i, t(i * 0.5), phash=0xAAAA_AAAA_AAAA_AAAA ^ (0b111 << i)) for i in range(12)]
    assert len(list(group_shots(scatti, CFG))) == 1


def test_scatti_lontani_nel_tempo_restano_separati_anche_se_simili():
    scatti = [shot(1, t(0)), shot(2, t(1)), shot(3, t(600)), shot(4, t(601))]
    assert ids(group_shots(scatti, CFG)) == [[1, 2], [3, 4]]


def test_scatti_vicini_ma_diversi_restano_separati():
    diverso = 0x5555_5555_5555_5555  # distanza 64 bit dall'altro
    scatti = [shot(1, t(0)), shot(2, t(2), phash=diverso, luma=220)]
    assert ids(group_shots(scatti, CFG)) == [[1], [2]]


def test_la_somiglianza_dell_istogramma_basta_se_l_hash_e_lontano():
    scatti = [shot(1, t(0)), shot(2, t(2), phash=0x5555_5555_5555_5555)]  # stessa luminosità
    assert ids(group_shots(scatti, CFG)) == [[1, 2]]


def test_foto_senza_exif_si_raggruppano_per_aspetto():
    scatti = [
        shot(1, None),
        shot(2, None),  # simile alla precedente
        shot(3, None, phash=0x5555_5555_5555_5555, luma=230),  # diversa
    ]
    assert ids(group_shots(scatti, CFG)) == [[1, 2], [3]]


def test_foto_senza_exif_e_senza_metriche_non_rompono_nulla():
    vuote = [Shot(i, None, None, None, None) for i in range(1, 4)]
    assert ids(group_shots(vuote, CFG)) == [[1], [2], [3]]
    assert list(group_shots([], CFG)) == []
    # orario noto ma nessuna metrica (analisi non ancora fatta): conta solo l'orario
    senza_metriche = [Shot(1, t(0), None, None, None), Shot(2, t(3), None, None, None)]
    assert ids(group_shots(senza_metriche, CFG)) == [[1, 2]]


def test_foto_con_e_senza_exif_nella_stessa_sessione():
    scatti = [shot(1, t(0)), shot(2, t(1)), shot(3, None), shot(4, None, luma=240, phash=0x5555)]
    # la 3 non ha orario: si decide sull'aspetto, e somiglia alla 2
    assert ids(group_shots(scatti, CFG)) == [[1, 2, 3], [4]]


def test_soglie_modificabili():
    scatti = [shot(1, t(0)), shot(2, t(30))]
    assert len(list(group_shots(scatti, CFG))) == 2
    larga = GroupingConfig(time_gap_seconds=60)
    assert len(list(group_shots(scatti, larga))) == 1


def test_gruppo_e_memoria_costante_consuma_un_iteratore():
    visti = []

    def sorgente():
        for i in range(1, 2001):
            visti.append(i)
            yield shot(i, t(i * 100))  # tutti lontani: 2000 gruppi

    primo = next(group_shots(sorgente(), CFG))
    assert [s.id for s in primo] == [1]
    assert len(visti) == 2  # ha letto solo il necessario, non l'intera sequenza


def test_foto_consigliata_e_la_piu_nitida():
    g = [shot(1, t(0), sharp=40.0), shot(2, t(1), sharp=300.0), shot(3, t(2), sharp=120.0)]
    assert recommended(g) == 2
    assert recommended([Shot(5, None, None, None, None), Shot(6, None, None, None, None)]) == 5
    assert recommended([Shot(5, None, None, None, None), shot(6, None, sharp=1.0)]) == 6
    assert recommended([]) is None


def test_orari_non_validi_valgono_come_senza_exif():
    assert parse_taken(None) is None and parse_taken("") is None
    assert parse_taken("non una data") is None
    assert parse_taken("2024-05-01T10:20:30") is not None
    assert parse_taken("0000-00-00T00:00:00") is None


# ---------- 2. configurazione [grouping] ----------


def test_config_nuova_ha_la_sezione_grouping_con_i_predefiniti():
    cfg = cfgmod.load_config()
    assert cfg.grouping == GroupingConfig()
    raw = tomllib.loads(cfgmod.config_path().read_text("utf-8"))
    assert set(raw["grouping"]) == {
        "time_gap_seconds",
        "phash_max_distance",
        "histogram_min_similarity",
    }


def test_config_senza_grouping_viene_completata_senza_toccare_i_valori():
    cfgmod.load_config()
    path = cfgmod.config_path()
    testo = path.read_text("utf-8")
    prima = testo[: testo.index("[grouping]")] + testo[testo.index("[metrics]") :]
    prima = prima.replace("blur_threshold = 50.0", "blur_threshold = 77.0  # mio commento")
    path.write_text(prima, "utf-8")
    cfg = cfgmod.load_config()
    dopo = path.read_text("utf-8")
    assert "blur_threshold = 77.0  # mio commento" in dopo
    assert "[grouping]" in dopo and cfg.grouping == GroupingConfig()
    assert cfg.metrics.blur_threshold == 77.0
    assert cfgmod.load_config() == cfg  # secondo avvio: stabile
    assert path.read_text("utf-8") == dopo


def test_config_valori_dell_utente_in_grouping_restano():
    cfgmod.load_config()
    path = cfgmod.config_path()
    path.write_text(
        path.read_text("utf-8").replace("time_gap_seconds = 10.0", "time_gap_seconds = 25.5")
    )
    assert cfgmod.load_config().grouping.time_gap_seconds == 25.5


@pytest.mark.parametrize(
    "riga",
    [
        "time_gap_seconds = 0",
        "time_gap_seconds = -3",
        "time_gap_seconds = inf",
        "phash_max_distance = 65",
        "histogram_min_similarity = 0",
        "histogram_min_similarity = 1.5",
    ],
)
def test_config_grouping_non_valida_rifiutata(riga):
    cfgmod.load_config()
    path = cfgmod.config_path()
    nome = riga.split("=")[0].strip()
    righe = [r for r in path.read_text().splitlines() if not r.startswith(nome + " ")]
    path.write_text("\n".join(righe).replace("[grouping]", f"[grouping]\n{riga}"))
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.load_config()


# ---------- 3. API ----------


@pytest.fixture
def client():
    with TestClient(create_app()) as c:
        yield c


def semina(foto, status="done") -> int:
    """Crea una sessione con foto già importate e analizzate (senza toccare il disco).

    `foto`: elenco di dict con name, taken, phash, luma, sharp (None = metrica assente).
    Restituisce l'id della sessione; gli id delle foto sono in `semina.ids`.
    """
    conn = db.connect()
    try:
        sid = conn.execute(
            "INSERT INTO sessions (name, folder, status) VALUES ('s', '/x', ?)", (status,)
        ).lastrowid
        semina.ids = []
        for f in foto:
            pid = conn.execute(
                "INSERT INTO photos (session_id, path, taken_at, preview_path) VALUES (?,?,?,?)",
                (sid, f"/x/{f['name']}", f.get("taken"), f"cache/{f['name']}"),
            ).lastrowid
            semina.ids.append(pid)
            if f.get("phash") is not None:
                hist = (hist_di(f.get("luma", 100)) * 1000).astype("<u4").tobytes()
                conn.execute(
                    "INSERT INTO photo_metrics (photo_id, sharpness, exposure, phash, histogram, "
                    "algo_version) VALUES (?,?,?,?,?,?)",
                    (pid, f.get("sharp", 100.0), 0.4, f"{f['phash']:016x}", hist, METRICS_VERSION),
                )
        conn.commit()
        return sid
    finally:
        conn.close()


def scatto(nome, secondi, **extra):
    base = "2024-05-01T10:"
    m, s = divmod(int(secondi), 60)
    taken = None if secondi is None else f"{base}{m:02d}:{s:02d}"
    return {"name": nome, "taken": taken, "phash": 0xAAAA_AAAA_AAAA_AAAA, **extra}


def scene_prova():
    """12 scatti di raffica nello stesso secondo, 3 lontani nel tempo, 2 senza EXIF."""
    foto = [scatto(f"raf_{i:02d}.jpg", 0, sharp=50.0 + i) for i in range(12)]  # più nitido: ultimo
    foto.append(scatto("lontana_1.jpg", 600, phash=0x0F0F_0F0F_0F0F_0F0F, luma=30, sharp=80.0))
    foto.append(scatto("lontana_2.jpg", 1800, phash=0x3333_3333_3333_3333, luma=210, sharp=90.0))
    foto.append(scatto("lontana_3.jpg", 3000, phash=0x0F0F_0F0F_0F0F_0F0F, luma=30, sharp=70.0))
    foto.append(
        {"name": "senza_exif_a.jpg", "taken": None, "phash": 0x1234_5678_9ABC_DEF0, "luma": 60}
    )
    foto.append(
        {"name": "senza_exif_b.jpg", "taken": None, "phash": 0x1234_5678_9ABC_DEF1, "luma": 60}
    )
    return foto


def prendi(client, sid):
    r = client.get(f"/api/sessions/{sid}/groups")
    assert r.status_code == 200, r.text
    return r.json()


def test_raffica_di_12_forma_un_solo_gruppo(client):
    sid = semina(scene_prova())
    g = prendi(client, sid)
    prima = g[0]
    assert prima["count"] == 12 and prima["index"] == 1
    assert prima["photo_ids"] == semina.ids[:12]
    assert prima["recommended_photo"] == semina.ids[11]  # la più nitida


def test_scatti_lontani_nel_tempo_restano_in_gruppi_separati(client):
    sid = semina(scene_prova())
    g = prendi(client, sid)
    # raffica, 3 lontane, 1 gruppo delle 2 senza EXIF
    assert [x["count"] for x in g] == [12, 1, 1, 1, 2]
    assert [x["index"] for x in g] == [1, 2, 3, 4, 5]
    assert g[1]["start"] == "2024-05-01T10:10:00"


def test_foto_senza_exif_non_rompono_il_raggruppamento(client):
    sid = semina(scene_prova())
    g = prendi(client, sid)
    assert g[-1]["photo_ids"] == semina.ids[-2:]
    assert g[-1]["start"] is None and g[-1]["end"] is None
    assert g[-1]["recommended_photo"] in semina.ids[-2:]


def test_sessione_senza_foto_e_senza_metriche(client):
    assert prendi(client, semina([])) == []
    sid = semina([{"name": "a.jpg", "taken": None}, {"name": "b.jpg", "taken": None}])
    assert [x["count"] for x in prendi(client, sid)] == [1, 1]  # nessun dato: ognuna a sé


def test_sessione_inesistente_o_con_id_enorme(client):
    assert client.get("/api/sessions/999/groups").status_code == 404
    assert client.get(f"/api/sessions/{GRANDE}/groups").status_code == 422
    assert client.get("/api/sessions/0/groups").status_code == 422


def test_lo_stato_dell_elaborazione_e_in_get_sessione(client):
    sid = semina(scene_prova())
    s = client.get(f"/api/sessions/{sid}").json()
    for campo in ("status", "total", "processed", "skipped", "analysis_status", "analyzed"):
        assert campo in s
    assert s["status"] == "done"
    p = client.get(f"/api/sessions/{sid}/progress").json()
    assert (p["status"], p["analysis"]["status"], p["analysis"]["analyzed"]) == (
        s["status"],
        s["analysis_status"],
        s["analyzed"],
    )


# ---------- 4. cache e invalidazione ----------


def conta_calcoli(monkeypatch) -> list:
    chiamate = []
    originale = groups.group_shots

    def spia(shots, cfg):
        chiamate.append(1)
        return originale(shots, cfg)

    monkeypatch.setattr(groups, "group_shots", spia)
    return chiamate


def test_i_gruppi_si_calcolano_una_volta_e_si_ricalcolano_se_cambiano_i_dati(client, monkeypatch):
    chiamate = conta_calcoli(monkeypatch)
    sid = semina(scene_prova())
    prendi(client, sid)
    prendi(client, sid)
    prendi(client, sid)
    assert len(chiamate) == 1  # in cache
    conn = db.connect()
    pid = conn.execute(
        "INSERT INTO photos (session_id, path, taken_at, preview_path) VALUES (?, '/x/n.jpg', "
        "'2024-05-01T11:50:00', 'cache/n.jpg')",
        (sid,),
    ).lastrowid
    conn.commit()
    conn.close()
    g = prendi(client, sid)
    assert len(chiamate) == 2 and any(pid in x["photo_ids"] for x in g)  # dati cambiati


def test_i_gruppi_si_ricalcolano_se_cambiano_le_soglie(monkeypatch):
    with TestClient(create_app()) as c:
        sid = semina([scatto("a.jpg", 0), scatto("b.jpg", 30)])
        assert [x["count"] for x in prendi(c, sid)] == [1, 1]
    path = cfgmod.config_path()
    path.write_text(path.read_text().replace("time_gap_seconds = 10.0", "time_gap_seconds = 60.0"))
    with TestClient(create_app()) as c:  # riavvio con la soglia più larga
        assert [x["count"] for x in prendi(c, sid)] == [2]


def test_i_gruppi_vengono_preparati_dal_job_dopo_l_analisi(tmp_path):
    cartella = tmp_path / "foto"
    cartella.mkdir()
    _scrivi(cartella / "a.jpg", elicottero(11), "2024:05:01 10:00:00")
    with TestClient(create_app()) as c:
        r = c.post("/api/sessions", json={"folder": str(cartella)}, headers={"Origin": ORIGIN_OK})
        sid = r.json()["id"]
        _attendi(c, sid)
        conn = db.connect()
        try:  # senza nessuna richiesta a /groups: già nel database
            n = conn.execute("SELECT COUNT(*) FROM groups WHERE session_id = ?", (sid,)).fetchone()[
                0
            ]
        finally:
            conn.close()
        assert n == 1


# ---------- 5. unione e divisione manuali ----------


def test_unione_manuale_persiste_al_riavvio():
    with TestClient(create_app()) as c:
        sid = semina(scene_prova())
        g = prendi(c, sid)
        a, b = g[1]["id"], g[2]["id"]
        r = c.post(
            f"/api/sessions/{sid}/groups/merge", json={"group_ids": [a, b]}, headers=CROSS_OK
        )
        assert r.status_code == 200
        dopo = r.json()
        assert [x["count"] for x in dopo] == [12, 2, 1, 2]
        assert dopo[1]["recommended_photo"] == semina.ids[13]  # più nitida: 90 contro 80
    with TestClient(create_app()) as c:  # nuova app = riavvio del server
        again = prendi(c, sid)
        assert again == dopo


def test_divisione_manuale_persiste_al_riavvio():
    with TestClient(create_app()) as c:
        sid = semina(scene_prova())
        g = prendi(c, sid)
        raffica = g[0]
        meta = raffica["photo_ids"][6:]
        r = c.post(
            f"/api/sessions/{sid}/groups/{raffica['id']}/split",
            json={"photo_ids": meta},
            headers=CROSS_OK,
        )
        assert r.status_code == 200
        dopo = r.json()
        assert [x["count"] for x in dopo][:2] == [6, 6]
        assert dopo[0]["photo_ids"] == raffica["photo_ids"][:6]
        assert dopo[1]["photo_ids"] == meta
        assert dopo[1]["recommended_photo"] == semina.ids[11]  # la più nitida del nuovo gruppo
        assert dopo[0]["recommended_photo"] == semina.ids[5]
    with TestClient(create_app()) as c:
        assert prendi(c, sid) == dopo


def test_le_modifiche_manuali_non_si_perdono_se_cambiano_le_soglie():
    with TestClient(create_app()) as c:
        sid = semina([scatto("a.jpg", 0), scatto("b.jpg", 30), scatto("c.jpg", 60)])
        g = prendi(c, sid)
        assert [x["count"] for x in g] == [1, 1, 1]
        r = c.post(
            f"/api/sessions/{sid}/groups/merge", json={"group_ids": [g[0]["id"], g[1]["id"]]}
        )
        manuale = r.json()
    path = cfgmod.config_path()
    path.write_text(path.read_text().replace("time_gap_seconds = 10.0", "time_gap_seconds = 600.0"))
    with TestClient(create_app()) as c:
        assert prendi(c, sid) == manuale  # niente ricalcolo automatico sopra il lavoro dell'utente


def test_dopo_una_modifica_le_foto_nuove_hanno_un_gruppo():
    with TestClient(create_app()) as c:
        sid = semina([scatto("a.jpg", 0), scatto("b.jpg", 100)])
        g = prendi(c, sid)
        c.post(f"/api/sessions/{sid}/groups/merge", json={"group_ids": [g[0]["id"], g[1]["id"]]})
        conn = db.connect()
        conn.execute(
            "INSERT INTO photos (session_id, path, preview_path) VALUES (?, '/x/z.jpg', 'cache/z')",
            (sid,),
        )
        conn.commit()
        conn.close()
        assert [x["count"] for x in prendi(c, sid)] == [2, 1]


CROSS_OK = {"Origin": ORIGIN_OK}


# ---------- 6. sicurezza e input anomali ----------


def endpoint_di_scrittura(sid, gid):
    return [
        (f"/api/sessions/{sid}/groups/merge", {"group_ids": [gid, gid + 1]}),
        (f"/api/sessions/{sid}/groups/{gid}/split", {"photo_ids": [1]}),
    ]


def test_richieste_cross_site_rifiutate_su_ogni_endpoint(client):
    sid = semina(scene_prova())
    g = prendi(client, sid)
    for url, corpo in endpoint_di_scrittura(sid, g[1]["id"]):
        assert client.post(url, json=corpo, headers=CROSS).status_code == 403, url
        assert (
            client.post(url, json=corpo, headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
        ), url
        assert (
            client.post(url, json=corpo, headers={"Origin": "http://evil.example"}).status_code
            == 403
        )
    assert client.get(f"/api/sessions/{sid}/groups", headers=CROSS).status_code == 403
    assert prendi(client, sid) == g  # nulla è cambiato


def test_same_origin_accettato(client):
    sid = semina(scene_prova())
    g = prendi(client, sid)
    r = client.post(
        f"/api/sessions/{sid}/groups/merge",
        json={"group_ids": [g[1]["id"], g[2]["id"]]},
        headers={"Sec-Fetch-Site": "same-origin"},
    )
    assert r.status_code == 200


def test_id_enormi_danno_422_mai_500(client):
    sid = semina(scene_prova())
    g = prendi(client, sid)[0]["id"]
    casi = [
        ("post", f"/api/sessions/{GRANDE}/groups/merge", {"group_ids": [g, g + 1]}),
        ("post", f"/api/sessions/{sid}/groups/merge", {"group_ids": [GRANDE, g]}),
        ("post", f"/api/sessions/{sid}/groups/merge", {"group_ids": [-1, g]}),
        ("post", f"/api/sessions/{sid}/groups/merge", {"group_ids": [0, g]}),
        ("post", f"/api/sessions/{GRANDE}/groups/{g}/split", {"photo_ids": [1]}),
        ("post", f"/api/sessions/{sid}/groups/{GRANDE}/split", {"photo_ids": [1]}),
        ("post", f"/api/sessions/{sid}/groups/0/split", {"photo_ids": [1]}),
        ("post", f"/api/sessions/{sid}/groups/{g}/split", {"photo_ids": [GRANDE]}),
        ("post", f"/api/sessions/{sid}/groups/{g}/split", {"photo_ids": [-5]}),
    ]
    for metodo, url, corpo in casi:
        r = getattr(client, metodo)(url, json=corpo, headers=CROSS_OK)
        assert r.status_code == 422, (url, corpo, r.status_code)


def test_input_anomali_danno_errori_4xx_puliti(client):
    sid = semina(scene_prova())
    g = prendi(client, sid)
    a, b = g[1]["id"], g[2]["id"]
    merge = f"/api/sessions/{sid}/groups/merge"
    split = f"/api/sessions/{sid}/groups/{g[0]['id']}/split"

    def post(url, corpo):
        return client.post(url, json=corpo, headers=CROSS_OK).status_code

    assert post(merge, {"group_ids": []}) == 422  # lista vuota
    assert post(merge, {"group_ids": [a]}) == 400  # un solo gruppo
    assert post(merge, {"group_ids": [a, a]}) == 400  # un gruppo con se stesso
    assert post(merge, {"group_ids": [a, 999999]}) == 404  # gruppo inesistente
    assert post(merge, {"group_ids": ["\x00", a]}) == 422  # byte nullo al posto di un id
    assert post(merge, {"group_ids": ["1", a]}) == 422  # stringa al posto di un numero
    assert post(merge, {"group_ids": [True, a]}) == 422
    assert post(merge, {"group_ids": [a, b], "extra": 1}) == 422
    assert post(merge, {}) == 422
    assert client.post(merge, content=b"\x00\xff", headers=CROSS_OK).status_code == 422
    assert post(split, {"photo_ids": []}) == 422  # lista vuota
    assert post(split, {"photo_ids": [999999]}) == 400  # foto che non esiste
    assert post(split, {"photo_ids": semina.ids[:12]}) == 400  # tutte: resterebbe un gruppo vuoto
    assert post(f"/api/sessions/{sid}/groups/999999/split", {"photo_ids": [1]}) == 404
    assert post("/api/sessions/999999/groups/merge", {"group_ids": [a, b]}) == 404
    assert prendi(client, sid) == g  # nessuna modifica parziale


def test_gruppi_e_foto_di_un_altra_sessione_sono_rifiutati(client):
    s1 = semina(scene_prova())
    ids1 = list(semina.ids)
    s2 = semina([scatto("x1.jpg", 0), scatto("x2.jpg", 500)])
    ids2 = list(semina.ids)
    g1, g2 = prendi(client, s1), prendi(client, s2)
    r = client.post(
        f"/api/sessions/{s1}/groups/merge",
        json={"group_ids": [g1[0]["id"], g2[0]["id"]]},
        headers=CROSS_OK,
    )
    assert r.status_code == 404
    r = client.post(
        f"/api/sessions/{s1}/groups/{g1[0]['id']}/split",
        json={"photo_ids": [ids2[0]]},
        headers=CROSS_OK,
    )
    assert r.status_code == 400
    r = client.post(
        f"/api/sessions/{s1}/groups/{g2[0]['id']}/split",
        json={"photo_ids": [ids2[0]]},
        headers=CROSS_OK,
    )
    assert r.status_code == 404  # gruppo di un'altra sessione
    assert prendi(client, s1) == g1 and prendi(client, s2) == g2
    assert ids1 and ids2


# ---------- 7. con foto vere (EXIF scritto con Pillow) ----------


def _scrivi(path: Path, img_bgr: np.ndarray, quando: str | None, qualita=88) -> None:
    img = Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB))
    exif = Image.Exif()
    if quando:
        exif.get_ifd(0x8769)[0x9003] = quando  # DateTimeOriginal
    img.save(path, "JPEG", quality=qualita, exif=exif)


def _attendi(c, sid, timeout=120):
    fine = time.time() + timeout
    while time.time() < fine:
        p = c.get(f"/api/sessions/{sid}/progress").json()
        if p["status"] == "done" and p["analysis"]["status"] in ("done", "failed"):
            return p
        time.sleep(0.05)
    raise AssertionError("analisi non terminata")


def test_foto_vere_raffica_lontane_e_senza_exif(tmp_path):
    cartella = tmp_path / "foto"
    cartella.mkdir()
    base = elicottero(11)
    for i in range(12):  # raffica: stessa scena con piccoli spostamenti, tutta nello stesso secondo
        mossa = np.roll(base, (i % 3, i % 4), axis=(0, 1))
        _scrivi(cartella / f"a_raffica_{i:02d}.jpg", mossa, "2024:05:01 10:00:00", 80 + i)
    _scrivi(cartella / "b_aliante.jpg", aliante(22), "2024:05:01 11:00:00")
    _scrivi(cartella / "c_strada.jpg", strada(33), "2024:05:01 12:30:00")
    _scrivi(cartella / "z_frutta_1.jpg", frutta(44), None)  # senza EXIF
    _scrivi(cartella / "z_frutta_2.jpg", frutta(44), None, 70)
    with TestClient(create_app()) as c:
        sid = c.post("/api/sessions", json={"folder": str(cartella)}, headers=CROSS_OK).json()["id"]
        assert _attendi(c, sid)["analysis"]["status"] == "done"
        g = prendi(c, sid)
        nomi = {p["id"]: p["name"] for p in c.get(f"/api/sessions/{sid}/photos").json()}
        elenco = [[nomi[i] for i in x["photo_ids"]] for x in g]
        assert [len(x) for x in elenco] == [12, 1, 1, 2], elenco
        assert all(n.startswith("a_raffica") for n in elenco[0])
        assert elenco[1] == ["b_aliante.jpg"] and elenco[2] == ["c_strada.jpg"]
        assert elenco[3] == ["z_frutta_1.jpg", "z_frutta_2.jpg"]
        # La più nitida del gruppo è una foto del gruppo
        assert g[0]["recommended_photo"] in g[0]["photo_ids"]
