"""Test della Fase 8: decisioni, esportazione, statistiche, eliminazione della sessione.

Nessuna richiesta di rete: la valutazione AI usa il trasporto simulato della Fase 7. Le cartelle
di prova sono vere (in `tmp_path`): si importano con l'API, così il flusso è quello reale.
"""

from __future__ import annotations

import csv
import errno
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageFilter

sys.path.insert(0, str(Path(__file__).parent))  # test_fase7 sta accanto a questo file
from test_fase7 import (  # noqa: E402, F401
    K_ANT,
    Orologio,
    TrasportoAnthropic,
    configura,
    niente_rete,  # fixture automatica: i test non aprono connessioni verso l'esterno
)

from selecta import config as cfgmod  # noqa: E402
from selecta import db, export  # noqa: E402
from selecta.app import create_app  # noqa: E402

SAME = {"Sec-Fetch-Site": "same-origin"}
CROSS = {"Sec-Fetch-Site": "cross-site", "Origin": "http://evil.example"}
SEL = "Selecta_selection"
HUGE = 2**63
PUT_OK = {"session_id": 1, "decisions": [{"photo_id": 1, "choice": "keep"}]}


# ---------- dati di prova ----------


def _noise(seed: int, side: int = 160) -> Image.Image:
    rng = np.random.default_rng(seed)
    return Image.fromarray(rng.integers(0, 255, size=(side * 3 // 4, side, 3), dtype=np.uint8))


def _save(img: Image.Image, path: Path, quality=85) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "JPEG", quality=quality)


def crea_cartella(base: Path, nome="uscita") -> Path:
    """Sei JPEG: due coppie di scatti quasi uguali (stessa scena) e due foto sole, una sfocata."""
    d = base / nome
    _save(_noise(1), d / "DSC_0001.JPG", 90)
    _save(_noise(1), d / "DSC_0002.JPG", 60)  # stessa scena della 1
    _save(_noise(2), d / "DSC_0003.JPG", 90)
    _save(_noise(2), d / "DSC_0004.JPG", 60)  # stessa scena della 3
    _save(_noise(3), d / "sotto" / "DSC_0005.JPG", 90)
    _save(_noise(4).filter(ImageFilter.GaussianBlur(6)), d / "DSC_0006.JPG", 90)
    return d


def snapshot(cartella: Path, escludi=SEL) -> dict[str, tuple]:
    """Hash, mtime e dimensione di ogni file (escluso `escludi`): per provare che non cambiano."""
    out = {}
    for p in sorted(cartella.rglob("*")):
        rel = p.relative_to(cartella)
        if escludi and escludi in rel.parts:
            continue
        if p.is_file() and not p.is_symlink():
            st = p.stat()
            out[str(rel)] = (hashlib.sha256(p.read_bytes()).hexdigest(), st.st_mtime_ns, st.st_size)
        else:
            out[str(rel)] = ("dir",)
    return out


def originale(cartella: Path, nome: str) -> Path:
    """L'originale con quel nome (fuori da Selecta_selection)."""
    (p,) = [x for x in cartella.rglob(nome) if SEL not in x.relative_to(cartella).parts]
    return p


def elenco(cartella: Path) -> list[str]:
    return sorted(str(p.relative_to(cartella)) for p in cartella.rglob("*"))


@pytest.fixture
def app_client(tmp_path):
    configura()
    app = create_app(frontend_dist=tmp_path / "dist-assente")
    with TestClient(app, headers=SAME) as client:
        app.state.provider_transport = TrasportoAnthropic()
        orologio = Orologio()
        app.state.eval_jobs.clock = orologio
        app.state.eval_jobs.sleep = orologio.sleep
        yield app, client


def importa(client, cartella: Path, **extra) -> int:
    r = client.post("/api/sessions", json={"folder": str(cartella), **extra})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    for _ in range(300):
        p = client.get(f"/api/sessions/{sid}/progress").json()
        if p["status"] == "done" and p["analysis"]["status"] == "done":
            return sid
        assert p["status"] not in ("failed", "interrupted") and p["analysis"]["status"] not in (
            "failed",
            "interrupted",
        ), p
        time.sleep(0.1)
    raise AssertionError("importazione troppo lenta")


@pytest.fixture
def sessione(app_client, tmp_path):
    app, client = app_client
    cartella = crea_cartella(tmp_path / "foto")
    return app, client, importa(client, cartella), cartella


def gruppi(client, sid):
    return client.get(f"/api/sessions/{sid}/groups").json()


def foto(client, sid):
    return {f["id"]: f for f in client.get(f"/api/sessions/{sid}/photos").json()}


def tenute(client, sid) -> set[int]:
    return set(client.get(f"/api/sessions/{sid}/decisions").json()["kept"])


def nomi(client, sid, ids) -> list[str]:
    f = foto(client, sid)
    return sorted(f[i]["name"] for i in ids)


def esporta(client, sid, **body):
    return client.post(f"/api/sessions/{sid}/export", json=body)


def righe(sql, *args):
    conn = db.connect()
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


# ---------- flusso completo ----------


def test_flusso_completo_dalla_cartella_ai_preferiti(sessione, caplog):
    app, client, sid, cartella = sessione
    # valutazione AI con provider simulato
    assert client.post(f"/api/sessions/{sid}/evaluate").status_code == 202
    app.state.eval_jobs.wait(30)
    gs = gruppi(client, sid)
    assert len(gs) >= 3 and all(g["ai_pick"] or g["recommended_photo"] for g in gs)
    scelte_ai = {g["ai_pick"] or g["recommended_photo"] for g in gs}
    assert tenute(client, sid) == scelte_ai  # senza correzioni valgono le scelte dell'AI

    # l'utente scarta la scelta dell'AI del primo gruppo e ne tiene un'altra
    g = next(g for g in gs if len(g["photo_ids"]) > 1)
    ai = g["ai_pick"] or g["recommended_photo"]
    altra = next(p for p in g["photo_ids"] if p != ai)
    r = client.put(
        "/api/decisions",
        json={
            "session_id": sid,
            "decisions": [
                {"photo_id": ai, "group_id": g["id"], "choice": "reject"},
                {"photo_id": altra, "group_id": g["id"], "choice": "keep"},
            ],
        },
    )
    assert r.status_code == 200 and r.json() == {"saved": 2}
    attese = (scelte_ai - {ai}) | {altra}
    assert tenute(client, sid) == attese

    # esportazione (con lista e CSV) e contenuto esatto
    originali = snapshot(cartella)
    r = esporta(client, sid, mode="copy", text_list=True, csv=True)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["ok"] and out["written"] == len(attese) and out["failed"] == []
    assert "destination" not in out  # niente percorsi assoluti nella risposta
    dest = cartella / SEL
    jpeg = sorted(p.name for p in dest.iterdir() if p.suffix == ".JPG")
    assert jpeg == nomi(client, sid, attese)
    assert sorted((dest / "Selecta_favorites.txt").read_text().split()) == jpeg
    assert snapshot(cartella) == originali

    # riepilogo e statistiche coerenti
    st = client.get(f"/api/sessions/{sid}/stats").json()
    assert st["total"] == 6 and st["selected"] == len(attese)
    assert st["discarded"] == 6 - len(attese) == sum(st["discard_reasons"].values())
    assert st["ai"]["requests"] >= 1 and st["ai"]["tokens_in"] > 0 and st["ai"]["cost"] > 0

    # la chiave non compare né nelle risposte né nei log
    for testo in (json.dumps(out), json.dumps(st), caplog.text):
        assert K_ANT not in testo

    # eliminazione: i file dell'utente restano identici (compresa Selecta_selection)
    tutto = snapshot(cartella, escludi=None)
    d = client.delete(f"/api/sessions/{sid}")
    assert d.status_code == 200
    assert snapshot(cartella, escludi=None) == tutto
    assert client.get(f"/api/sessions/{sid}").status_code == 404


# ---------- decisioni ----------


def test_decisioni_persistono_dopo_il_riavvio(app_client, tmp_path):
    app, client = app_client
    sid = importa(client, crea_cartella(tmp_path / "foto"))
    g = next(g for g in gruppi(client, sid) if len(g["photo_ids"]) > 1)
    scartata = g["recommended_photo"]
    altra = next(p for p in g["photo_ids"] if p != scartata)
    client.put(
        "/api/decisions",
        json={
            "session_id": sid,
            "decisions": [
                {"photo_id": scartata, "group_id": g["id"], "choice": "reject"},
                {"photo_id": altra, "choice": "keep"},
            ],
        },
    )
    prima = client.get(f"/api/sessions/{sid}/decisions").json()
    # scelta dell'AI e correzione dell'utente sono righe distinte della tabella
    fonti = {(r["photo_id"], r["source"], r["choice"]) for r in righe("SELECT * FROM decisions")}
    assert (scartata, "user", "reject") in fonti and (altra, "user", "keep") in fonti
    assert (scartata, "ai", "keep") in fonti  # istantanea di ciò che l'AI aveva scelto

    # nuovo avvio dell'app sulla stessa cartella dati
    app2 = create_app(frontend_dist=tmp_path / "assente")
    with TestClient(app2, headers=SAME) as c2:
        dopo = c2.get(f"/api/sessions/{sid}/decisions").json()
    assert dopo == prima
    assert altra in dopo["kept"] and scartata not in dopo["kept"]


def test_decisioni_clear_riporta_alla_scelta_dell_ai(sessione):
    _, client, sid, _ = sessione
    g = gruppi(client, sid)[0]
    base = tenute(client, sid)
    pid = g["photo_ids"][0]
    for choice in ("reject", "keep", "clear"):
        client.put("/api/decisions", json={"session_id": sid, "decisions": [
            {"photo_id": pid, "group_id": g["id"], "choice": choice}]})  # fmt: skip
    assert tenute(client, sid) == base
    assert righe("SELECT * FROM decisions WHERE source = 'user'") == []


def test_decisioni_validazione(app_client, tmp_path):
    app, client = app_client
    sid = importa(client, crea_cartella(tmp_path / "a"))
    altra = importa(client, crea_cartella(tmp_path / "b"))
    g = gruppi(client, sid)[0]
    pid = g["photo_ids"][0]
    estranea = gruppi(client, altra)[0]
    ok = {"photo_id": pid, "group_id": g["id"], "choice": "keep"}

    def put(d, session=sid):
        return client.put("/api/decisions", json={"session_id": session, "decisions": d})

    assert put([{**ok, "choice": "maybe"}]).status_code == 422  # valore non ammesso
    assert put([{**ok, "photo_id": estranea["photo_ids"][0]}]).status_code == 422  # foto altrui
    assert put([{**ok, "group_id": estranea["id"]}]).status_code == 422  # gruppo altrui
    assert put([{**ok, "photo_id": 999999}]).status_code == 422  # foto inesistente
    assert put([]).status_code == 422
    assert put([{**ok, "photo_id": HUGE}]).status_code == 422  # id enorme
    assert put([ok], session=HUGE).status_code == 422
    assert put([ok], session=999999).status_code == 404
    assert client.put("/api/decisions", json={"session_id": sid, "x": 1,
                                              "decisions": [ok]}).status_code == 422  # fmt: skip
    # una richiesta con un elemento non valido non salva nemmeno gli altri
    assert put([ok, {**ok, "photo_id": estranea["photo_ids"][0]}]).status_code == 422
    assert righe("SELECT * FROM decisions") == []
    assert put([ok]).status_code == 200


# ---------- esportazione: contenuto e sicurezza ----------


def test_esportazione_non_modifica_gli_originali_e_ha_i_nomi_originali(sessione):
    _, client, sid, cartella = sessione
    prima = snapshot(cartella)
    r = esporta(client, sid)
    assert r.status_code == 200
    kept = tenute(client, sid)
    assert snapshot(cartella) == prima  # hash, mtime e dimensioni invariati
    assert sorted(p.name for p in (cartella / SEL).iterdir()) == nomi(client, sid, kept)
    # le copie hanno lo stesso contenuto degli originali
    for p in (cartella / SEL).iterdir():
        orig = originale(cartella, p.name)
        assert p.read_bytes() == orig.read_bytes()
    # nessun file temporaneo rimasto, nessun file fuori da Selecta_selection
    assert not [p for p in (cartella / SEL).iterdir() if p.name.startswith(".selecta-tmp")]
    fuori = [p for p in cartella.rglob("*") if SEL not in p.relative_to(cartella).parts]
    assert {str(p.relative_to(cartella)) for p in fuori} == set(prima)


def test_rilancio_senza_doppioni_ne_sovrascritture(sessione):
    _, client, sid, cartella = sessione
    uno = esporta(client, sid, text_list=True, csv=True).json()
    dest = cartella / SEL
    stato = {p.name: (p.stat().st_ino, p.stat().st_mtime_ns) for p in dest.iterdir()}
    due = esporta(client, sid, text_list=True, csv=True).json()
    assert due["written"] == 0 and due["skipped_identical"] == uno["written"]
    assert due["renamed"] == 0 and due["lists"] == []  # anche lista e CSV identici: saltati
    assert {p.name: (p.stat().st_ino, p.stat().st_mtime_ns) for p in dest.iterdir()} == stato


def test_file_diverso_con_lo_stesso_nome_riceve_un_suffisso(sessione):
    _, client, sid, cartella = sessione
    kept = tenute(client, sid)
    nome = nomi(client, sid, kept)[0]
    dest = cartella / SEL
    dest.mkdir()
    (dest / nome).write_bytes(b"un file dell'utente, diverso")
    extra = dest / "mio.txt"
    extra.write_text("non toccare")
    r = esporta(client, sid).json()
    stem, ext = nome.rsplit(".", 1)
    assert (dest / nome).read_bytes() == b"un file dell'utente, diverso"  # non sovrascritto
    assert (dest / f"{stem}_1.{ext}").is_file() and r["renamed"] == 1
    assert extra.read_text() == "non toccare"  # i file presenti restano
    # rilancio: il suffisso già presente è identico, quindi nessun _2
    r2 = esporta(client, sid).json()
    assert r2["written"] == 0 and not (dest / f"{stem}_2.{ext}").exists()


def test_una_sottocartella_per_scena_con_nomi_generati(sessione):
    _, client, sid, cartella = sessione
    r = esporta(client, sid, structure="scenes").json()
    assert r["ok"]
    sotto = sorted(p.name for p in (cartella / SEL).iterdir() if p.is_dir())
    assert sotto and all(n.startswith("scene-") and n[-3:].isdigit() for n in sotto)
    g = {x["index"]: x for x in gruppi(client, sid)}
    f = foto(client, sid)
    kept = tenute(client, sid)
    for pid in kept:
        idx = next(i for i, x in g.items() if pid in x["photo_ids"])
        assert (cartella / SEL / f"scene-{idx:03d}" / f[pid]["name"]).is_file()
    assert esporta(client, sid, structure="scenes").json()["written"] == 0  # rilancio


def test_hard_link_sullo_stesso_disco_stesso_inode(sessione):
    _, client, sid, cartella = sessione
    r = esporta(client, sid, mode="hardlink").json()
    assert r["ok"] and r["linked"] == r["written"] > 0 and r["fallback_copy"] is False
    for p in (cartella / SEL).iterdir():
        orig = originale(cartella, p.name)
        assert p.stat().st_ino == orig.stat().st_ino and p.stat().st_nlink == 2
    # rilancio: nessun doppione
    assert esporta(client, sid, mode="hardlink").json()["written"] == 0


def test_hard_link_su_altro_disco_ripiega_sulla_copia_con_avviso(sessione, monkeypatch):
    _, client, sid, cartella = sessione
    vero = os.link

    def link(src, dst, **kw):
        if str(src).startswith(str(cartella.resolve())):  # solo i collegamenti agli originali
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return vero(src, dst, **kw)

    monkeypatch.setattr(export.os, "link", link)
    prima = snapshot(cartella)
    r = esporta(client, sid, mode="hardlink").json()
    assert r["ok"] and r["fallback_copy"] is True
    assert r["fallback_copy_files"] == r["written"] == r["copied"] > 0 and r["linked"] == 0
    for p in (cartella / SEL).iterdir():
        orig = originale(cartella, p.name)
        assert p.read_bytes() == orig.read_bytes() and p.stat().st_ino != orig.stat().st_ino
    assert not [p for p in (cartella / SEL).iterdir() if p.name.startswith(".selecta-tmp")]
    assert snapshot(cartella) == prima


def test_selecta_selection_collegamento_simbolico_rifiutata(sessione, tmp_path):
    _, client, sid, cartella = sessione
    fuori = tmp_path / "altrove"
    fuori.mkdir()
    (cartella / SEL).symlink_to(fuori, target_is_directory=True)
    r = esporta(client, sid)
    assert r.status_code == 409 and r.json()["detail"] == {"error": "destination_is_symlink"}
    assert list(fuori.iterdir()) == []  # nulla scritto oltre il collegamento
    assert client.post(f"/api/sessions/{sid}/export/open").status_code == 409
    assert client.get(f"/api/sessions/{sid}/export/preview").status_code == 409


def test_sorgente_collegamento_simbolico_o_fuori_cartella_rifiutata(sessione, tmp_path):
    _, client, sid, cartella = sessione
    kept = sorted(tenute(client, sid))
    f = foto(client, sid)
    segreto = tmp_path / "segreto.jpg"
    _save(_noise(99), segreto)
    # 1) l'originale viene sostituito da un collegamento simbolico verso un file esterno
    p1 = next(cartella.rglob(f[kept[0]]["name"]))
    p1.unlink()
    p1.symlink_to(segreto)
    # 2) il percorso nel database punta fuori dalla cartella della sessione
    conn = db.connect()
    conn.execute("UPDATE photos SET path = ? WHERE id = ?", (str(segreto), kept[1]))
    conn.commit()
    conn.close()
    r = esporta(client, sid).json()
    motivi = {x["photo_id"]: x["reason"] for x in r["rejected"]}
    assert motivi[kept[0]] == "source_is_symlink" and motivi[kept[1]] == "source_outside_folder"
    esportati = {p.name for p in (cartella / SEL).iterdir()}
    assert segreto.name not in esportati and f[kept[0]]["name"] not in esportati
    assert all(not p.is_symlink() for p in (cartella / SEL).iterdir())
    assert segreto.read_bytes()  # il file esterno non è stato toccato


def test_nome_anomalo_rifiutato():
    for brutto in ("", ".", "..", "a\x00b", ".selecta-tmp-1", "x" * 300):
        assert export.safe_name("/foto/" + brutto) is None
    assert export.safe_name("/foto/sotto/IMG 1.JPG") == "IMG 1.JPG"
    assert export.safe_name("C:\\Users\\x\\DSC_1.JPG") == "DSC_1.JPG"


def test_interruzione_non_lascia_file_parziali(sessione, monkeypatch):
    _, client, sid, cartella = sessione
    prima = snapshot(cartella)
    vero = os.write
    n = {"k": 0}

    def write(fd, data):
        n["k"] += 1
        if n["k"] == 2:
            raise OSError(errno.EIO, "errore di scrittura simulato")
        return vero(fd, data)

    with monkeypatch.context() as m:  # (undo() annullerebbe anche la cartella dati dei test)
        m.setattr(export.os, "write", write)
        r = esporta(client, sid).json()
    assert r["ok"] is False and len(r["failed"]) == 1
    nomi_dest = [p.name for p in (cartella / SEL).iterdir()]
    assert not [x for x in nomi_dest if x.startswith(".selecta-tmp")]
    for p in (cartella / SEL).iterdir():  # ogni file con nome definitivo è completo
        assert p.read_bytes() == originale(cartella, p.name).read_bytes()
    assert snapshot(cartella) == prima
    # il rilancio completa il lavoro senza doppioni
    r2 = esporta(client, sid)
    assert r2.status_code == 200, r2.text
    assert r2.json()["ok"] and len(list((cartella / SEL).iterdir())) == len(tenute(client, sid))


def test_nulla_da_esportare_non_crea_la_cartella(sessione):
    _, client, sid, cartella = sessione
    g = gruppi(client, sid)
    client.put("/api/decisions", json={"session_id": sid, "decisions": [
        {"photo_id": p, "choice": "reject"} for x in g for p in x["photo_ids"]]})  # fmt: skip
    r = esporta(client, sid)
    assert r.status_code == 409 and r.json()["detail"] == {"error": "nothing_to_export"}
    assert not (cartella / SEL).exists()


def test_la_nuova_analisi_ignora_selecta_selection(app_client, tmp_path):
    app, client = app_client
    cartella = crea_cartella(tmp_path / "foto")
    sid = importa(client, cartella)
    esporta(client, sid)
    # anche in sottocartelle e con maiuscole diverse
    _save(_noise(7), cartella / "sotto" / SEL / "x.JPG")
    _save(_noise(8), cartella / "SELECTA_SELECTION" / "y.JPG")
    _save(_noise(9), cartella / "selecta_selection" / "annidata" / "z.JPG")
    nuova = importa(client, cartella)
    assert client.get(f"/api/sessions/{nuova}").json()["total"] == 6
    nomi_nuova = {f["name"] for f in foto(client, nuova).values()}
    assert not nomi_nuova & {"x.JPG", "y.JPG", "z.JPG"}
    for r in righe("SELECT path FROM photos WHERE session_id = ?", nuova):
        assert SEL.casefold() not in r["path"].casefold()


# ---------- lista testuale e CSV ----------


def test_csv_protegge_dalle_formule_e_gestisce_virgole_e_virgolette(sessione):
    app, client, sid, cartella = sessione
    kept = sorted(tenute(client, sid))
    conn = db.connect()
    for pid, nota in zip(kept, ['=HYPERLINK("http://x")', '+1,"due"', "@cmd"], strict=False):
        conn.execute(
            "INSERT INTO ai_results (photo_id, provider, model, prompt_version, score, reason, "
            "photo_hash) SELECT ?, s.eval_provider, s.eval_model, s.eval_prompt, 5, ?, 'h' "
            "FROM sessions s WHERE s.id = ?",
            (pid, nota, sid),
        )
    conn.execute(
        "UPDATE sessions SET eval_provider='anthropic', eval_model='m', eval_prompt='p' "
        "WHERE id = ?",
        (sid,),
    )
    conn.execute("UPDATE ai_results SET provider='anthropic', model='m', prompt_version='p'")
    conn.commit()
    conn.close()
    r = esporta(client, sid, text_list=True, csv=True).json()
    assert sorted(r["lists"]) == ["Selecta_favorites.csv", "Selecta_favorites.txt"]
    testo = (cartella / SEL / "Selecta_favorites.csv").read_bytes().decode("utf-8-sig")
    righe_csv = list(csv.DictReader(io.StringIO(testo)))
    assert len(righe_csv) == len(kept)
    note = {r["ai_note"] for r in righe_csv}
    assert '\'=HYPERLINK("http://x")' in note and '\'+1,"due"' in note  # citazione intatta
    assert all(n[:1] not in export.CSV_DANGEROUS for n in note)
    assert "'@cmd" in note


def test_csv_cella_unit():
    for pericolosa in ("=1+1", "+1", "-1", "@a", "\tx", "\rx"):
        assert export.csv_cell(pericolosa) == "'" + pericolosa
    assert export.csv_cell("normale, con virgola") == "normale, con virgola"
    assert export.csv_cell(None) == "" and export.csv_cell(3.5) == "3.5"
    riga = {
        "file": "=a.jpg", "scene": 1, "ai_score": None, "sharpness": 1.0, "exposure": 0.5,
        "decision": "AI pick", "ai_note": 'dice "ciao", poi basta',
    }  # fmt: skip
    letto = export.build_csv([riga]).decode("utf-8-sig")
    righe_csv = list(csv.reader(io.StringIO(letto)))
    assert righe_csv[1][0] == "'=a.jpg" and righe_csv[1][6] == 'dice "ciao", poi basta'


def test_anteprima_dell_operazione(sessione):
    _, client, sid, cartella = sessione
    p = client.get(f"/api/sessions/{sid}/export/preview").json()
    assert p["files"] == len(tenute(client, sid)) and p["bytes"] > 0
    assert p["bytes_written"] == p["bytes"] and p["destination_exists"] is False
    h = client.get(f"/api/sessions/{sid}/export/preview", params={"mode": "hardlink"}).json()
    assert h["bytes_written"] == 0 and h["hardlink_cross_device"] == 0
    assert not (cartella / SEL).exists()  # l'anteprima non scrive nulla
    assert (
        client.get(f"/api/sessions/{sid}/export/preview", params={"mode": "x"}).status_code == 422
    )


# ---------- apri cartella ----------


@pytest.mark.real_commands
def test_apri_cartella_senza_shell_e_senza_percorsi_dalla_richiesta(sessione, monkeypatch):
    _, client, sid, cartella = sessione
    chiamate = []

    class Finto:
        def __init__(self, cmd, **kw):
            chiamate.append((cmd, kw))

    monkeypatch.setattr(export.subprocess, "Popen", Finto)
    monkeypatch.setattr(export.sys, "platform", "linux")
    # xdg-open cercato solo nelle voci assolute del PATH, lanciato con il percorso assoluto
    bin_ = cartella.parent / "bin"
    bin_.mkdir()
    xdg = bin_ / "xdg-open"
    xdg.write_text("#!/bin/sh\n", "utf-8")
    xdg.chmod(0o755)
    monkeypatch.setenv("PATH", f":.:{bin_}")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/lib/mine")
    assert client.post(f"/api/sessions/{sid}/export/open").status_code == 409  # non esiste ancora
    esporta(client, sid)
    r = client.post(f"/api/sessions/{sid}/export/open", json={"path": "/etc"})
    assert r.status_code == 200 and r.json()["opened"] is True
    (cmd, kw) = chiamate[0]
    assert cmd == [str(xdg), str(cartella.resolve() / SEL)] and not kw.get("shell")
    assert kw["env"]["LD_LIBRARY_PATH"] == "/usr/lib/mine"  # ambiente ripulito (browser.py)

    # programma non disponibile: nessun 500, si restituisce il percorso
    def manca(*a, **k):
        raise FileNotFoundError("xdg-open")

    monkeypatch.setattr(export.subprocess, "Popen", manca)
    r = client.post(f"/api/sessions/{sid}/export/open")
    assert r.status_code == 200 and r.json() == {
        "opened": False,
        "path": str(cartella.resolve() / SEL),
    }


# ---------- statistiche ----------


def test_statistiche_coerenti_e_report_senza_percorsi_ne_chiavi(sessione):
    app, client, sid, cartella = sessione
    assert client.post(f"/api/sessions/{sid}/evaluate").status_code == 202
    app.state.eval_jobs.wait(30)
    st = client.get(f"/api/sessions/{sid}/stats").json()
    f = foto(client, sid)
    assert st["total"] == len(f) == 6
    assert st["selected"] == len(tenute(client, sid))
    assert st["selected"] + st["discarded"] == st["total"]
    assert sum(st["discard_reasons"].values()) == st["discarded"]
    # i difetti rilevati sulle foto scartate si ritrovano nei motivi
    kept = tenute(client, sid)
    blur = sum(
        1
        for pid, x in f.items()
        if pid not in kept and {d["kind"] for d in x["defects"]} & {"blurry", "motion"}
    )
    assert st["discard_reasons"]["blur"] == blur
    req = righe(
        "SELECT COUNT(*), SUM(tokens_in), SUM(tokens_out), SUM(cost) FROM ai_requests "
        "WHERE session_id = ?",
        sid,
    )[0]
    assert st["ai"]["requests"] == req[0] and st["ai"]["tokens_in"] == req[1]
    assert st["ai"]["tokens_out"] == req[2] and st["ai"]["cost"] == pytest.approx(req[3], abs=1e-6)
    assert st["ai"]["local"] is False and st["total_groups"] == len(gruppi(client, sid))
    # il report non contiene chiavi né percorsi assoluti: solo il nome della cartella
    testo = json.dumps(st)
    assert K_ANT not in testo and str(cartella.parent) not in testo and "/" not in testo
    assert st["folder_name"] == cartella.name
    # dopo una correzione cambiano selezionate e motivi, sempre coerenti
    g = gruppi(client, sid)[0]
    client.put("/api/decisions", json={"session_id": sid, "decisions": [
        {"photo_id": g["photo_ids"][0], "choice": "reject"}]})  # fmt: skip
    st2 = client.get(f"/api/sessions/{sid}/stats").json()
    assert st2["selected"] + st2["discarded"] == 6
    assert sum(st2["discard_reasons"].values()) == st2["discarded"]
    assert st2["discard_reasons"]["user"] >= 1


def test_statistiche_senza_analisi_ai(sessione):
    _, client, sid, _ = sessione
    st = client.get(f"/api/sessions/{sid}/stats").json()
    assert st["ai"]["requests"] == 0 and st["ai"]["cost"] == 0 and st["ai"]["evaluated"] == 0
    assert st["ai"]["local"] is False and st["elapsed_seconds"] >= 0


# ---------- eliminazione ----------


def test_eliminazione_rimuove_solo_dati_e_anteprime(sessione):
    _, client, sid, cartella = sessione
    esporta(client, sid)
    prima = snapshot(cartella, escludi=None)
    elenco_prima = elenco(cartella)
    previews = [cfgmod.data_dir() / r["preview_path"] for r in righe(
        "SELECT preview_path FROM photos WHERE session_id = ?", sid)]  # fmt: skip
    assert previews and all(p.is_file() for p in previews)
    r = client.delete(f"/api/sessions/{sid}")
    assert r.status_code == 200 and r.json()["previews_removed"] == len(previews)
    assert not any(p.exists() for p in previews)
    for tab in ("sessions", "photos", "groups", "photo_metrics", "decisions", "ai_requests"):
        assert righe(f"SELECT COUNT(*) FROM {tab}")[0][0] == 0
    assert snapshot(cartella, escludi=None) == prima and elenco(cartella) == elenco_prima
    assert client.delete(f"/api/sessions/{sid}").status_code == 404


def test_eliminazione_tiene_le_anteprime_condivise_con_un_altra_sessione(app_client, tmp_path):
    _, client = app_client
    cartella = crea_cartella(tmp_path / "foto")
    a, b = importa(client, cartella), importa(client, cartella)
    anteprime = [
        cfgmod.data_dir() / r["preview_path"]
        for r in righe("SELECT preview_path FROM photos WHERE session_id = ?", a)
    ]
    assert client.delete(f"/api/sessions/{a}").json()["previews_removed"] == 0
    assert all(p.is_file() for p in anteprime)  # la sessione b le usa ancora
    assert client.get(f"/api/sessions/{b}/photos").status_code == 200
    assert client.delete(f"/api/sessions/{b}").json()["previews_removed"] == len(anteprime)


def test_eliminazione_non_segue_collegamenti_simbolici_nella_cache(sessione, tmp_path):
    _, client, sid, _ = sessione
    vittima = tmp_path / "importante.jpg"
    vittima.write_bytes(b"da non cancellare")
    rel = righe("SELECT preview_path FROM photos WHERE session_id = ? LIMIT 1", sid)[0][0]
    anteprima = cfgmod.data_dir() / rel
    anteprima.unlink()
    anteprima.symlink_to(vittima)
    client.delete(f"/api/sessions/{sid}")
    assert vittima.read_bytes() == b"da non cancellare"
    # un percorso che esce dalla cache non si cancella nemmeno se è un file vero
    assert export is not None
    from selecta.sessions import _inside_previews

    assert _inside_previews("../../" + vittima.name) is None
    assert _inside_previews(str(vittima)) is None


@pytest.mark.parametrize(
    "sql,atteso",
    [
        ("UPDATE sessions SET status = 'processing'", "import_running"),
        ("UPDATE sessions SET analysis_status = 'running'", "analysis_running"),
        ("UPDATE sessions SET analysis_status = 'queued'", "analysis_running"),
        ("UPDATE sessions SET eval_status = 'running'", "evaluation_running"),
    ],
)
def test_eliminazione_rifiutata_con_attivita_in_corso(sessione, sql, atteso):
    _, client, sid, cartella = sessione
    prima = snapshot(cartella, escludi=None)
    conn = db.connect()
    conn.execute(sql)
    conn.commit()
    conn.close()
    r = client.delete(f"/api/sessions/{sid}")
    assert r.status_code == 409 and r.json()["detail"] == {"error": atteso}
    assert client.get(f"/api/sessions/{sid}").status_code == 200  # niente è stato tolto
    assert righe("SELECT COUNT(*) FROM photos")[0][0] == 6
    assert snapshot(cartella, escludi=None) == prima


def test_eliminazione_rifiutata_durante_un_esportazione(sessione):
    _, client, sid, _ = sessione
    export._active.add(sid)
    try:
        r = client.delete(f"/api/sessions/{sid}")
        assert r.status_code == 409 and r.json()["detail"] == {"error": "export_running"}
        r = esporta(client, sid)
        assert r.status_code == 409 and r.json()["detail"] == {"error": "export_running"}
    finally:
        export._active.discard(sid)
    assert client.delete(f"/api/sessions/{sid}").status_code == 200


# ---------- protezioni comuni ----------


def test_id_enormi_origin_esterno_e_sessione_inesistente(app_client):
    app, client = app_client
    chiamate = [
        ("put", "/api/decisions", PUT_OK),
        ("get", "/api/sessions/{}/decisions", None),
        ("post", "/api/sessions/{}/export", {}),
        ("get", "/api/sessions/{}/export/preview", None),
        ("post", "/api/sessions/{}/export/open", None),
        ("get", "/api/sessions/{}/stats", None),
        ("delete", "/api/sessions/{}", None),
    ]  # fmt: skip
    for metodo, url, corpo in chiamate[1:]:  # (il PUT ha la sessione nel corpo: sotto)
        kw = {} if corpo is None else {"json": corpo}
        enorme = getattr(client, metodo)(url.format(HUGE), **kw)
        assert enorme.status_code == 422, (url, enorme.text)
        assert "detail" in enorme.json() and str(HUGE) not in enorme.text
        cross = getattr(client, metodo)(url.format(1), headers=CROSS, **kw)
        assert cross.status_code == 403, (url, cross.status_code)
        manca = getattr(client, metodo)(url.format(999999), **kw)
        assert manca.status_code in (404, 422), (url, manca.status_code)
        if "{}" in url:
            assert manca.status_code == 404 and manca.json()["detail"] == {
                "error": "session_not_found"
            }
    put = client.put("/api/decisions", json={**PUT_OK, "session_id": HUGE})
    assert put.status_code == 422 and str(HUGE) not in put.text
    assert client.put("/api/decisions", json=PUT_OK, headers=CROSS).status_code == 403
    # anche Origin senza Sec-Fetch-Site
    r = client.put("/api/decisions", headers={"Sec-Fetch-Site": "", "Origin": "http://evil.example"},
                   json=chiamate[0][2])  # fmt: skip
    assert r.status_code in (403, 404, 422)
    assert client.put("/api/decisions", json={"session_id": 999999, "decisions": [
        {"photo_id": 1, "choice": "keep"}]}).status_code == 404  # fmt: skip


def test_nessun_500_su_input_anomali(sessione):
    _, client, sid, _ = sessione
    for corpo in (None, [], "x", {"mode": "../../etc"}, {"structure": 3}, {"csv": "forse"},
                  {"mode": "hardlink", "dest": "/tmp"}):  # fmt: skip
        r = client.post(f"/api/sessions/{sid}/export", json=corpo)
        assert r.status_code < 500, (corpo, r.text)
    for corpo in ({}, {"session_id": "a"}, {"session_id": sid, "decisions": "x"},
                  {"session_id": sid, "decisions": [{"photo_id": -1, "choice": "keep"}]},
                  {"session_id": True, "decisions": []}):  # fmt: skip
        assert client.put("/api/decisions", json=corpo).status_code == 422


# ---------- configurazione ----------


def test_commenti_aggiunti_al_config_in_inglese():
    """Completando un config.toml di una versione precedente, i commenti scritti da Selecta sono in
    inglese e non citano le fasi di sviluppo."""
    cfgmod.config_path().parent.mkdir(parents=True, exist_ok=True)
    cfgmod.config_path().write_text("[app]\nport = 8000\n", "utf-8")
    cfgmod.load_config()
    testo = cfgmod.config_path().read_text("utf-8")
    commenti = [r for r in testo.splitlines() if r.startswith("#")]
    assert len(commenti) == len(cfgmod._SECTIONS)
    for riga in commenti:
        assert "added by Selecta" in riga, riga
        assert not re.search(r"Fase|Phase|aggiunt|vedi|Soglie|Esportazione", riga), riga


def test_sezione_export_nel_config_con_valori_predefiniti(tmp_path):
    from selecta.config import Config, load_config

    cfg = Config()
    assert (cfg.export.mode, cfg.export.structure) == ("copy", "single")
    cfgmod.save_config(cfg)
    testo = cfgmod.config_path().read_text()
    assert "[export]" in testo and 'scene_folder_prefix = "scene"' in testo
    # un config.toml di una versione precedente si completa senza toccare il resto
    vecchio = "\n".join(
        r for r in testo.split("\n") if not r.startswith(("scene_folder_prefix", "[export]"))
    )
    cfgmod.config_path().write_text(vecchio)
    assert load_config().export.scene_folder_prefix == "scene"
    assert 'scene_folder_prefix = "scene"' in cfgmod.config_path().read_text()
    # un valore già salvato dall'utente (anche il vecchio predefinito «scena») resta valido
    cfgmod.config_path().write_text(
        cfgmod.config_path()
        .read_text()
        .replace('scene_folder_prefix = "scene"', 'scene_folder_prefix = "scena"')
    )
    assert load_config().export.scene_folder_prefix == "scena"
    assert 'scene_folder_prefix = "scena"' in cfgmod.config_path().read_text()
    # valori non validi rifiutati
    for campo, valore in (("mode", "move"), ("structure", "x"), ("scene_folder_prefix", "../a")):
        c = Config()
        setattr(c.export, campo, valore)
        with pytest.raises(cfgmod.ConfigError):
            c.validate()


def test_il_database_vecchio_si_migra_senza_perdere_dati(tmp_path):
    p = tmp_path / "vecchio.db"
    conn = sqlite3.connect(p)
    conn.executescript(
        "CREATE TABLE sessions (id INTEGER PRIMARY KEY, folder TEXT NOT NULL);"
        "INSERT INTO sessions (folder) VALUES ('/x');"
    )
    conn.commit()
    conn.close()
    db.init_db(p)
    db.init_db(p)  # secondo avvio: nessun errore
    c = db.connect(p)
    assert c.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1
    c.execute(
        "INSERT INTO decisions (session_id, photo_id, choice, source) VALUES (1,NULL,'keep','user')"
    )
    c.close()


# ---------- elenco delle sessioni, percorsi senza descrittori di cartella ----------


def test_elenco_sessioni_con_foto_selezionate(sessione):
    _, client, sid, _ = sessione
    (voce,) = client.get("/api/sessions").json()
    assert voce["selected"] == len(tenute(client, sid))
    g = gruppi(client, sid)[0]
    client.put("/api/decisions", json={"session_id": sid, "decisions": [
        {"photo_id": p, "choice": "reject"} for p in g["photo_ids"]]})  # fmt: skip
    (dopo,) = client.get("/api/sessions").json()
    assert dopo["selected"] == voce["selected"] - 1


def test_esportazione_senza_descrittori_di_cartella(sessione, monkeypatch, tmp_path):
    """Dove `dir_fd` manca (Windows) si lavora con i percorsi: stesse regole."""
    _, client, sid, cartella = sessione
    monkeypatch.setattr(export, "_USE_DIR_FD", False)
    prima = snapshot(cartella)
    r = esporta(client, sid, structure="scenes", text_list=True).json()
    assert r["ok"] and r["written"] == len(tenute(client, sid))
    assert esporta(client, sid, structure="scenes", text_list=True).json()["written"] == 0
    assert snapshot(cartella) == prima
    shutil.rmtree(cartella / SEL)
    fuori = tmp_path / "altrove"
    fuori.mkdir()
    (cartella / SEL).symlink_to(fuori, target_is_directory=True)
    assert esporta(client, sid).status_code == 409 and list(fuori.iterdir()) == []


# ---------- cartella di esportazione: nome nuovo e nome delle versioni di prova ----------

VECCHIA = "Selecta_selezione"  # scanner.LEGACY_EXPORT_DIR_NAMES


def stato_cartella(d: Path) -> dict[str, tuple]:
    """Hash, mtime, inode e dimensione di ogni voce sotto `d` (compresa `d`)."""
    out = {".": ("dir", d.stat().st_ino, d.stat().st_mtime_ns)}
    for p in sorted(d.rglob("*")):
        st = p.lstat()
        dati = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir"
        out[str(p.relative_to(d))] = (dati, st.st_ino, st.st_mtime_ns, st.st_size)
    return out


def crea_vecchia(cartella: Path) -> Path:
    vecchia = cartella / VECCHIA
    _save(_noise(41), vecchia / "DSC_0001.JPG")
    _save(_noise(42), vecchia / "scena-001" / "DSC_0003.JPG")
    (vecchia / "Selecta_preferiti.txt").write_text("DSC_0001.JPG\n", "utf-8")
    return vecchia


def test_nome_della_cartella_definito_una_volta():
    from selecta import scanner, xmp

    assert scanner.EXPORT_DIR_NAME == "Selecta_selection"
    assert scanner.LEGACY_EXPORT_DIR_NAMES == ("Selecta_selezione",)
    assert export.EXPORT_DIR_NAME is scanner.EXPORT_DIR_NAME
    assert xmp.EXPORT_DIR_NAME is scanner.EXPORT_DIR_NAME
    # il frontend usa lo stesso nome (texts.ts, EXPORT_DIR)
    testi = (Path(__file__).parents[1] / "frontend" / "src" / "texts.ts").read_text("utf-8")
    assert f"export const EXPORT_DIR = '{scanner.EXPORT_DIR_NAME}'" in testi
    # il nome vecchio compare nel backend solo come costante
    for f in (Path(__file__).parents[1] / "backend" / "selecta").rglob("*.py"):
        n = f.read_text("utf-8").count(VECCHIA)
        assert n == (1 if f.name == "scanner.py" else 0), f.name


def test_scansione_ignora_la_cartella_nuova_e_la_vecchia(tmp_path):
    from selecta import scanner

    d = tmp_path / "foto"
    _save(_noise(1), d / "a.jpg")
    _save(_noise(2), d / "sotto" / "b.jpg")
    for nome in (SEL, VECCHIA, SEL.upper(), VECCHIA.lower()):
        _save(_noise(3), d / nome / "c.jpg")
        _save(_noise(4), d / "sotto" / nome / "scene-001" / "d.jpg")
    assert sorted(p.name for p in scanner.scan_photos(d)) == ["a.jpg", "b.jpg"]
    conteggio = scanner.count_jpegs_bounded(
        d, True, max_seconds=10, max_entries=10_000, max_count=1000
    )
    assert conteggio == (2, False)
    assert scanner.is_export_dir_name("selecta_SELECTION")
    assert scanner.is_export_dir_name("SELECTA_SELEZIONE")
    assert not scanner.is_export_dir_name("Selecta")


def test_importazione_ignora_la_vecchia_cartella(app_client, tmp_path):
    _, client = app_client
    cartella = crea_cartella(tmp_path / "foto")
    crea_vecchia(cartella)
    sid = importa(client, cartella)
    assert client.get(f"/api/sessions/{sid}").json()["total"] == 6
    for r in righe("SELECT path FROM photos WHERE session_id = ?", sid):
        assert VECCHIA not in r["path"]


def test_esportazione_scrive_solo_nella_nuova_e_non_tocca_la_vecchia(sessione, monkeypatch):
    _, client, sid, cartella = sessione
    vecchia = crea_vecchia(cartella)
    prima = stato_cartella(vecchia)
    anteprima = client.get(f"/api/sessions/{sid}/export/preview").json()
    assert anteprima["destination_exists"] is False  # la vecchia non conta come destinazione
    r = esporta(client, sid, structure="scenes", text_list=True, csv=True)
    assert r.status_code == 200 and r.json()["ok"], r.text
    nuova = cartella / SEL
    assert nuova.is_dir() and any(p.name.startswith("scene-") for p in nuova.iterdir())
    assert (nuova / "Selecta_favorites.txt").is_file()
    assert stato_cartella(vecchia) == prima  # nessuna migrazione, spostamento o cancellazione
    # XMP: accanto agli originali e alle copie nuove, mai nella vecchia cartella
    assert client.post(f"/api/sessions/{sid}/xmp").status_code == 200
    assert any(p.suffix == ".xmp" for p in nuova.rglob("*"))
    assert stato_cartella(vecchia) == prima
    # apri cartella: solo la nuova (nessun file manager vero)
    aperte = []
    monkeypatch.setattr(export, "open_in_file_manager", lambda p: aperte.append(p) or True)
    assert client.post(f"/api/sessions/{sid}/export/open").json()["path"].endswith(SEL)
    assert len(aperte) == 1 and aperte[0].endswith(SEL)


def test_eliminare_la_sessione_non_tocca_nessuna_delle_due(sessione):
    _, client, sid, cartella = sessione
    vecchia = crea_vecchia(cartella)
    assert esporta(client, sid).status_code == 200
    nuova = stato_cartella(cartella / SEL)
    prima = stato_cartella(vecchia)
    assert client.delete(f"/api/sessions/{sid}").status_code == 200
    assert stato_cartella(cartella / SEL) == nuova
    assert stato_cartella(vecchia) == prima


@pytest.mark.skipif(sys.platform == "win32", reason="collegamenti simbolici")
def test_vecchia_cartella_collegamento_non_seguita(sessione, tmp_path):
    """Una vecchia Selecta_selezione che è un collegamento non conta: l'esportazione va nella
    nuova e non scrive nulla oltre il collegamento."""
    _, client, sid, cartella = sessione
    fuori = tmp_path / "altrove"
    fuori.mkdir()
    (cartella / VECCHIA).symlink_to(fuori, target_is_directory=True)
    assert esporta(client, sid).status_code == 200
    assert list(fuori.iterdir()) == []
    assert (cartella / SEL).is_dir() and not (cartella / SEL).is_symlink()
