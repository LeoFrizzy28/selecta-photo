"""Test della Fase 7: valutazione AI a lotti con provider simulato.

Nessuna richiesta esce dal PC: i provider sono finti (`FintoProvider`) oppure provider veri con
un trasporto simulato (`TrasportoAnthropic`); una fixture blocca qualsiasi connessione verso
indirizzi non locali. Le attese per i 429 usano un orologio finto: i test non aspettano davvero.
Le chiavi sono finte e costruite a runtime.
"""

from __future__ import annotations

import base64
import hashlib
import io
import ipaddress
import json
import logging
import re
import socket
import threading
import time
import tomllib

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from selecta import config as cfgmod
from selecta import db
from selecta import evaluation as ev
from selecta.app import create_app
from selecta.config import Config, EvaluationConfig
from selecta.importer import mark_interrupted
from selecta.metrics import METRICS_VERSION
from selecta.profiles import GENERIC
from selecta.providers.base import Evaluation, ProviderError, VisionProvider
from selecta.providers.http import HttpResponse

CORPO = "Finta" + "0123456789abcdef" * 2
K_ANT = "sk-" + "ant-" + "api03-" + CORPO
STESSA_ORIGINE = {"Sec-Fetch-Site": "same-origin"}
CROSS = {"Sec-Fetch-Site": "cross-site", "Origin": "http://evil.example"}
CARTELLA_UTENTE = "Vacanze_Segrete_Rossi"  # non deve mai comparire nel prompt


# ---------- niente rete ----------


@pytest.fixture(autouse=True)
def niente_rete(monkeypatch):
    originale = socket.socket.connect

    def connect(self, addr):
        host = addr[0] if isinstance(addr, tuple) else addr
        try:
            locale = ipaddress.ip_address(host).is_loopback
        except ValueError:
            locale = host == "localhost"
        if not locale:
            raise AssertionError("connessione di rete nei test")
        return originale(self, addr)

    monkeypatch.setattr(socket.socket, "connect", connect)


# ---------- provider e orologio finti ----------


def scene_dal_prompt(prompt: str) -> list[list[int]]:
    return [
        [int(x) for x in m.group(1).split(", ")]
        for m in re.finditer(r"- Scene \d+: photos ([\d, ]+)", prompt)
    ]


def punteggio(img: bytes) -> int:
    return 1 + hashlib.sha256(img).digest()[0] % 10


def risposta_buona(images: list[bytes], prompt: str) -> dict:
    foto = [
        {"id": i, "score": punteggio(img), "reason": f"Photo {i} is fine.", "defects": []}
        for i, img in enumerate(images, start=1)
    ]
    best = []
    for n, membri in enumerate(scene_dal_prompt(prompt), start=1):
        top = max(membri, key=lambda i: (punteggio(images[i - 1]), -i))
        best.append({"scene": n, "photo": top})
    return {"photos": foto, "best": best}


class FintoProvider(VisionProvider):
    """Provider simulato. `script`: elenco di azioni consumate una per chiamata (poi `buona`).

    Un'azione è: "buona", "json_rotto", un `ProviderError`, una funzione (images, prompt)->testo.
    """

    name = "anthropic"

    def __init__(self, model="claude-haiku-5-5", script=(), tokens=(1000, 50), ritardo=0.0):
        super().__init__(model, transport=object())
        self.script = list(script)
        self.tokens = tokens
        self.ritardo = ritardo
        self.chiamate: list[tuple[list[bytes], str]] = []
        self.lock = threading.Lock()
        self.in_volo = 0
        self.max_in_volo = 0
        self.dichiarati = [0, 0]  # token dichiarati in totale

    def test_connection(self):
        return {}

    def evaluate(self, images, prompt):
        with self.lock:
            self.chiamate.append((list(images), prompt))
            azione = self.script.pop(0) if self.script else "buona"
            self.in_volo += 1
            self.max_in_volo = max(self.max_in_volo, self.in_volo)
        try:
            if self.ritardo:
                time.sleep(self.ritardo)
            if isinstance(azione, Exception):
                raise azione
            if azione == "buona":
                testo = json.dumps(risposta_buona(images, prompt))
            elif azione == "json_rotto":
                testo = "Sure! Here are the scores: photo one is great"
            else:
                testo = azione(images, prompt)
            tin, tout = self.tokens[0] + len(images), self.tokens[1] + len(images)
            with self.lock:
                self.dichiarati[0] += tin
                self.dichiarati[1] += tout
            from selecta.providers.base import parse_json_text

            return Evaluation(testo, parse_json_text(testo), tin, tout)
        finally:
            with self.lock:
                self.in_volo -= 1


class Orologio:
    """Orologio finto: `sleep` fa avanzare il tempo senza aspettare."""

    def __init__(self):
        self.ora = 1000.0
        self.attese: list[float] = []
        self.lock = threading.Lock()

    def __call__(self):
        with self.lock:
            return self.ora

    def sleep(self, secondi):
        with self.lock:
            self.attese.append(round(secondi, 3))
            self.ora += secondi


# ---------- dati di prova ----------


