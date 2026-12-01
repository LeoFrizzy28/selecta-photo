"""Test della Fase 9: profili per genere, livelli di rigore, pricing.toml, stima dei costi.

Nessuna rete: provider simulati (fixture `niente_rete` della Fase 7). Le chiavi sono finte e
costruite a runtime.
"""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import logging
import math
import os
import shutil
import sqlite3
import sys
import tomllib
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from selecta import config as cfgmod
from selecta import db
from selecta import evaluation as ev
from selecta import pricing as pricingmod
from selecta import profiles as profmod
from selecta.app import create_app
from selecta.config import Config, ConfigError, GroupingConfig
from selecta.providers.base import Evaluation, VisionProvider, parse_json_text
from selecta.providers.catalog import catalog_payload, default_model, effective_model
from selecta.providers.http import HttpResponse

sys.path.insert(0, str(Path(__file__).parent))
from test_fase7 import (  # noqa: E402, F401  (fixture automatiche: niente_rete, database)
    CROSS,
    K_ANT,
    STESSA_ORIGINE,
    FintoProvider,
    Orologio,
    database,
    esegui,
    niente_rete,
    righe,
    risposta_buona,
    risultati,
    semina,
)

ROOT = Path(__file__).resolve().parents[1]
ENORME = 2**63


# ---------- utilità ----------


def imposta_profilo(sid: int, genere: str, rigore: str | None = None) -> None:
    conn = db.connect()
    try:
        conn.execute("UPDATE sessions SET genre = ? WHERE id = ?", (genere, sid))
        if rigore is not None:
            conn.execute("UPDATE sessions SET strictness = ? WHERE id = ?", (rigore, sid))
        conn.commit()
    finally:
        conn.close()


def scrivi_profilo(nome: str, testo: str) -> Path:
    cartella = cfgmod.data_dir() / "profiles"
    cartella.mkdir(parents=True, exist_ok=True)
    path = cartella / nome
    path.write_text(testo, encoding="utf-8")
    return path


PROFILO_DRONE = """
name = "Drone / Aerial"
description = "Aerial photos taken with a drone."
prompt = "These are aerial drone photos. Prefer level horizons and strong patterns."

[[criteria]]
name = "Level horizon"
weight = 4
description = "The horizon is straight."

[[criteria]]
name = "Graphic pattern"
weight = 2
"""


def configura(provider="anthropic", key=K_ANT, **sezioni):
    cfg = Config()
    cfg.provider.name = provider
    if key:
        cfg.provider.api_key = key
        cfg.provider.key_provider = "anthropic"
    for sezione, valori in sezioni.items():
        for k, v in valori.items():
            setattr(getattr(cfg, sezione), k, v)
    cfgmod.save_config(cfg)
    return cfg


class TrasportoAnthropic:
    """Messages API simulata; i token dichiarati come li conterebbe Anthropic (vedi sotto)."""

    def __init__(self):
        self.chiamate: list[dict] = []

    def request(self, method, url, headers, body, timeout):
        self.chiamate.append({"url": url, "headers": headers, "body": body})
        content = body["messages"][0]["content"]
        images = [base64.b64decode(c["source"]["data"]) for c in content if c["type"] == "image"]
        prompt = next(c["text"] for c in content if c["type"] == "text")
        testo = json.dumps(risposta_buona(images, prompt))
        tin, tout = token_realistici(images, prompt, testo)
        return HttpResponse(
            200,
            {
                "content": [{"type": "text", "text": testo}],
                "usage": {"input_tokens": tin, "output_tokens": tout},
            },
        )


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


# ---------- 1. profili: file dichiarativi ----------


def test_profili_inclusi_con_i_nomi_dell_interfaccia(app_client):
    _, client = app_client
    r = client.get("/api/profiles")
    assert r.status_code == 200
    assert [(p["id"], p["name"]) for p in r.json()] == [
        ("aviation", "Aviation / Spotting"),
        ("nature", "Nature / Wildlife"),
        ("portrait", "Portrait"),
        ("urban", "Urban / Street"),
        ("automotive", "Automotive"),
    ]
    assert all(set(p) == {"id", "name", "description"} for p in r.json())  # niente prompt