def _jpeg(lato_lungo=64, seme=0) -> bytes:
    rng = np.random.default_rng(seme)
    h = max(8, lato_lungo * 3 // 4)
    arr = rng.integers(0, 255, size=(h, lato_lungo, 3), dtype=np.uint8)
    out = io.BytesIO()
    Image.fromarray(arr).save(out, "JPEG", quality=80)
    return out.getvalue()


def _hist(chiari=0.0) -> bytes:
    h = np.zeros(256, dtype="<u4")
    h[100] = int(1000 * (1 - chiari))
    h[255] = int(1000 * chiari)
    return h.tobytes()


def semina(scene, *, strictness="standard", analysis="done", originali=None, seme=0) -> int:
    """Sessione importata e analizzata, con anteprime JPEG vere nella cache.

    `scene`: elenco di scene; ogni scena è un elenco di dict facoltativi con sharp, motion,
    clipped, lato. Le scene sono lontane 10 minuti tra loro: la Fase 5 le separa.
    Gli id delle foto (per scena) finiscono in `semina.ids`.
    """
    base = cfgmod.data_dir()
    conn = db.connect()
    try:
        sid = conn.execute(
            "INSERT INTO sessions (name, folder, status, analysis_status, strictness) "
            "VALUES ('s', ?, 'done', ?, ?)",
            (f"/home/u/{CARTELLA_UTENTE}", analysis, strictness),
        ).lastrowid
        semina.ids = []
        n = 0
        for k, scena in enumerate(scene):
            ids = []
            for j, f in enumerate(scena):
                n += 1
                f = f or {}
                dati = _jpeg(f.get("lato", 64), seme=seme * 10_000 + sid * 1000 + n)
                rel = f"cache/previews/ab/s{sid}_{n}.jpg"
                (base / rel).parent.mkdir(parents=True, exist_ok=True)
                (base / rel).write_bytes(dati)
                nome = f"IMG_{CARTELLA_UTENTE}_{n:04d}.jpg"
                percorso = f"/home/u/{CARTELLA_UTENTE}/{nome}"
                if originali is not None:
                    originali.append(percorso)
                pid = conn.execute(
                    "INSERT INTO photos (session_id, path, taken_at, preview_path) "
                    "VALUES (?,?,?,?)",
                    (sid, percorso, f"2024-05-01T{10 + k:02d}:00:{j:02d}", rel),
                ).lastrowid
                ids.append(pid)
                moto = f.get("motion", False)
                conn.execute(
                    "INSERT INTO photo_metrics (photo_id, sharpness, exposure, phash, "
                    "motion_ratio, motion_agreement, histogram, algo_version) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (
                        pid,
                        f.get("sharp", 200.0),
                        0.4,
                        f"{(0xAAAA_0000_0000_0000 + k * 0x0F0F_0F0F):016x}",
                        0.1 if moto else 0.9,
                        0.95 if moto else 0.2,
                        _hist(0.5 if f.get("clipped") else 0.0),
                        METRICS_VERSION,
                    ),
                )
            semina.ids.append(ids)
        conn.commit()
        return sid
    finally:
        conn.close()


def cfg_prova(**ev_kw) -> Config:
    cfg = Config()
    cfg.analysis.batch_size = ev_kw.pop("batch_size", 10)
    for k, v in ev_kw.items():
        setattr(cfg.evaluation, k, v)
    return cfg


def esegui(sid, provider, cfg=None, orologio=None, stop=None) -> tuple[str, ev.EvaluationRun]:
    orologio = orologio or Orologio()
    run = ev.EvaluationRun(
        sid, provider, cfg or cfg_prova(), stop, clock=orologio, sleep=orologio.sleep
    )
    return run.run(), run


def righe(sql, *args):
    conn = db.connect()
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def risultati(sid) -> dict[int, dict]:
    conn = db.connect()
    try:
        return ev.session_results(conn, sid)
    finally:
        conn.close()


def richieste(sid) -> list:
    return righe("SELECT * FROM ai_requests WHERE session_id = ? ORDER BY id", sid)


@pytest.fixture(autouse=True)
def database():
    db.init_db()


# ---------- 1. JSON non valido: una sola riprova ----------


def test_json_non_valido_due_volte_segna_errore_senza_ciclo():
    sid = semina([[{}, {}, {}]])
    p = FintoProvider(script=["json_rotto", "json_rotto", "json_rotto"])
    stato, _ = esegui(sid, p)
    assert stato == "failed"  # nessuna foto valutata: non è un successo (C3, I2)
    assert righe("SELECT eval_error FROM sessions WHERE id = ?", sid)[0][0] == "no_results"
    assert len(p.chiamate) == 2  # la prima e una sola riprova
    res = risultati(sid)
    assert all(res[pid]["error"] == "invalid_json" for pid in semina.ids[0])
    assert [r["outcome"] for r in richieste(sid)] == ["invalid_json", "invalid_json"]
    s = righe("SELECT eval_errors, eval_done FROM sessions WHERE id = ?", sid)[0]
    assert (s["eval_errors"], s["eval_done"]) == (3, 0)


def test_json_non_valido_poi_valido_salva_i_risultati():
    sid = semina([[{}, {}]])
    p = FintoProvider(script=["json_rotto", "buona"])
    esegui(sid, p)
    assert len(p.chiamate) == 2
    res = risultati(sid)
    assert all(res[pid]["score"] is not None for pid in semina.ids[0])
    assert [r["outcome"] for r in richieste(sid)] == ["invalid_json", "ok"]


def test_json_dentro_testo_o_blocco_di_codice_viene_letto():
    sid = semina([[{}, {}]])
    p = FintoProvider(
        script=[lambda im, pr: "Here you go:\n```json\n" + json.dumps(risposta_buona(im, pr))]
    )
    esegui(sid, p)
    assert len(p.chiamate) == 1
    assert all(risultati(sid)[pid]["score"] for pid in semina.ids[0])


# ---------- 2. 429: attesa progressiva e limite parallelo ----------


def test_429_attesa_progressiva_poi_successo():
    sid = semina([[{}, {}]])
    p = FintoProvider(script=[ProviderError("rate_limited")] * 3)
    orologio = Orologio()
    stato, _ = esegui(sid, p, cfg_prova(retry_base_seconds=2.0), orologio)
    assert stato == "done"
    assert orologio.attese == [2.0, 4.0, 8.0]  # raddoppia a ogni tentativo
    assert len(p.chiamate) == 4
    assert all(risultati(sid)[pid]["score"] for pid in semina.ids[0])
    esiti = [r["outcome"] for r in richieste(sid)]
    assert esiti == ["rate_limited"] * 3 + ["ok"]


def test_429_attesa_limitata_al_massimo():
    sid = semina([[{}]])
    p = FintoProvider(script=[ProviderError("rate_limited")] * 4)
    orologio = Orologio()
    esegui(sid, p, cfg_prova(retry_base_seconds=5, retry_max_seconds=12), orologio)
    assert orologio.attese == [5, 10, 12, 12]


def test_429_persistente_non_rompe_la_sessione():
    """Oltre i tentativi le foto del lotto risultano in errore, gli altri lotti proseguono."""
    sid = semina([[{}, {}], [{}, {}]])
    p = FintoProvider(script=[ProviderError("rate_limited")] * 3)
    cfg = cfg_prova(batch_size=2, max_retries=2, max_parallel=1)
    stato, _ = esegui(sid, p, cfg)
    assert stato == "done"
    res = risultati(sid)
    primo, secondo = semina.ids
    assert all(res[pid]["error"] == "rate_limited" for pid in primo)
    assert all(res[pid]["score"] for pid in secondo)
    # rilanciando, le foto in errore si rimandano (gli errori non sono cache)
    p2 = FintoProvider()
    esegui(sid, p2, cfg)
    assert len(p2.chiamate) == 1
    assert all(risultati(sid)[pid]["score"] for pid in primo)


def test_limite_di_richieste_in_parallelo():
    sid = semina([[{}] for _ in range(8)])
    p = FintoProvider(ritardo=0.05)
    esegui(sid, p, cfg_prova(batch_size=1, max_parallel=2))
    assert len(p.chiamate) == 8
    assert p.max_in_volo == 2


def test_un_429_mette_in_pausa_anche_le_altre_richieste():
    sid = semina([[{}], [{}], [{}]])
    eventi = []

    class Spia(FintoProvider):
        def evaluate(self, images, prompt):
            eventi.append(orologio())
            return super().evaluate(images, prompt)

    orologio = Orologio()
    p = Spia(script=[ProviderError("rate_limited")])
    esegui(sid, p, cfg_prova(batch_size=1, max_parallel=1, retry_base_seconds=3), orologio)
    assert orologio.attese == [3.0]
    assert eventi[1:] == [1003.0, 1003.0, 1003.0]  # tutte dopo la pausa


def test_errore_fatale_ferma_la_valutazione_senza_scritture_a_meta():
    sid = semina([[{}], [{}], [{}]])
    p = FintoProvider(script=["buona", ProviderError("invalid_key")])
    stato, _ = esegui(sid, p, cfg_prova(batch_size=1, max_parallel=1))
    assert stato == "failed"
    assert len(p.chiamate) == 2  # il terzo lotto non parte
    s = righe("SELECT eval_status, eval_error FROM sessions WHERE id = ?", sid)[0]
    assert (s["eval_status"], s["eval_error"]) == ("failed", "invalid_key")
    res = risultati(sid)
    assert res[semina.ids[0][0]]["score"]
    assert semina.ids[1][0] not in res and semina.ids[2][0] not in res


def test_eccezione_imprevista_del_provider_non_esce_con_il_suo_messaggio(caplog):
    sid = semina([[{}]])
    p = FintoProvider(script=[RuntimeError(f"boom {K_ANT} /home/u/{CARTELLA_UTENTE}")])
    caplog.set_level(logging.DEBUG)
    stato, _ = esegui(sid, p)
    assert stato == "failed"  # unica foto in errore: «no_results» (C3, I2)
    assert risultati(sid)[semina.ids[0][0]]["error"] == "bad_response"
    assert K_ANT not in caplog.text and CARTELLA_UTENTE not in caplog.text


# ---------- 3. lotti oltre la soglia di token ----------


def test_lotto_sopra_soglia_viene_spezzato():
    e = EvaluationConfig(max_batch_tokens=5000, tokens_per_photo=1500, prompt_tokens=600)
    lotto = [ev.Candidate(i, 1, "x", str(i)) for i in range(10)]
    parti = ev.split_over_threshold(lotto, e)
    assert [c.photo_id for p in parti for c in p] == list(range(10))  # ordine conservato
    assert all(ev.estimate_tokens(len(p), e) <= 5000 for p in parti)
    assert len(parti) > 1


def test_lotto_spezzato_anche_durante_la_valutazione():
    sid = semina([[{} for _ in range(10)]])
    p = FintoProvider()
    cfg = cfg_prova(batch_size=10, max_batch_tokens=5000, tokens_per_photo=1500, prompt_tokens=600)
    esegui(sid, p, cfg)
    assert len(p.chiamate) > 1
    assert all(len(im) <= 2 for im, _ in p.chiamate)  # 600 + 3*1500 > 5000
    assert sum(len(im) for im, _ in p.chiamate) == 10


def test_una_sola_foto_oltre_soglia_si_invia_comunque_da_sola():
    e = EvaluationConfig(max_batch_tokens=1000, tokens_per_photo=1500, prompt_tokens=600)
    lotto = [ev.Candidate(1, 1, "x", "h")]
    assert ev.split_over_threshold(lotto, e) == [lotto]


def test_lotti_rispettano_batch_size_e_tengono_insieme_le_scene():
    def scena(g, n):
        return [ev.Candidate(g * 100 + i, g, "x", "h") for i in range(n)]

    e = EvaluationConfig()
    lotti = ev.make_batches([scena(1, 3), scena(2, 4), scena(3, 25), scena(4, 2)], 10, e)
    assert all(len(b) <= 10 for b in lotti)
    assert sum(len(b) for b in lotti) == 34
    assert {c.scene for c in lotti[0]} == {1, 2}  # scene piccole insieme, intere


# ---------- 4. interruzione ----------