def test_profili_diversi_producono_prompt_diversi_per_lo_stesso_gruppo():
    profili = profmod.load_profiles()
    lotto = [ev.Candidate(i, 1 + i // 2, "", "") for i in range(4)]
    a = ev.build_prompt(lotto, profili["aviation"], "standard")
    b = ev.build_prompt(lotto, profili["portrait"], "standard")
    assert a != b
    assert "Airframe sharpness (weight 3)" in a and "Airframe sharpness" not in b
    assert "Eyes (weight 3)" in b and "Expression (weight 3)" in b
    assert "Genre: Aviation / Spotting." in a and "Genre: Portrait." in b
    # formato della risposta invariato
    formato = a[a.index("Reply with JSON only") :]
    assert formato == b[b.index("Reply with JSON only") :]
    assert '{"photos": [{"id": 1, "score": 7' in formato
    # lo stesso gruppo: stesse scene in entrambi
    assert "- Scene 1: photos 1, 2" in a and "- Scene 1: photos 1, 2" in b


def test_nuovo_profilo_senza_modificare_il_codice(app_client):
    app, client = app_client
    scrivi_profilo("drone.toml", PROFILO_DRONE)
    ids = [p["id"] for p in client.get("/api/profiles").json()]
    assert "drone" in ids
    cartella = cfgmod.data_dir() / "foto"
    cartella.mkdir()
    r = client.post(
        "/api/sessions", json={"folder": str(cartella), "genre": "drone", "strictness": "strict"}
    )
    assert r.status_code == 201, r.text
    assert r.json()["profile"] == {"id": "drone", "name": "Drone / Aerial"}
    # il prompt inviato contiene criteri e pesi del nuovo profilo
    sid = semina([[{}, {}]])
    imposta_profilo(sid, "drone", "standard")
    p = FintoProvider()
    esegui(sid, p)
    prompt = p.chiamate[0][1]
    assert "Genre: Drone / Aerial." in prompt
    assert "- Level horizon (weight 4): The horizon is straight." in prompt
    assert "- Graphic pattern (weight 2)" in prompt


def test_profilo_dell_utente_sostituisce_quello_incluso():
    testo = PROFILO_DRONE.replace("Drone / Aerial", "My Portrait")
    scrivi_profilo("portrait.toml", "order = 30\n" + testo)
    profili = profmod.load_profiles()
    assert profili["portrait"].name == "My Portrait" and profili["portrait"].source == "user"
    assert list(profili)[:5] == ["aviation", "nature", "portrait", "urban", "automotive"]


NON_VALIDI = {
    "rotto.toml": "name = [",
    "senza_prompt.toml": 'name = "x"\ndescription = "y"\ncriteria = [{name = "a", weight = 1}]',
    "peso_alto.toml": PROFILO_DRONE.replace("weight = 4", "weight = 99"),
    "peso_testo.toml": PROFILO_DRONE.replace("weight = 4", 'weight = "4"'),
    "peso_bool.toml": PROFILO_DRONE.replace("weight = 4", "weight = true"),
    "pesi_zero.toml": PROFILO_DRONE.replace("weight = 4", "weight = 0").replace(
        "weight = 2", "weight = 0"
    ),
    "prompt_lungo.toml": PROFILO_DRONE.replace(
        'prompt = "These', 'prompt = "' + "x" * (profmod.MAX_PROMPT + 1) + " These"
    ),
    "troppi.toml": PROFILO_DRONE
    + "".join(f'\n[[criteria]]\nname = "c{i}"\nweight = 1\n' for i in range(profmod.MAX_CRITERIA)),
    "chiave_extra.toml": PROFILO_DRONE + '\nexec = "import os"\n',
    "nessun_criterio.toml": 'name = "x"\ndescription = "y"\nprompt = "z"\ncriteria = []',
    "controllo.toml": PROFILO_DRONE.replace("Drone / Aerial", "Drone\\u0007"),
    "Maiuscole.toml": PROFILO_DRONE,
    "con spazio.toml": PROFILO_DRONE,
    "generic.toml": PROFILO_DRONE,
    "binario.toml": None,
    # marcatori riservati del prompt (S-B)
    "marcatore_prompt.toml": PROFILO_DRONE.replace("Prefer level", ">>> Prefer level"),
    "marcatore_prompt_aperto.toml": PROFILO_DRONE.replace("Prefer level", "<<< Prefer level"),
    "marcatore_nome.toml": PROFILO_DRONE.replace("Drone / Aerial", "Drone >>>"),
    "marcatore_criterio.toml": PROFILO_DRONE.replace("Graphic pattern", "Graphic <<<< pattern"),
    "marcatore_descrizione.toml": PROFILO_DRONE.replace("horizon is straight", "horizon >>> is"),
}


def test_profili_non_validi_ignorati_senza_fermare_l_app(app_client, caplog, tmp_path):
    _, client = app_client
    caplog.set_level(logging.WARNING)
    for nome, testo in NON_VALIDI.items():
        if testo is None:
            (cfgmod.data_dir() / "profiles" / nome).write_bytes(b"\xff\xfe\x00name")
        else:
            scrivi_profilo(nome, testo)
    # collegamento simbolico verso un file valido fuori dalla cartella: ignorato
    fuori = tmp_path / "fuori.toml"
    fuori.write_text(PROFILO_DRONE, encoding="utf-8")
    os.symlink(fuori, cfgmod.data_dir() / "profiles" / "link.toml")
    # file troppo grande
    scrivi_profilo("grande.toml", PROFILO_DRONE + "#" * profmod.MAX_FILE_BYTES)
    scrivi_profilo("drone.toml", PROFILO_DRONE)  # uno valido accanto agli altri
    r = client.get("/api/profiles")
    assert r.status_code == 200
    ids = [p["id"] for p in r.json()]
    assert ids == ["aviation", "nature", "portrait", "urban", "automotive", "drone"]
    assert "ignored" in caplog.text
    assert "import os" not in caplog.text  # mai il contenuto dei file nei log


def test_cartella_dei_profili_come_collegamento_simbolico_ignorata(tmp_path):
    altrove = tmp_path / "altrove"
    altrove.mkdir()
    (altrove / "drone.toml").write_text(PROFILO_DRONE, encoding="utf-8")
    os.symlink(altrove, cfgmod.data_dir() / "profiles")
    assert "drone" not in profmod.load_profiles()


def test_profilo_incluso_non_valido_non_ferma_gli_altri(tmp_path):
    inclusi = tmp_path / "inclusi"
    shutil.copytree(profmod.BUILTIN_DIR, inclusi)
    (inclusi / "nature.toml").write_text("name = 1", encoding="utf-8")
    profili = profmod.load_profiles(builtin_dir=inclusi)
    assert "nature" not in profili and "aviation" in profili


@pytest.mark.parametrize(
    "genere",
    [
        "../aviation",
        "..",
        "a/b",
        "a\\b",
        "/etc/passwd",
        "aviation.toml",
        "AVIATION",
        "generic",
        "inesistente",
        "x" * 41,
        "",
        "avia\x00tion",
        "%2e%2e",
    ],
)
def test_id_di_profilo_non_valido_rifiutato_senza_500(app_client, genere):
    _, client = app_client
    cartella = cfgmod.data_dir() / "foto"
    cartella.mkdir(exist_ok=True)
    r = client.post("/api/sessions", json={"folder": str(cartella), "genre": genere})
    assert r.status_code == 422, r.text
    assert righe("SELECT COUNT(*) FROM sessions")[0][0] == 0


def test_id_di_profilo_di_tipo_sbagliato_rifiutato(app_client):
    _, client = app_client
    cartella = cfgmod.data_dir() / "foto"
    cartella.mkdir()
    for genere in (None, 5, ["aviation"], {"id": "aviation"}):
        r = client.post("/api/sessions", json={"folder": str(cartella), "genre": genere})
        assert r.status_code == 422


def test_id_del_profilo_non_diventa_mai_un_percorso(monkeypatch):
    letti: list[str] = []
    originale = profmod._load_file

    def spia(pid, path, source):
        letti.append(str(path))
        return originale(pid, path, source)

    monkeypatch.setattr(profmod, "_load_file", spia)
    assert profmod.resolve_profile("../../etc/passwd") is profmod.GENERIC
    assert all("passwd" not in p for p in letti)


# ---------- 2. cache: profilo, rigore, contenuto del file ----------


def test_cache_invalidata_da_cambio_di_profilo_e_riusata_a_parita():
    sid = semina([[{}, {}], [{}]])
    imposta_profilo(sid, "aviation")
    a = FintoProvider()
    esegui(sid, a)
    assert len(a.chiamate) == 1
    # stesso profilo, stesso file: nessuna richiesta nuova
    di_nuovo = FintoProvider()
    esegui(sid, di_nuovo)
    assert di_nuovo.chiamate == []
    # altro profilo: prompt diverso e nessun riuso della cache
    imposta_profilo(sid, "portrait")
    b = FintoProvider()
    esegui(sid, b)
    assert len(b.chiamate) == 1
    assert b.chiamate[0][1] != a.chiamate[0][1]
    chiavi = {r[0] for r in righe("SELECT DISTINCT prompt_version FROM ai_results")}
    assert len(chiavi) == 2
    # di nuovo il primo profilo: la sua cache vale ancora
    imposta_profilo(sid, "aviation")
    c = FintoProvider()
    esegui(sid, c)
    assert c.chiamate == []
    assert all(r["score"] for r in risultati(sid).values())


def test_cache_invalidata_dal_cambio_di_rigore():
    sid = semina([[{}, {}]])
    imposta_profilo(sid, "nature", "standard")
    esegui(sid, FintoProvider())
    imposta_profilo(sid, "nature", "lenient")
    p = FintoProvider()
    esegui(sid, p)
    assert len(p.chiamate) == 1
    assert "Be tolerant" in p.chiamate[0][1]
    imposta_profilo(sid, "nature", "standard")
    q = FintoProvider()
    esegui(sid, q)
    assert q.chiamate == []


def test_modificare_il_file_del_profilo_invalida_la_cache():
    scrivi_profilo("drone.toml", PROFILO_DRONE)
    sid = semina([[{}]])
    imposta_profilo(sid, "drone")
    esegui(sid, FintoProvider())
    stesso = FintoProvider()
    esegui(sid, stesso)
    assert stesso.chiamate == []
    scrivi_profilo("drone.toml", PROFILO_DRONE.replace("weight = 4", "weight = 5"))
    cambiato = FintoProvider()
    esegui(sid, cambiato)
    assert len(cambiato.chiamate) == 1
    assert "Level horizon (weight 5)" in cambiato.chiamate[0][1]


def test_chiave_della_cache_contiene_versione_profilo_rigore_e_impronta():
    p = profmod.load_profiles()["aviation"]
    chiave = ev.prompt_key(p, "strict")
    impronta_testi = ev.fixed_text_digest("strict")[:12]
    assert chiave == f"{ev.PROMPT_VERSION}:aviation:strict:{p.digest[:16]}:{impronta_testi}"
    assert ev.prompt_key(p, "normal") == ev.prompt_key(p, "standard")


# ---------- 3. rigore: soglie lette da config.toml ----------


def test_sezione_rigor_aggiunta_ai_config_esistenti_con_i_valori_predefiniti():
    path = cfgmod.config_path()
    path.write_text('[app]\nport = 8000\n\n[provider]\nname = "gemini"\n', encoding="utf-8")
    cfg = cfgmod.load_config()
    testo = path.read_text(encoding="utf-8")
    dati = tomllib.loads(testo)
    assert dati["rigor"]["standard_min_sharpness"] == 50.0
    assert dati["rigor"]["strict_clean_pick"] is True
    assert dati["models"]["anthropic"] == "claude-haiku-5-5"
    assert dati["app"] == {"port": 8000}  # il resto è identico
    assert cfg.rigor == cfgmod.RigorConfig()


def test_endpoint_rigor_mostra_le_soglie_vere_del_file(tmp_path):
    configura(rigor={"lenient_min_sharpness": 12.5, "strict_min_sharpness": 99.0})
    app = create_app(frontend_dist=tmp_path / "x")
    with TestClient(app, headers=STESSA_ORIGINE) as client:
        r = client.get("/api/rigor")
    assert r.status_code == 200
    livelli = {lv["id"]: lv for lv in r.json()["levels"]}
    assert livelli["lenient"]["min_sharpness"] == 12.5
    assert livelli["standard"]["min_sharpness"] == 50.0
    assert livelli["strict"] == {
        "id": "strict",
        "min_sharpness": 99.0,
        "reject_motion": True,
        "reject_exposure": True,
        "clean_pick": True,
    }
    assert r.json()["motion_ratio_threshold"] == Config().metrics.motion_ratio_threshold


def test_cambiare_le_soglie_nel_file_cambia_il_comportamento():
    scene = [[{"sharp": 60.0}, {"sharp": 200.0}, {"motion": True}, {"clipped": True}]]
    sid = semina(scene, strictness="standard")
    cfg = Config()
    conn = db.connect()
    try:
        _, _, esclusi = ev.select_candidates(conn, sid, cfg, "standard")
        assert esclusi == 1  # solo la mossa (60 > 50)
        path = cfgmod.config_path()
        cfgmod.save_config(cfg)
        testo = path.read_text(encoding="utf-8")
        testo = testo.replace("standard_min_sharpness = 50.0", "standard_min_sharpness = 70.0")
        testo = testo.replace("standard_reject_exposure = false", "standard_reject_exposure = true")
        path.write_text(testo, encoding="utf-8")
        nuova = cfgmod.load_config()
        _, _, esclusi = ev.select_candidates(conn, sid, nuova, "standard")
        assert esclusi == 3  # 60 < 70, mossa, bruciata
    finally:
        conn.close()


@pytest.mark.parametrize(
    "rigore,esclusi",
    [("lenient", {0}), ("standard", {0, 1}), ("strict", {0, 1, 2, 3})],
)
def test_scarti_evidenti_per_livello_con_le_soglie_predefinite(rigore, esclusi):
    # 0: nitidezza 20 (sotto tutte le soglie); 1: mossa; 2: bruciata; 3: nitidezza 65
    scene = [[{"sharp": 20.0}, {"motion": True}, {"clipped": True}, {"sharp": 65.0}, {}]]
    sid = semina(scene, strictness=rigore)
    p = FintoProvider()
    esegui(sid, p)
    ids = semina.ids[0]
    assert set(risultati(sid)) == {ids[i] for i in range(5) if i not in esclusi}


def test_rigore_non_valido_nel_file_rifiutato():
    cfg = Config()
    cfg.rigor.strict_min_sharpness = float("nan")
    with pytest.raises(ConfigError):
        cfg.validate()


def _tenute(client, sid) -> list[int]:
    r = client.get(f"/api/sessions/{sid}/decisions")
    assert r.status_code == 200, r.text
    return r.json()["kept"]


def test_strict_solo_la_migliore_per_scena_e_nessuna_se_sono_tutte_scarti(app_client):
    _, client = app_client
    scene = [[{"sharp": 40.0}, {"sharp": 45.0}], [{}, {}, {}]]
    sid = semina(scene, strictness="strict")
    tenute = _tenute(client, sid)
    # scena 1: tutte sotto 80 (scarti per Strict) -> nessuna proposta; scena 2: una sola
    assert len(tenute) == 1 and tenute[0] in semina.ids[1]
    sid2 = semina(scene, strictness="standard")
    tenute2 = _tenute(client, sid2)
    # Standard: la scena 1 propone comunque la consigliata dall'analisi locale
    assert len(tenute2) == 2


def test_strict_l_utente_puo_tenere_a_mano_una_foto_scartata(app_client):
    _, client = app_client
    sid = semina([[{"sharp": 40.0}, {"sharp": 45.0}]], strictness="strict")
    pid = semina.ids[0][0]
    r = client.put(
        "/api/decisions",
        json={"session_id": sid, "decisions": [{"photo_id": pid, "choice": "keep"}]},
    )
    assert r.status_code == 200, r.text
    assert _tenute(client, sid) == [pid]


# ---------- 4. pricing.toml ----------


@pytest.fixture(autouse=True)
def cache_prezzi_pulita():
    pricingmod._cache.clear()
    yield
    pricingmod._cache.clear()


def test_prezzi_inclusi_con_la_data():
    p = pricingmod.load_pricing()
    assert p.prices_as_of == "2026-11-13" and p.warnings == []
    assert pricingmod.model_prices("anthropic", "claude-haiku-5-5") == (0.10, 0.50)
    assert pricingmod.model_prices("gemini", "gemini-2.5-flash-lite") == (0.10, 0.40)
    assert pricingmod.model_prices("ollama", "llava") == (0.0, 0.0)
    assert pricingmod.model_prices("anthropic", "claude-sconosciuto") is None
    # tutti i modelli del catalogo hanno un prezzo
    for prov in catalog_payload()["providers"]:
        assert all(m["input_price"] is not None for m in prov["models"])


def test_pricing_dell_utente_sostituisce_e_aggiunge():
    (cfgmod.data_dir() / "pricing.toml").write_text(
        'prices_as_of = "2026-12-01"\n'
        '[[models]]\nprovider = "anthropic"\nid = "claude-haiku-5-5"\ninput = 1.0\noutput = 2.0\n'
        '[[models]]\nprovider = "openai"\nid = "gpt-nuovo"\ninput = 0.3\noutput = 0.6\n'
        "[calibration.anthropic]\ntokens_per_photo = 800\n",
        encoding="utf-8",
    )
    p = pricingmod.load_pricing()
    assert p.prices_as_of == "2026-12-01" and p.warnings == []
    assert pricingmod.model_prices("anthropic", "claude-haiku-5-5") == (1.0, 2.0)
    assert pricingmod.model_prices("openai", "gpt-nuovo") == (0.3, 0.6)
    assert pricingmod.model_prices("anthropic", "claude-sonnet-5-5") == (2.0, 10.0)  # incluso
    cal = p.calibration_for("anthropic", "claude-haiku-5-5")
    assert cal["tokens_per_photo"] == 800 and cal["output_tokens_per_photo"] == 110
    assert ev.cost_of("anthropic", "claude-haiku-5-5", 1_000_000, 1_000_000) == 3.0


def test_pricing_aggiornato_senza_riavvio(app_client):
    _, client = app_client
    prima = client.get("/api/providers").json()
    haiku = prima["providers"][2]["models"][0]
    assert haiku["input_price"] == 0.10 and prima["prices_as_of"] == "2026-11-13"
    path = cfgmod.data_dir() / "pricing.toml"
    path.write_text(
        '[[models]]\nprovider = "anthropic"\nid = "claude-haiku-5-5"\ninput = 0.2\noutput = 0.9\n',
        encoding="utf-8",
    )
    dopo = client.get("/api/providers").json()
    assert dopo["providers"][2]["models"][0]["input_price"] == 0.2


@pytest.mark.parametrize(
    "testo",
    [
        "prices_as_of = [",  # TOML rotto
        '[[models]]\nprovider = "anthropic"\nid = "claude-haiku-5-5"\ninput = -1\noutput = 1\n',
        '[[models]]\nprovider = "anthropic"\nid = "claude-haiku-5-5"\ninput = 1\n',
        '[[models]]\nprovider = "anthropic"\nid = "claude-haiku-5-5"\ninput = "1"\noutput = 1\n',
        '[[models]]\nprovider = "anthropic"\nid = "claude-haiku-5-5"\ninput = nan\noutput = 1\n',
        '[[models]]\nprovider = "anthropic"\nid = "claude-haiku-5-5"\ninput = inf\noutput = 1\n',
        '[[models]]\nprovider = "anthropic"\nid = "claude-haiku-5-5"\ninput = true\noutput = 1\n',
        '[[models]]\nprovider = "evil"\nid = "x"\ninput = 1\noutput = 1\n',
        '[[models]]\nprovider = "anthropic"\nid = "../x"\ninput = 1\noutput = 1\n',
        "[calibration.anthropic]\ntokens_per_photo = -5\n",
        "[calibration.anthropic]\ntokens_per_photo = 0\n",
        "[calibration.anthropic]\nsconosciuta = 5\n",
        'prices_as_of = "ieri"\n',
        'prices_as_of = "2027-13-45"\n',  # forma giusta, data impossibile (C3, S4)
        "altro = 1\n",
    ],
)
def test_pricing_corrotto_o_non_valido_usa_i_prezzi_inclusi(app_client, testo, caplog):
    _, client = app_client
    caplog.set_level(logging.WARNING)
    (cfgmod.data_dir() / "pricing.toml").write_text(testo, encoding="utf-8")
    p = pricingmod.load_pricing()
    assert p.warnings == ["user_invalid"]
    assert pricingmod.model_prices("anthropic", "claude-haiku-5-5") == (0.10, 0.50)
    assert p.prices_as_of == "2026-11-13"
    r = client.get("/api/providers")
    assert r.status_code == 200 and r.json()["pricing_warning"] is True
    assert "not valid" in caplog.text


def test_pricing_binario_o_collegamento_simbolico(tmp_path):
    path = cfgmod.data_dir() / "pricing.toml"
    path.write_bytes(b"\xff\xfe\x00\x01")
    assert pricingmod.load_pricing().warnings == ["user_invalid"]
    path.unlink()
    fuori = tmp_path / "fuori.toml"
    fuori.write_text('[[models]]\nprovider = "anthropic"\nid = "x"\ninput = 1\noutput = 1\n')
    os.symlink(fuori, path)
    p = pricingmod.load_pricing()
    assert p.warnings == ["user_invalid"] and p.price("anthropic", "x") is None


def test_pricing_incluso_rotto_prezzi_sconosciuti_mai_500(app_client, tmp_path, monkeypatch):
    app, client = app_client
    rotto = tmp_path / "pricing.toml"
    rotto.write_text("[[[", encoding="utf-8")
    monkeypatch.setattr(pricingmod, "BUILTIN_PATH", rotto)
    pricingmod._cache.clear()
    assert pricingmod.load_pricing().warnings == ["builtin_invalid"]
    r = client.get("/api/providers")
    assert r.status_code == 200
    assert r.json()["providers"][0]["models"][0]["input_price"] is None
    sid = semina([[{}, {}]])
    stima = client.post(f"/api/sessions/{sid}/evaluate/estimate")
    assert stima.status_code == 200 and stima.json()["cost"] is None


def test_modello_sconosciuto_prezzo_ignoto():
    sid = semina([[{}]])
    conn = db.connect()
    try:
        plan = ev.plan_evaluation(conn, sid, Config(), "anthropic", "claude-futuro")
    finally:
        conn.close()
    e = ev.estimate(plan, Config(), "anthropic", "claude-futuro")
    assert e["cost"] is None and e["tokens_in"] > 0


def test_contatore_dei_costi_reali_usa_pricing_toml():
    (cfgmod.data_dir() / "pricing.toml").write_text(
        '[[models]]\nprovider = "anthropic"\nid = "claude-haiku-5-5"\ninput = 1.0\noutput = 4.0\n',
        encoding="utf-8",
    )
    sid = semina([[{}, {}]])
    p = FintoProvider(tokens=(1000, 50))
    esegui(sid, p)
    conn = db.connect()
    try:
        prog = ev.progress_payload(conn, sid, 0)
    finally:
        conn.close()
    attesa = (p.dichiarati[0] * 1.0 + p.dichiarati[1] * 4.0) / 1e6
    assert prog["cost"] == pytest.approx(attesa, abs=1e-6)


# ---------- 5. stima vicina al consumo reale ----------


def _token_immagine(img: bytes) -> int:
    """Formula pubblicata da Anthropic: larghezza × altezza / 750, sull'anteprima ridotta a
    1024 px di lato lungo (le anteprime dei test sono piccole: si scala come le vere)."""
    with Image.open(io.BytesIO(img)) as im:
        w, h = im.size
    k = 1024 / max(w, h)
    return math.ceil(round(w * k) * round(h * k) / 750)


def token_realistici(images: list[bytes], prompt: str, risposta: str) -> tuple[int, int]:
    """Token come li dichiarerebbe il provider: testo del prompt (circa 4 caratteri per
    token), immagini, involucro del messaggio; in uscita il JSON (circa 3 caratteri per token,
    la punteggiatura del JSON costa di più)."""
    tin = math.ceil(len(prompt) / 4) + sum(_token_immagine(i) for i in images) + 12
    tout = math.ceil(len(risposta) / 3)
    return tin, tout


def risposta_lunga(images, prompt) -> str:
    """Risposta come quelle vere: motivazioni vicine al limite di 25 parole chiesto dal
    prompt (nella C4 della Fase 7 l'uscita reale era circa 120 token per foto), JSON
    indentato."""
    dati = risposta_buona(images, prompt)
    for f in dati["photos"]:
        f["reason"] = (
            "The subject is sharp and well exposed, the timing is good and the framing "
            "leaves enough space around the main subject, with only a slightly busy background."
        )
        f["defects"] = ["slight noise"] if f["id"] % 3 == 0 else []
    return json.dumps(dati, indent=2)


class ProviderRealistico(VisionProvider):
    name = "anthropic"

    def __init__(self, model="claude-haiku-5-5"):
        super().__init__(model, transport=object())
        self.dichiarati = [0, 0]

    def test_connection(self):
        return {}

    def evaluate(self, images, prompt):
        testo = risposta_lunga(images, prompt)
        tin, tout = token_realistici(images, prompt, testo)
        self.dichiarati[0] += tin
        self.dichiarati[1] += tout
        return Evaluation(testo, parse_json_text(testo), tin, tout)


def _jpeg_32(seme: int) -> bytes:
    """Anteprima 3:2 come quelle di una reflex (1024×683 dopo la riduzione)."""
    rng = np.random.default_rng(seme)
    arr = rng.integers(0, 255, size=(64, 96, 3), dtype=np.uint8)
    out = io.BytesIO()
    Image.fromarray(arr).save(out, "JPEG", quality=80)
    return out.getvalue()


def _usa_anteprime_32(sid: int) -> None:
    for i, (rel,) in enumerate(righe("SELECT preview_path FROM photos WHERE session_id = ?", sid)):
        (cfgmod.data_dir() / rel).write_bytes(_jpeg_32(1000 * sid + i))


@pytest.mark.parametrize(
    "profilo,rigore,scene,lotto",
    [
        ("", "standard", [[{}] * 6, [{}] * 4, [{}] * 6], 10),  # come la C4 della Fase 7
        ("aviation", "strict", [[{}] * 5] * 6, 8),
        ("portrait", "lenient", [[{}] * 3] * 12, 15),
        ("nature", "standard", [[{}] * 40], 10),
    ],
)
def test_stima_entro_il_20_per_cento_del_consumo_dichiarato(profilo, rigore, scene, lotto):
    sid = semina(scene, strictness=rigore)
    imposta_profilo(sid, profilo)
    _usa_anteprime_32(sid)
    cfg = Config()
    cfg.analysis.batch_size = lotto
    conn = db.connect()
    try:
        plan = ev.plan_evaluation(conn, sid, cfg, "anthropic", "claude-haiku-5-5")
    finally:
        conn.close()
    stima = ev.estimate(plan, cfg, "anthropic", "claude-haiku-5-5")
    p = ProviderRealistico()
    orologio = Orologio()
    run = ev.EvaluationRun(sid, p, cfg, clock=orologio, sleep=orologio.sleep)
    assert run.run() == "done"
    reale_in, reale_out = p.dichiarati
    assert stima["requests"] == len(
        richieste := righe("SELECT * FROM ai_requests WHERE session_id = ?", sid)
    )
    assert sum(r["tokens_in"] for r in richieste) == reale_in
    totale_stimato = stima["tokens_in"] + stima["tokens_out"]
    totale_reale = reale_in + reale_out
    assert abs(totale_stimato - totale_reale) / totale_reale < 0.20
    assert abs(stima["tokens_in"] - reale_in) / reale_in < 0.20
    costo_reale = sum(r["cost"] for r in richieste)
    assert abs(stima["cost"] - costo_reale) / costo_reale < 0.20


def test_stima_ricalibrata_sui_numeri_della_c4_della_fase_7():
    """C4 della Fase 7: 16 foto in 2 richieste (10 + 6), 17.916 token reali; la stima di
    allora era 26.800 (+50%). Con la taratura di pricing.toml lo scarto scende sotto il 10%."""
    lotti = [
        [ev.Candidate(i, 1 + i // 4, "", "") for i in range(10)],
        [ev.Candidate(i, 10 + i // 3, "", "") for i in range(6)],
    ]
    tin, tout = ev.calibrated_tokens(
        lotti, "anthropic", "claude-haiku-5-5", profmod.GENERIC, "standard"
    )
    reale = 17_916
    vecchia = 2 * 600 + 16 * 1500 + 16 * 100
    assert vecchia == 26_800 and (vecchia - reale) / reale > 0.49
    assert abs(tin + tout - reale) / reale < 0.10


@pytest.mark.parametrize(
    "profilo,reale_in,reale_out,scarto_massimo",
    [
        ("aviation", 21_693, 3_200, 0.05),
        # L'uscita di Urban è molto più corta (80 token per foto contro 133): con una sola
        # taratura che copre Aviation lo scarto minimo possibile è circa +21%.
        ("urban", 21_540, 1_910, 0.24),
    ],
)
@pytest.mark.parametrize("rigore", ["lenient", "standard", "strict"])
@pytest.mark.parametrize("dimensioni", [(8, 8, 8), (10, 10, 4)])
def test_stima_openai_sui_numeri_della_c4_della_fase_9(
    profilo, reale_in, reale_out, scarto_massimo, rigore, dimensioni
):
    """C4 della Fase 9: GPT-6 Luna, 24 foto candidate in 3 richieste. La stima non scende mai
    sotto il consumo reale (ingresso, uscita e costo); l'ingresso resta entro il 5%."""
    lotti = [[ev.Candidate(i, i // 3, "", "") for i in range(n)] for n in dimensioni]
    prof = profmod.load_profiles()[profilo]
    tin, tout = ev.calibrated_tokens(lotti, "openai", "gpt-6-luna", prof, rigore)
    assert reale_in <= tin <= reale_in * 1.05
    assert 3_200 <= tout <= 3_200 * 1.05  # prudente: copre la sessione con l'uscita più lunga
    reale = ev.cost_of("openai", "gpt-6-luna", reale_in, reale_out)
    stima = ev.cost_of("openai", "gpt-6-luna", tin, tout)
    assert reale <= stima <= reale * (1 + scarto_massimo)


# ---------- 6. sessioni vecchie, statistiche ----------


def test_sessione_vecchia_senza_profilo_ne_rigore(app_client):
    _, client = app_client
    conn = db.connect()
    try:  # come le sessioni create prima della Fase 9: genere vuoto, rigore 'normal'
        sid = conn.execute(
            "INSERT INTO sessions (name, folder, status, analysis_status) "
            "VALUES ('v', '/x', 'done', 'done')"
        ).lastrowid
        conn.commit()
    finally:
        conn.close()
    r = client.get(f"/api/sessions/{sid}")
    assert r.status_code == 200
    s = r.json()
    assert s["genre"] == "" and s["strictness"] == "normal"
    assert s["profile"] == {"id": "generic", "name": "Generic"} and s["rigor"] == "standard"
    elenco = client.get("/api/sessions").json()
    assert elenco[0]["profile"]["id"] == "generic"
    st = client.get(f"/api/sessions/{sid}/stats").json()
    assert st["profile"] == "generic" and st["rigor"] == "standard"


def test_sessione_vecchia_valutata_con_il_prompt_generico():
    sid = semina([[{}, {}]], strictness="normal")
    imposta_profilo(sid, "")
    p = FintoProvider()
    esegui(sid, p)
    prompt = p.chiamate[0][1]
    assert "Genre:" not in prompt and "Sharpness on the subject (weight 1)" in prompt
    chiave = righe("SELECT DISTINCT prompt_version FROM ai_results")[0][0]
    assert chiave == ev.prompt_key(profmod.GENERIC, "standard")


def test_profilo_rimosso_dopo_la_creazione_vale_il_generico():
    scrivi_profilo("drone.toml", PROFILO_DRONE)
    sid = semina([[{}]])
    imposta_profilo(sid, "drone")
    (cfgmod.data_dir() / "profiles" / "drone.toml").unlink()
    conn = db.connect()
    try:
        profilo, rigore = ev.session_profile_and_rigor(conn, sid)
    finally:
        conn.close()
    assert profilo is profmod.GENERIC and rigore == "standard"


def test_statistiche_e_stima_mostrano_profilo_e_rigore(app_client):
    _, client = app_client
    sid = semina([[{}, {}]], strictness="strict")
    imposta_profilo(sid, "urban")
    st = client.get(f"/api/sessions/{sid}/stats").json()
    assert st["profile"] == "urban" and st["rigor"] == "strict"
    e = client.post(f"/api/sessions/{sid}/evaluate/estimate").json()
    assert e["profile"] == {"id": "urban", "name": "Urban / Street"} and e["rigor"] == "strict"
    assert e["prices_as_of"] == "2026-11-13" and e["pricing_warning"] is False


# ---------- 7. stima in New Session ----------


def _jpeg_vero(path: Path) -> None:
    Image.new("RGB", (30, 20), (100, 120, 140)).save(path, "JPEG")


def test_stima_dalla_cartella_conta_i_jpeg(app_client):
    _, client = app_client
    cartella = cfgmod.data_dir() / "uscita"
    (cartella / "sotto").mkdir(parents=True)
    (cartella / "Selecta_selection").mkdir()
    for i in range(7):
        _jpeg_vero(cartella / f"a{i}.jpg")
    for i in range(5):
        _jpeg_vero(cartella / "sotto" / f"b{i}.JPEG")
    _jpeg_vero(cartella / "Selecta_selection" / "c.jpg")  # ignorata sempre
    (cartella / "note.txt").write_text("x")
    r = client.get(
        "/api/estimate/folder",
        params={"path": str(cartella), "profile": "aviation", "rigor": "strict"},
    )
    assert r.status_code == 200, r.text
    e = r.json()
    assert e["photos"] == 12 and e["capped"] is False
    assert e["provider"] == "anthropic" and e["model"] == "claude-haiku-5-5"
    assert e["requests"] == 2 and e["cost"] > 0
    assert e["profile"]["id"] == "aviation" and e["rigor"] == "strict"
    assert e["prices_as_of"] == "2026-11-13"
    solo = client.get("/api/estimate/folder", params={"path": str(cartella), "recursive": False})
    assert solo.json()["photos"] == 7


@pytest.mark.parametrize("path", ["relativa", "/non/esiste/davvero", "a\x00b", ""])
def test_stima_dalla_cartella_non_valida(app_client, path):
    _, client = app_client
    r = client.get("/api/estimate/folder", params={"path": path})
    assert r.status_code in (400, 422)
    if r.status_code == 400:
        assert r.json() == {"detail": {"error": "invalid_folder"}}
    assert "esiste" not in r.text


def test_stima_dalla_cartella_senza_provider(tmp_path):
    configura(key="")
    cartella = cfgmod.data_dir() / "f"
    cartella.mkdir()
    _jpeg_vero(cartella / "a.jpg")
    app = create_app(frontend_dist=tmp_path / "x")
    with TestClient(app, headers=STESSA_ORIGINE) as client:
        e = client.get("/api/estimate/folder", params={"path": str(cartella)}).json()
    assert e["photos"] == 1 and e["provider"] is None and e["cost"] is None


def test_stima_dalla_cartella_con_ollama(tmp_path):
    configura(provider="ollama", key="", ollama={"model": "llava"})
    cartella = cfgmod.data_dir() / "f"
    cartella.mkdir()
    _jpeg_vero(cartella / "a.jpg")
    app = create_app(frontend_dist=tmp_path / "x")
    with TestClient(app, headers=STESSA_ORIGINE) as client:
        e = client.get("/api/estimate/folder", params={"path": str(cartella)}).json()
    assert e["local"] is True and e["cost"] == 0.0


# ---------- 8. modello predefinito per provider ----------


def test_modello_predefinito_dal_file_delle_impostazioni(tmp_path):
    configura(models={"anthropic": "claude-sonnet-5-5"})
    cfg = cfgmod.load_config()
    assert cfg.models.anthropic == "claude-sonnet-5-5"
    assert effective_model("anthropic", "", cfg.models.as_dict()) == "claude-sonnet-5-5"
    assert effective_model("anthropic", "claude-opus-5-5", cfg.models.as_dict()) == (
        "claude-opus-5-5"
    )
    # valore non nel catalogo: il primo del catalogo
    assert default_model("anthropic", {"anthropic": "inventato"}) == "claude-haiku-5-5"
    app = create_app(frontend_dist=tmp_path / "x")
    with TestClient(app, headers=STESSA_ORIGINE) as client:
        st = client.get("/api/config/status").json()
        cat = client.get("/api/providers").json()
    assert st["model"] == "claude-sonnet-5-5"
    assert cat["providers"][2]["default_model"] == "claude-sonnet-5-5"


def test_modelli_predefiniti_invariati():
    m = Config().models
    assert m.as_dict() == {
        "gemini": "gemini-2.5-flash-lite",
        "openai": "gpt-6-luna",
        "anthropic": "claude-haiku-5-5",
    }


# ---------- 9. raggruppamento: minimo 1 s ----------


def test_time_gap_minimo_un_secondo():
    with pytest.raises(ConfigError):
        GroupingConfig(time_gap_seconds=0.5).validate()
    GroupingConfig(time_gap_seconds=1).validate()


# ---------- 10. sicurezza degli endpoint nuovi ----------

NUOVI = [
    ("get", "/api/profiles", None),
    ("get", "/api/rigor", None),
    ("get", "/api/estimate/folder?path=/tmp", None),
    ("post", "/api/sessions", {"folder": "/tmp", "genre": "aviation"}),
]


@pytest.mark.parametrize("metodo,url,corpo", NUOVI)
def test_origine_esterna_rifiutata_sugli_endpoint_nuovi(app_client, metodo, url, corpo):
    _, client = app_client
    kw = {"json": corpo} if corpo is not None else {}
    r = getattr(client, metodo)(url, headers=CROSS, **kw)
    assert r.status_code == 403


@pytest.mark.parametrize(
    "url",
    [
        f"/api/sessions/{ENORME}",
        f"/api/sessions/{ENORME}/stats",
        f"/api/sessions/{ENORME}/decisions",
        "/api/sessions/0",
        "/api/sessions/-1",
    ],
)
def test_id_enormi_422(app_client, url):
    _, client = app_client
    assert client.get(url).status_code == 422
    assert client.post(f"/api/sessions/{ENORME}/evaluate/estimate").status_code == 422


def test_nessuna_chiave_in_log_e_risposte(app_client, caplog):
    app, client = app_client
    caplog.set_level(logging.DEBUG)
    scrivi_profilo("rotto.toml", "name = [")
    (cfgmod.data_dir() / "pricing.toml").write_text("[[[", encoding="utf-8")
    cartella = cfgmod.data_dir() / "f"
    cartella.mkdir()
    _jpeg_vero(cartella / "a.jpg")
    sid = semina([[{}, {}]])
    imposta_profilo(sid, "aviation")
    testi = [
        client.get("/api/profiles").text,
        client.get("/api/rigor").text,
        client.get("/api/providers").text,
        client.get("/api/estimate/folder", params={"path": str(cartella)}).text,
        client.post(f"/api/sessions/{sid}/evaluate/estimate").text,
        client.post("/api/sessions", json={"folder": str(cartella), "genre": "../x"}).text,
    ]
    assert client.post(f"/api/sessions/{sid}/evaluate").status_code == 202
    attendi(app)
    testi.append(client.get(f"/api/sessions/{sid}/evaluate/progress").text)
    testi.append(client.get(f"/api/sessions/{sid}/stats").text)
    for t in testi:
        assert K_ANT not in t
    assert K_ANT not in caplog.text
    # il prompt inviato contiene il profilo ma mai la chiave
    corpo = json.dumps(app.state.provider_transport.chiamate[0]["body"])
    assert "Aviation / Spotting" in corpo and K_ANT not in corpo


# ---------- 11. script del confronto tra modelli (C4) ----------


def _carica_script():
    spec = importlib.util.spec_from_file_location(
        "confronto_modelli", ROOT / "scripts" / "confronto_modelli.py"
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # serve alle dataclass dello script
    spec.loader.exec_module(mod)
    return mod


def test_ai_results_conserva_i_risultati_di_piu_modelli_sulla_stessa_foto():
    sid = semina([[{}, {}]])
    esegui(sid, FintoProvider(model="claude-haiku-5-5"))
    esegui(sid, FintoProvider(model="claude-sonnet-5-5"))
    modelli = {
        r[0]
        for r in righe(
            "SELECT model FROM ai_results WHERE photo_id = ? AND status = 'ok'", semina.ids[0][0]
        )
    }
    assert modelli == {"claude-haiku-5-5", "claude-sonnet-5-5"}


def test_script_confronto_modelli(tmp_path, capsys):
    sid = semina([[{}, {}, {}], [{}, {}]])
    esegui(sid, FintoProvider(model="claude-haiku-5-5"))
    esegui(sid, FintoProvider(model="claude-sonnet-5-5"))
    ids = semina.ids
    nomi = {
        r["id"]: Path(r["path"]).name
        for r in righe("SELECT id, path FROM photos WHERE session_id = ?", sid)
    }
    # l'utente tiene la scelta dell'AI (Haiku) nella prima scena, un'altra nella seconda
    haiku = {
        r["photo_id"]: r["score"]
        for r in righe("SELECT photo_id, score FROM ai_results WHERE model = 'claude-haiku-5-5'")
    }
    scelta1 = max(ids[0], key=lambda p: (haiku[p], -ids[0].index(p)))
    righe_csv = ["file,scene,decision"]
    for k, scena in enumerate(ids, start=1):
        for pid in scena:
            tiene = pid == scelta1 if k == 1 else pid == scena[0]
            righe_csv.append(f"{nomi[pid]},{k},{'keep' if tiene else 'reject'}")
    csv_path = tmp_path / "scelte.csv"
    csv_path.write_text("\n".join(righe_csv) + "\n", encoding="utf-8")
    dbfile = cfgmod.db_path()
    prima = dbfile.read_bytes()
    mod = _carica_script()
    assert mod.main(["--db", str(dbfile), "--choices", str(csv_path), "--session", str(sid)]) == 0
    out = capsys.readouterr().out
    assert "anthropic/claude-haiku-5-5" in out and "anthropic/claude-sonnet-5-5" in out
    assert "Photos in the CSV found in the session: 5 of 5" in out
    conn = mod.open_readonly(dbfile)
    try:
        reports = {r.model: r for r in mod.compare(conn, sid, mod.read_choices(csv_path))}
        with pytest.raises(sqlite3.OperationalError):  # sola lettura
            conn.execute("DELETE FROM ai_results")
    finally:
        conn.close()
    h = reports["claude-haiku-5-5"]
    assert h.scenes_total == 2 and h.photos_total == 5 and h.requests == 1
    assert h.scenes_agree >= 1 and h.tokens_in > 0 and h.photo_errors == 0
    assert dbfile.read_bytes() == prima  # il database non cambia


def test_script_confronto_csv_non_valido(tmp_path, capsys):
    db.init_db()
    csv_path = tmp_path / "scelte.csv"
    csv_path.write_text("nome,voto\nx,1\n", encoding="utf-8")
    mod = _carica_script()
    assert mod.main(["--db", str(cfgmod.db_path()), "--choices", str(csv_path)]) == 2
    assert "Error" in capsys.readouterr().err