def test_interruzione_conserva_i_risultati_parziali():
    sid = semina([[{}, {}], [{}, {}], [{}, {}], [{}, {}]])
    stop = threading.Event()

    def ferma_dopo(images, prompt):
        stop.set()  # l'utente preme Stop mentre il secondo lotto è in volo
        return json.dumps(risposta_buona(images, prompt))

    p = FintoProvider(script=["buona", ferma_dopo])
    stato, _ = esegui(sid, p, cfg_prova(batch_size=2, max_parallel=1), stop=stop)
    assert stato == "cancelled"
    assert len(p.chiamate) == 2  # nessun lotto parte dopo lo stop
    res = risultati(sid)
    salvate = [pid for ids in semina.ids[:2] for pid in ids]
    assert sorted(res) == sorted(salvate)  # i due lotti completati, interi
    s = righe("SELECT eval_status, eval_done FROM sessions WHERE id = ?", sid)[0]
    assert (s["eval_status"], s["eval_done"]) == ("cancelled", 4)
    # ripresa: solo le foto mancanti
    p2 = FintoProvider()
    esegui(sid, p2, cfg_prova(batch_size=2, max_parallel=1))
    assert sum(len(im) for im, _ in p2.chiamate) == 4


def test_interruzione_durante_l_attesa_del_429():
    sid = semina([[{}]])
    stop = threading.Event()
    orologio = Orologio()

    def dormi(s):
        stop.set()
        orologio.sleep(s)

    p = FintoProvider(script=[ProviderError("rate_limited")])
    run = ev.EvaluationRun(sid, p, cfg_prova(), stop, clock=orologio, sleep=dormi)
    assert run.run() == "cancelled"
    assert len(p.chiamate) == 1
    assert risultati(sid) == {}
    assert [r["outcome"] for r in richieste(sid)] == ["rate_limited"]  # la richiesta c'è stata


def test_errore_durante_il_salvataggio_non_lascia_un_lotto_a_meta(monkeypatch):
    sid = semina([[{}, {}], [{}, {}]])
    originale = ev._replace_result
    conta = {"n": 0}

    def guasto(conn, pid, *a, **k):
        conta["n"] += 1
        if conta["n"] == 4:  # seconda foto del secondo lotto
            raise sqlite_errore()
        return originale(conn, pid, *a, **k)

    def sqlite_errore():
        import sqlite3

        return sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(ev, "_replace_result", guasto)
    stato, _ = esegui(sid, FintoProvider(), cfg_prova(batch_size=2, max_parallel=1))
    assert stato == "failed"
    res = risultati(sid)
    assert sorted(res) == sorted(semina.ids[0])  # il primo lotto intero, il secondo per niente
    # La richiesta del lotto fallito è stata inviata e pagata: resta nel contatore (C3, B1).
    assert len(richieste(sid)) == 2


# ---------- 5. cache ----------


def test_rilancio_non_rifa_le_richieste_in_cache():
    sid = semina([[{}, {}, {}], [{}, {}]])
    p = FintoProvider()
    esegui(sid, p)
    prima = len(p.chiamate)
    assert prima >= 1
    p2 = FintoProvider()
    stato, _ = esegui(sid, p2)
    assert stato == "done" and p2.chiamate == []
    s = righe("SELECT eval_cached, eval_done, eval_total FROM sessions WHERE id = ?", sid)[0]
    assert (s["eval_cached"], s["eval_done"], s["eval_total"]) == (5, 5, 5)
    assert len(richieste(sid)) == prima


def test_cambio_di_modello_o_di_versione_del_prompt_rifa_le_richieste(monkeypatch):
    sid = semina([[{}, {}]])
    esegui(sid, FintoProvider(model="claude-haiku-5-5"))
    altro = FintoProvider(model="claude-sonnet-5-5")
    esegui(sid, altro)
    assert len(altro.chiamate) == 1
    # tornando al primo modello la cache vale ancora
    di_nuovo = FintoProvider(model="claude-haiku-5-5")
    esegui(sid, di_nuovo)
    assert di_nuovo.chiamate == []
    monkeypatch.setattr(ev, "PROMPT_VERSION", "generic-2")
    nuova_versione = FintoProvider(model="claude-haiku-5-5")
    esegui(sid, nuova_versione)
    assert len(nuova_versione.chiamate) == 1


def test_cambio_di_provider_rifa_le_richieste():
    sid = semina([[{}]])
    esegui(sid, FintoProvider())

    class Altro(FintoProvider):
        name = "gemini"

    p = Altro(model="gemini-2.5-flash-lite")
    esegui(sid, p)
    assert len(p.chiamate) == 1


def test_cache_vale_tra_sessioni_con_le_stesse_anteprime():
    a = semina([[{}, {}]], seme=7)
    esegui(a, FintoProvider())
    conn = db.connect()
    try:  # stessa cartella importata di nuovo: le anteprime sono identiche
        b = conn.execute(
            "INSERT INTO sessions (name, folder, status, analysis_status) "
            "VALUES ('b', '/y', 'done', 'done')"
        ).lastrowid
        for r in conn.execute("SELECT * FROM photos WHERE session_id = ?", (a,)).fetchall():
            pid = conn.execute(
                "INSERT INTO photos (session_id, path, taken_at, preview_path) VALUES (?,?,?,?)",
                (b, r["path"], r["taken_at"], r["preview_path"]),
            ).lastrowid
            conn.execute(
                "INSERT INTO photo_metrics (photo_id, sharpness, exposure, phash, motion_ratio, "
                "motion_agreement, histogram, algo_version) SELECT ?, sharpness, exposure, "
                "phash, motion_ratio, motion_agreement, histogram, algo_version "
                "FROM photo_metrics WHERE photo_id = ?",
                (pid, r["id"]),
            )
        conn.commit()
    finally:
        conn.close()
    p = FintoProvider()
    esegui(b, p)
    assert p.chiamate == []
    res = risultati(b)
    assert len(res) == 2 and all(r["cached"] and r["score"] for r in res.values())


def test_chiave_della_cache_e_l_hash_dell_anteprima_inviata():
    sid = semina([[{}]])
    esegui(sid, FintoProvider())
    pid = semina.ids[0][0]
    rel = righe("SELECT preview_path FROM photos WHERE id = ?", pid)[0][0]
    attesa = hashlib.sha256((cfgmod.data_dir() / rel).read_bytes()).hexdigest()
    r = righe("SELECT * FROM ai_results WHERE photo_id = ?", pid)[0]
    assert (r["photo_hash"], r["provider"], r["model"], r["prompt_version"]) == (
        attesa,
        "anthropic",
        "claude-haiku-5-5",
        ev.prompt_key(GENERIC, "standard"),  # sessione senza profilo: generico (Fase 9)
    )


# ---------- 6. token ----------


def test_contatore_token_uguale_a_quanto_dichiarato_dal_provider():
    sid = semina([[{}, {}, {}], [{}, {}], [{}]])
    p = FintoProvider(script=["json_rotto"], tokens=(1234, 56))
    esegui(sid, p, cfg_prova(batch_size=3, max_parallel=1))
    reqs = richieste(sid)
    assert sum(r["tokens_in"] for r in reqs) == p.dichiarati[0]
    assert sum(r["tokens_out"] for r in reqs) == p.dichiarati[1]
    # la ripartizione per foto somma esattamente ai token delle richieste riuscite e riprovate
    per_foto = righe(
        "SELECT COALESCE(SUM(tokens_in),0), COALESCE(SUM(tokens_out),0) FROM ai_results "
        "WHERE status = 'ok'"
    )[0]
    assert tuple(per_foto) == tuple(p.dichiarati)
    conn = db.connect()
    try:
        prog = ev.progress_payload(conn, sid, 0)
    finally:
        conn.close()
    assert (prog["tokens_in"], prog["tokens_out"]) == tuple(p.dichiarati)
    assert prog["requests"] == len(p.chiamate)
    attesa = (p.dichiarati[0] * 0.10 + p.dichiarati[1] * 0.50) / 1e6  # prezzi di Haiku 5.5
    assert prog["cost"] == pytest.approx(attesa, abs=1e-6)


# ---------- 7. candidati e rigore ----------


def scene_con_difetti():
    return [[{"sharp": 10.0}, {"motion": True}, {"clipped": True}, {}]]


@pytest.mark.parametrize(
    "rigore,esclusi",
    [
        ("lenient", {0}),
        ("standard", {0, 1}),
        ("strict", {0, 1, 2}),
        ("normal", {0, 1}),  # valore della Fase 1 o sconosciuto: predefinito «standard»
    ],
)
def test_scarti_evidenti_esclusi_in_base_al_rigore(rigore, esclusi):
    sid = semina(scene_con_difetti(), strictness=rigore)
    p = FintoProvider()
    esegui(sid, p)
    ids = semina.ids[0]
    res = risultati(sid)
    assert set(res) == {ids[i] for i in range(4) if i not in esclusi}
    assert sum(len(im) for im, _ in p.chiamate) == 4 - len(esclusi)


def test_scena_tutta_scartata_non_si_invia():
    sid = semina([[{"sharp": 5.0}, {"sharp": 6.0}], [{}]])
    p = FintoProvider()
    esegui(sid, p)
    assert sum(len(im) for im, _ in p.chiamate) == 1


# ---------- 8. risposte anomale ----------


def _fissa(testo_o_dict):
    def f(images, prompt):
        return testo_o_dict if isinstance(testo_o_dict, str) else json.dumps(testo_o_dict)

    return f


def test_risposta_con_piu_o_meno_foto_e_valori_fuori_intervallo():
    sid = semina([[{}, {}, {}, {}]])
    lungo = " ".join(f"w{i}" for i in range(60))
    risposta = {
        "photos": [
            {"id": 1, "score": 0, "reason": lungo, "defects": "soft"},
            {"id": "2", "score": "15", "reason": None, "defects": ["a" * 200, 3, "noise"]},
            {"id": 3, "score": "abc"},  # punteggio non valido: come se mancasse
            {"id": 99, "score": 5},  # foto in più: ignorata
            {"id": 1, "score": 9},  # doppione: vale la prima
            "rumore",
        ],
        "best": [{"scene": 1, "photo": 4}, {"scene": 7, "photo": 1}],
    }
    p = FintoProvider(script=[_fissa(risposta)])
    stato, _ = esegui(sid, p)
    assert stato == "done" and len(p.chiamate) == 1
    a, b, c, d = semina.ids[0]
    res = risultati(sid)
    assert res[a]["score"] == 1.0 and len(res[a]["reason"].split()) == ev.MAX_REASON_WORDS
    assert res[a]["defects"] == []
    assert res[b]["score"] == 10.0 and res[b]["reason"] == ""
    assert res[b]["defects"] == ["a" * ev.MAX_DEFECT_CHARS, "noise"]
    assert res[c]["error"] == "missing" and res[d]["error"] == "missing"
    assert not res[a]["best"] and not res[b]["best"]  # la «migliore» indicata non ha punteggio


@pytest.mark.parametrize(
    "testo",
    [
        "",
        "[]",
        '{"photos": "none"}',
        '{"photos": [{"id": 1}]}',
        "null",
        '{"photos": [{"id": true, "score": 5}]}',
        '{"photos": [{"id": 1, "score": NaN}]}',
    ],
)
def test_risposte_senza_foto_valide_si_riprovano_una_volta(testo):
    sid = semina([[{}]])
    p = FintoProvider(script=[_fissa(testo), _fissa(testo)])
    esegui(sid, p)
    assert len(p.chiamate) == 2
    assert risultati(sid)[semina.ids[0][0]]["error"] == "invalid_json"


def test_migliore_dell_ai_appartiene_alla_scena():
    lotto = [ev.Candidate(10, 1, "x", "h"), ev.Candidate(11, 2, "x", "h")]
    risposta = {
        "photos": [{"id": 1, "score": 5}, {"id": 2, "score": 6}],
        "best": [{"scene": 1, "photo": 2}, {"scene": 2, "photo": 2}],  # 2 non è della scena 1
    }
    out = ev.parse_response(Evaluation(json.dumps(risposta), risposta), lotto)
    assert not out[10].best and out[11].best


# ---------- 9. sicurezza: solo anteprime, niente nomi, niente chiave ----------


def test_al_provider_vanno_solo_le_anteprime_e_nessun_nome():
    originali: list[str] = []
    sid = semina([[{}, {}], [{"lato": 2400}]], originali=originali)
    p = FintoProvider()
    esegui(sid, p)
    anteprime = {
        (cfgmod.data_dir() / r[0]).read_bytes()
        for r in righe("SELECT preview_path FROM photos WHERE session_id = ?", sid)
    }
    for immagini, prompt in p.chiamate:
        assert CARTELLA_UTENTE not in prompt and "IMG_" not in prompt and "/" not in prompt
        for img in immagini:
            with Image.open(io.BytesIO(img)) as im:
                assert max(im.size) <= 1024 * ev.SEND_TOLERANCE  # anche se la cache è più grande
            assert img in anteprime or max(Image.open(io.BytesIO(img)).size) == 1024


def test_nessuna_scrittura_fuori_dalla_cartella_dati(tmp_path):
    utente = tmp_path / "cartella_utente"
    utente.mkdir()
    (utente / "a.jpg").write_bytes(_jpeg())
    prima = sorted(p.name for p in utente.iterdir())
    sid = semina([[{}, {}]])
    esegui(sid, FintoProvider())
    assert sorted(p.name for p in utente.iterdir()) == prima


# ---------- 10. API ----------


class TrasportoAnthropic:
    """Trasporto simulato che risponde come la Messages API di Anthropic."""

    def __init__(self, blocca: threading.Event | None = None):
        self.chiamate: list[dict] = []
        self.blocca = blocca
        self.lock = threading.Lock()

    def request(self, method, url, headers, body, timeout):
        with self.lock:
            self.chiamate.append({"url": url, "headers": headers, "body": body})
        if self.blocca is not None:
            self.blocca.wait(10)
        content = body["messages"][0]["content"]
        images = [base64.b64decode(c["source"]["data"]) for c in content if c["type"] == "image"]
        prompt = next(c["text"] for c in content if c["type"] == "text")
        testo = json.dumps(risposta_buona(images, prompt))
        return HttpResponse(
            200,
            {
                "content": [{"type": "text", "text": testo}],
                "usage": {"input_tokens": 500 + len(images), "output_tokens": 40},
            },
        )


def configura(provider="anthropic", key=K_ANT, **extra):
    cfg = Config()
    cfg.provider.name = provider
    if key:
        cfg.provider.api_key = key
        cfg.provider.key_provider = "anthropic"
    for k, v in extra.items():
        setattr(cfg.ollama, k, v)
    cfgmod.save_config(cfg)


@pytest.fixture
def app_client(tmp_path):
    configura()
    app = create_app(frontend_dist=tmp_path / "dist-assente")
    with TestClient(app, headers=STESSA_ORIGINE) as client:
        app.state.provider_transport = TrasportoAnthropic()
        orologio = Orologio()
        app.state.eval_jobs.clock = orologio
        app.state.eval_jobs.sleep = orologio.sleep
        yield app, client


def attendi(app):
    app.state.eval_jobs.wait(30)


def test_api_stima_avvio_progresso_e_risultati(app_client, caplog):
    app, client = app_client
    caplog.set_level(logging.DEBUG)
    sid = semina([[{}, {}, {}], [{}, {}], [{"sharp": 3.0}]])
    stima = client.post(f"/api/sessions/{sid}/evaluate/estimate")
    assert stima.status_code == 200, stima.text
    e = stima.json()
    assert (e["photos"], e["candidates"], e["excluded"], e["cached"]) == (6, 5, 1, 0)
    assert e["requests"] == 1 and e["to_evaluate"] == 5
    # Fase 9: stima con la taratura di pricing.toml (Haiku: 940 token per foto, 40 per
    # richiesta oltre al testo del prompt; in uscita 110 per foto e 120 per richiesta).
    assert e["tokens_out"] == 5 * 110 + 120
    assert 5 * 940 + 40 < e["tokens_in"] < 5 * 940 + 40 + 1000
    attesa = (e["tokens_in"] * 0.10 + e["tokens_out"] * 0.50) / 1e6
    assert e["cost"] == pytest.approx(attesa, abs=1e-4)
    assert app.state.provider_transport.chiamate == []  # la stima non contatta il provider

    r = client.post(f"/api/sessions/{sid}/evaluate")
    assert r.status_code == 202, r.text
    attendi(app)
    prog = client.get(f"/api/sessions/{sid}/evaluate/progress").json()
    assert prog["status"] == "done"
    assert (prog["total"], prog["done"], prog["errors"], prog["requests"]) == (5, 5, 0, 1)
    assert prog["tokens_in"] == 505 and prog["tokens_out"] == 40
    assert prog["model"] == "claude-haiku-5-5"

    foto = {f["id"]: f for f in client.get(f"/api/sessions/{sid}/photos").json()}
    valutate = [pid for ids in semina.ids[:2] for pid in ids]
    assert all(foto[pid]["ai"]["score"] for pid in valutate)
    assert foto[semina.ids[2][0]]["ai"] is None  # scarto evidente: non valutato
    gruppi = client.get(f"/api/sessions/{sid}/groups").json()
    for g in gruppi:
        punteggi = {pid: foto[pid]["ai"]["score"] for pid in g["photo_ids"] if foto[pid]["ai"]}
        if punteggi:
            assert g["ai_pick"] in g["photo_ids"]
            assert punteggi[g["ai_pick"]] == max(punteggi.values())
        else:
            assert g["ai_pick"] is None

    # la chiave non compare in risposte, log o database
    for testo in (stima.text, r.text, json.dumps(prog), caplog.text):
        assert K_ANT not in testo
    assert K_ANT.encode() not in cfgmod.db_path().read_bytes()

    # rilancio: nessuna nuova richiesta
    n = len(app.state.provider_transport.chiamate)
    assert client.post(f"/api/sessions/{sid}/evaluate/estimate").json()["requests"] == 0
    assert client.post(f"/api/sessions/{sid}/evaluate").status_code == 202
    attendi(app)
    assert len(app.state.provider_transport.chiamate) == n


def test_api_al_provider_solo_anteprime_e_chiave_solo_nell_intestazione(app_client):
    app, client = app_client
    sid = semina([[{}, {}]])
    client.post(f"/api/sessions/{sid}/evaluate")
    attendi(app)
    (c,) = app.state.provider_transport.chiamate
    assert c["headers"]["Authorization"] == f"Bearer {K_ANT}"
    assert K_ANT not in json.dumps(c["body"]) and K_ANT not in c["url"]
    anteprime = {
        (cfgmod.data_dir() / r[0]).read_bytes()
        for r in righe("SELECT preview_path FROM photos WHERE session_id = ?", sid)
    }
    content = c["body"]["messages"][0]["content"]
    inviate = [base64.b64decode(x["source"]["data"]) for x in content if x["type"] == "image"]
    assert set(inviate) == anteprime
    assert CARTELLA_UTENTE not in json.dumps(c["body"])


def test_api_gruppo_migliore_coerente_dopo_unione(app_client):
    app, client = app_client
    sid = semina([[{}, {}], [{}, {}]])
    client.post(f"/api/sessions/{sid}/evaluate")
    attendi(app)
    gruppi = client.get(f"/api/sessions/{sid}/groups").json()
    unione = client.post(
        f"/api/sessions/{sid}/groups/merge", json={"group_ids": [g["id"] for g in gruppi]}
    )
    assert unione.status_code == 200
    (g,) = unione.json()
    foto = {f["id"]: f for f in client.get(f"/api/sessions/{sid}/photos").json()}
    best = max(g["photo_ids"], key=lambda pid: foto[pid]["ai"]["score"])
    assert foto[g["ai_pick"]]["ai"]["score"] == foto[best]["ai"]["score"]


def test_api_interruzione(app_client):
    app, client = app_client
    sblocca = threading.Event()
    app.state.provider_transport = TrasportoAnthropic(blocca=sblocca)
    sid = semina([[{}], [{}], [{}], [{}]])
    cfg = app.state.config
    cfg.analysis.batch_size = 1
    cfg.evaluation.max_parallel = 1
    assert client.post(f"/api/sessions/{sid}/evaluate").status_code == 202
    assert client.get(f"/api/sessions/{sid}/evaluate/progress").json()["status"] == "running"
    # valutazione già in corso: 409, per la stessa sessione e per un'altra
    assert client.post(f"/api/sessions/{sid}/evaluate").json()["detail"]["error"] == (
        "evaluation_running"
    )
    altra = semina([[{}]])
    r = client.post(f"/api/sessions/{altra}/evaluate")
    assert r.status_code == 409 and r.json()["detail"]["error"] == "evaluation_busy"
    # Fase 12 (test instabile, circa 1 volta su 5): annullare solo quando il primo lotto è
    # davvero in volo, altrimenti l'annullamento arriva prima della richiesta e done resta 0.
    fine = time.monotonic() + 5
    while not app.state.provider_transport.chiamate and time.monotonic() < fine:
        time.sleep(0.01)
    assert client.post(f"/api/sessions/{sid}/evaluate/cancel").status_code == 200
    sblocca.set()  # il lotto in volo finisce e viene salvato
    attendi(app)
    prog = client.get(f"/api/sessions/{sid}/evaluate/progress").json()
    assert prog["status"] == "cancelled"
    assert prog["done"] == 1 and prog["requests"] == 1
    assert client.post(f"/api/sessions/{sid}/evaluate/cancel").status_code == 409


def test_api_errori_4xx_puliti(app_client, tmp_path):
    app, client = app_client
    sid = semina([[{}]])
    for url in ("evaluate", "evaluate/estimate", "evaluate/cancel"):
        r = client.post(f"/api/sessions/999/{url}")
        assert r.status_code == 404, url
    assert client.get("/api/sessions/999/evaluate/progress").status_code == 404
    for bad in ("0", "-1", str(2**63), "abc"):
        assert client.post(f"/api/sessions/{bad}/evaluate").status_code == 422
        assert client.get(f"/api/sessions/{bad}/evaluate/progress").status_code == 422
    # analisi locale non finita
    non_pronta = semina([[{}]], analysis="running")
    r = client.post(f"/api/sessions/{non_pronta}/evaluate")
    assert r.status_code == 409 and r.json()["detail"]["error"] == "analysis_not_finished"
    # importazione non finita
    conn = db.connect()
    try:
        imp = conn.execute(
            "INSERT INTO sessions (name, folder, status) VALUES ('i', '/i', 'processing')"
        ).lastrowid
        vuota = conn.execute(
            "INSERT INTO sessions (name, folder, status, analysis_status) "
            "VALUES ('v', '/v', 'done', 'done')"
        ).lastrowid
        conn.commit()
    finally:
        conn.close()
    r = client.post(f"/api/sessions/{imp}/evaluate/estimate")
    assert r.status_code == 409 and r.json()["detail"]["error"] == "import_not_finished"
    r = client.post(f"/api/sessions/{vuota}/evaluate")
    assert r.status_code == 409 and r.json()["detail"]["error"] == "no_analyzed_photos"
    # nessuna chiave
    app.state.config.provider.api_key = ""
    r = client.post(f"/api/sessions/{sid}/evaluate")
    assert r.status_code == 409 and r.json()["detail"]["error"] == "no_key"
    # Ollama non configurato
    app.state.config.provider.name = "ollama"
    r = client.post(f"/api/sessions/{sid}/evaluate/estimate")
    assert r.status_code == 409 and r.json()["detail"]["error"] == "provider_not_configured"
    # corpo inatteso o metodo sbagliato: niente 500
    assert client.post(f"/api/sessions/{sid}/evaluate", content=b"\x00\xff").status_code < 500
    assert client.get(f"/api/sessions/{sid}/evaluate").status_code in (404, 405)
    assert app.state.provider_transport.chiamate == []


def test_api_ollama_stima_senza_costo(app_client):
    app, client = app_client
    app.state.config.provider.name = "ollama"
    app.state.config.ollama.model = "llava"
    sid = semina([[{}, {}]])
    e = client.post(f"/api/sessions/{sid}/evaluate/estimate").json()
    assert e["local"] is True and e["cost"] == 0


def test_api_richieste_cross_site_rifiutate(app_client):
    _, client = app_client
    sid = semina([[{}]])
    for metodo, url in (
        ("post", "evaluate"),
        ("post", "evaluate/estimate"),
        ("post", "evaluate/cancel"),
        ("get", "evaluate/progress"),
    ):
        r = getattr(client, metodo)(f"/api/sessions/{sid}/{url}", headers=CROSS)
        assert r.status_code == 403, url
    assert righe("SELECT eval_status FROM sessions WHERE id = ?", sid)[0][0] == "idle"


def test_api_errore_del_provider_con_la_chiave_nel_corpo(app_client, caplog):
    app, client = app_client
    caplog.set_level(logging.DEBUG)

    class Rifiuta:
        chiamate: list = []

        def request(self, method, url, headers, body, timeout):
            self.chiamate.append(1)
            return HttpResponse(401, {"error": {"type": "authentication_error", "message": K_ANT}})

    app.state.provider_transport = Rifiuta()
    sid = semina([[{}]])
    client.post(f"/api/sessions/{sid}/evaluate")
    attendi(app)
    prog = client.get(f"/api/sessions/{sid}/evaluate/progress")
    assert prog.json()["status"] == "failed" and prog.json()["error"] == "invalid_key"
    assert K_ANT not in prog.text and K_ANT not in caplog.text


def test_valutazione_rimasta_in_corso_risulta_interrotta_al_riavvio():
    sid = semina([[{}]])
    conn = db.connect()
    try:
        conn.execute("UPDATE sessions SET eval_status = 'running' WHERE id = ?", (sid,))
        conn.commit()
    finally:
        conn.close()
    mark_interrupted()
    assert righe("SELECT eval_status FROM sessions WHERE id = ?", sid)[0][0] == "interrupted"


# ---------- 11. configurazione ----------


def test_config_nuova_ha_la_sezione_evaluation():
    cfgmod.load_config()
    raw = tomllib.loads(cfgmod.config_path().read_text())
    assert raw["evaluation"]["max_batch_tokens"] == EvaluationConfig().max_batch_tokens
    assert raw["evaluation"]["max_parallel"] == EvaluationConfig().max_parallel


def test_config_esistente_viene_completata_con_evaluation():
    path = cfgmod.config_path()
    path.write_text("[app]\nport = 8000\n\n[analysis]\nbatch_size = 12  # mio\n")
    cfg = cfgmod.load_config()
    testo = path.read_text()
    assert "batch_size = 12  # mio" in testo  # i valori dell'utente restano
    raw = tomllib.loads(testo)
    assert raw["evaluation"]["max_retries"] == EvaluationConfig().max_retries
    assert cfg.evaluation == EvaluationConfig()


def test_config_valori_dell_utente_in_evaluation_restano():
    path = cfgmod.config_path()
    path.write_text("[evaluation]\nmax_parallel = 3\n")
    cfg = cfgmod.load_config()
    assert cfg.evaluation.max_parallel == 3
    raw = tomllib.loads(path.read_text())
    assert raw["evaluation"]["max_parallel"] == 3
    assert raw["evaluation"]["max_batch_tokens"] == EvaluationConfig().max_batch_tokens


@pytest.mark.parametrize(
    "riga",
    [
        "max_parallel = 0",
        "max_batch_tokens = 10",
        "max_retries = 99",
        "retry_base_seconds = -1",
        "retry_base_seconds = 100.0\nretry_max_seconds = 10.0",
    ],
)
def test_config_evaluation_non_valida_rifiutata(riga):
    cfgmod.config_path().write_text(f"[evaluation]\n{riga}\n")
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.load_config()


def test_attesa_per_il_429_visibile_nel_progresso():
    sid = semina([[{}]])
    orologio = Orologio()
    run = ev.EvaluationRun(sid, FintoProvider(), cfg_prova(), clock=orologio, sleep=orologio.sleep)
    run._pause(7.5)
    assert run.retry_in() == 7.5
    orologio.sleep(5)
    assert run.retry_in() == 2.5
    conn = db.connect()
    try:
        conn.execute("UPDATE sessions SET eval_status = 'running' WHERE id = ?", (sid,))
        assert ev.progress_payload(conn, sid, run.retry_in())["retry_in"] == 2.5
    finally:
        conn.close()
