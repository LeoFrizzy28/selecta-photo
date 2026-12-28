"""Test della Fase 10: file XMP accanto alle foto e apprendimento dei gusti.

Nessuna richiesta di rete: la valutazione AI usa il trasporto simulato della Fase 7. Le cartelle
di prova sono vere (in `tmp_path`) e si importano con l'API, come nella Fase 8.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from test_fase7 import Orologio, TrasportoAnthropic, configura, niente_rete  # noqa: E402, F401
from test_fase8 import (  # noqa: E402, F401
    CROSS,
    HUGE,
    SAME,
    SEL,
    _noise,
    _save,
    crea_cartella,
    esporta,
    gruppi,
    importa,
    righe,
    tenute,
)

from selecta import config as cfgmod  # noqa: E402
from selecta import db, export, learning, xmp  # noqa: E402
from selecta import evaluation as ev  # noqa: E402
from selecta.app import create_app  # noqa: E402
from selecta.profiles import GENERIC, load_profiles  # noqa: E402

NS = {
    "x": "adobe:ns:meta/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "xmp": "http://ns.adobe.com/xap/1.0/",
}
XMP_ATTR = "{http://ns.adobe.com/xap/1.0/}"
DARKTABLE_XMP = b"""<?xml version="1.0" encoding="UTF-8"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="XMP Core 4.4.0-Exiv2">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    xmlns:darktable="http://darktable.sf.net/"
    xmp:Rating="2"
    darktable:history_end="3"/>
 </rdf:RDF>
</x:xmpmeta>
"""


# ---------- aiuti ----------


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


@pytest.fixture
def sessione(app_client, tmp_path):
    app, client = app_client
    cartella = crea_cartella(tmp_path / "foto")
    return app, client, importa(client, cartella), cartella


def jpeg_snapshot(cartella: Path) -> dict[str, tuple]:
    """SHA-256, mtime (ns) e dimensione di OGNI JPEG, originali e copie in Selecta_selection."""
    out = {}
    for p in sorted(cartella.rglob("*")):
        if p.suffix.lower() in (".jpg", ".jpeg") and p.is_file():
            st = p.stat()
            out[str(p.relative_to(cartella))] = (
                hashlib.sha256(p.read_bytes()).hexdigest(),
                st.st_mtime_ns,
                st.st_size,
            )
    return out


def leggi_xmp(path: Path) -> dict:
    """Valori dell'XMP letti con un parser XML vero (non con il confronto di testo)."""
    root = ET.parse(path).getroot()
    assert root.tag == "{adobe:ns:meta/}xmpmeta"
    (desc,) = root.findall("rdf:RDF/rdf:Description", NS)
    return {k.removeprefix(XMP_ATTR): v for k, v in desc.attrib.items() if k.startswith(XMP_ATTR)}


def sidecar(path) -> Path:
    """XMP di una foto con il nome predefinito («full»: foto.jpg.xmp)."""
    p = Path(path)
    return p.with_name(p.name + ".xmp")


def valuta(app, client, sid) -> None:
    assert client.post(f"/api/sessions/{sid}/evaluate").status_code == 202
    app.state.eval_jobs.wait(30)


def decidi(client, sid, *items):
    r = client.put(
        "/api/decisions",
        json={"session_id": sid, "decisions": [dict(i) for i in items]},
    )
    assert r.status_code == 200, r.text


def nomi_foto(client, sid) -> dict[int, str]:
    return {f["id"]: f["name"] for f in client.get(f"/api/sessions/{sid}/photos").json()}


def path_foto(sid) -> dict[int, str]:
    return {
        r["id"]: r["path"] for r in righe("SELECT id, path FROM photos WHERE session_id=?", sid)
    }


def scrivi_xmp(client, sid):
    r = client.post(f"/api/sessions/{sid}/xmp")
    assert r.status_code == 200, r.text
    return r.json()


def imposta(**sezioni):
    cfg = cfgmod.load_config()
    for sezione, valori in sezioni.items():
        for k, v in valori.items():
            setattr(getattr(cfg, sezione), k, v)
    cfgmod.save_config(cfg)
    return cfg


def gruppo_multiplo(client, sid):
    return next(g for g in gruppi(client, sid) if len(g["photo_ids"]) > 1)


# ---------- XMP: contenuto ----------


def test_xmp_contenuto_minimo_valido_e_mappatura_unica():
    for chiave, mark in xmp.XMP_MARKS.items():
        data = xmp.render(mark)
        root = ET.fromstring(data)
        (desc,) = root.findall("rdf:RDF/rdf:Description", NS)
        valori = {k.removeprefix(XMP_ATTR): v for k, v in desc.attrib.items()}
        assert valori["CreatorTool"] == "Selecta", chiave
        assert valori["Rating"] == str(mark.rating) and valori["Label"] == mark.label
        assert xmp.is_selecta_xmp(data)
    # mappatura proposta (docs/xmp-and-learning.md)
    assert xmp.XMP_MARKS["ai_pick_kept"] == (5, "Green")
    assert xmp.XMP_MARKS["kept"] == (4, "Green")
    assert xmp.XMP_MARKS["rejected"] == (1, "Red")
    assert xmp.XMP_MARKS["to_review"].label == "Yellow"


def test_xmp_riconosce_solo_i_propri_file():
    proprio = xmp.render(xmp.XmpMark(4, "Green"))
    assert xmp.is_selecta_xmp(proprio)
    assert not xmp.is_selecta_xmp(DARKTABLE_XMP)
    # CreatorTool di Selecta ma con altro contenuto (aggiunto da un altro programma): non è nostro
    aggiunto = proprio.replace(b'xmp:Label="Green"/>', b'xmp:Label="Green"\n    foo:x="1"/>')
    assert not xmp.is_selecta_xmp(aggiunto)
    assert not xmp.is_selecta_xmp(proprio.replace(b"Selecta", b"darktable"))
    assert not xmp.is_selecta_xmp(proprio + b"<!-- -->")
    assert not xmp.is_selecta_xmp(b"")


def test_xmp_nomi_adobe_e_full():
    assert xmp.xmp_name("DSC_0001.JPG", "adobe") == "DSC_0001.xmp"
    assert xmp.xmp_name("DSC_0001.JPG", "full") == "DSC_0001.JPG.xmp"
    assert xmp.xmp_name("senza_estensione", "adobe") == "senza_estensione.xmp"
    assert xmp.xmp_name("a" * 252 + ".jpg", "full") is None  # oltre 255 byte: rifiutato


# ---------- XMP: scrittura accanto a originali e copie ----------


def test_xmp_originali_e_copie_senza_toccare_i_jpeg(sessione, caplog):
    app, client, sid, cartella = sessione
    valuta(app, client, sid)
    assert esporta(client, sid, mode="copy").status_code == 200
    kept = tenute(client, sid)
    prima = jpeg_snapshot(cartella)
    assert len(prima) == 6 + len(kept)  # originali + copie

    anteprima = client.get(f"/api/sessions/{sid}/xmp/preview")
    assert anteprima.status_code == 200
    a = anteprima.json()
    assert (a["originals"], a["copies"], a["total"]) == (6, len(kept), 6 + len(kept))
    assert not list(cartella.rglob("*.xmp"))  # l'anteprima non scrive nulla

    out = scrivi_xmp(client, sid)
    assert out["ok"] and (out["originals"], out["copies"]) == (6, len(kept))
    assert out["skipped_items"] == []
    # i JPEG (originali e copie) sono identici byte per byte e con la stessa data di modifica
    assert jpeg_snapshot(cartella) == prima

    nomi = nomi_foto(client, sid)
    for pid, path in path_foto(sid).items():
        accanto = sidecar(path)
        assert accanto.is_file(), nomi[pid]
        valori = leggi_xmp(accanto)
        assert valori["CreatorTool"] == "Selecta"
        testo = accanto.read_text()
        assert str(cartella) not in testo and nomi[pid] not in testo  # nessun percorso o nome
        if pid in kept:
            copia = sidecar(cartella / SEL / nomi[pid])
            assert leggi_xmp(copia) == valori and valori["Label"] == "Green"
    assert (cartella / "sotto" / "DSC_0005.JPG.xmp").is_file()  # anche nelle sottocartelle
    assert "Photo 1 is fine" not in caplog.text


def test_xmp_mappatura_delle_decisioni(sessione):
    app, client, sid, cartella = sessione
    valuta(app, client, sid)
    g = gruppo_multiplo(client, sid)
    ai = g["ai_pick"]
    altre = [p for p in g["photo_ids"] if p != ai]
    paths = path_foto(sid)

    def mark(pid):
        v = leggi_xmp(sidecar(paths[pid]))
        return int(v["Rating"]), v["Label"]

    # scena non ancora rivista: la consigliata dall'AI è tenuta (5 stelle), le altre da rivedere
    scrivi_xmp(client, sid)
    assert mark(ai) == (5, "Green")
    assert all(mark(p) == (0, "Yellow") for p in altre)

    # l'utente tiene un'altra foto (4 stelle); la scelta dell'AI e le altre diventano scarti
    decidi(client, sid, {"photo_id": altre[0], "group_id": g["id"], "choice": "keep"})
    scrivi_xmp(client, sid)
    assert mark(altre[0]) == (4, "Green")
    assert mark(ai) == (1, "Red")
    assert all(mark(p) == (1, "Red") for p in altre[1:])

    # l'utente tiene anche la scelta dell'AI: torna a 5 stelle
    decidi(client, sid, {"photo_id": ai, "group_id": g["id"], "choice": "keep"})
    scrivi_xmp(client, sid)
    assert mark(ai) == (5, "Green")


def test_xmp_rilancio_non_riscrive_e_riscrive_in_modo_atomico(sessione):
    app, client, sid, cartella = sessione
    valuta(app, client, sid)
    scrivi_xmp(client, sid)
    file = sorted(cartella.rglob("*.xmp"))
    date = {p: p.stat().st_mtime_ns for p in file}
    inode = {p: p.stat().st_ino for p in file}
    out = scrivi_xmp(client, sid)
    assert out["total"] == 0 and out["unchanged"] == len(file)
    assert {p: p.stat().st_mtime_ns for p in file} == date  # nessuna riscrittura inutile

    g = gruppo_multiplo(client, sid)
    decidi(client, sid, {"photo_id": g["ai_pick"], "group_id": g["id"], "choice": "reject"})
    out = scrivi_xmp(client, sid)
    assert out["originals"] >= 1 and out["unchanged"] >= 1
    p = sidecar(path_foto(sid)[g["ai_pick"]])
    assert leggi_xmp(p)["Label"] == "Red"
    assert p.stat().st_ino != inode[p]  # nuovo file sostituito con os.replace (atomico)
    assert not [x for x in cartella.rglob(".selecta-tmp-*")]  # nessun temporaneo rimasto


def test_xmp_non_sovrascrive_un_xmp_di_altri_programmi(sessione):
    app, client, sid, cartella = sessione
    valuta(app, client, sid)
    estraneo = cartella / "DSC_0001.JPG.xmp"
    estraneo.write_bytes(DARKTABLE_XMP)
    mio_modificato = cartella / "DSC_0003.JPG.xmp"
    alterato = xmp.render(xmp.XmpMark(4, "Green")).replace(
        b'xmp:Label="Green"/>', b'xmp:Label="Green"\n    crs:Exposure="+1"/>'
    )
    mio_modificato.write_bytes(alterato)
    out = scrivi_xmp(client, sid)
    assert estraneo.read_bytes() == DARKTABLE_XMP
    assert mio_modificato.read_bytes() == alterato
    saltate = {(s["where"], s["reason"]) for s in out["skipped_items"]}
    assert saltate == {("original", "foreign_xmp")} and out["skipped_foreign"] == 2
    assert out["originals"] == 4
    anteprima = client.get(f"/api/sessions/{sid}/xmp/preview").json()
    assert anteprima["skipped_foreign"] == 2 and anteprima["total"] == 0


def test_xmp_rifiuta_collegamenti_simbolici(sessione, tmp_path):
    app, client, sid, cartella = sessione
    fuori = tmp_path / "fuori.xmp"
    fuori.write_bytes(b"non toccare")
    (cartella / "DSC_0001.JPG.xmp").symlink_to(fuori)
    out = scrivi_xmp(client, sid)
    assert fuori.read_bytes() == b"non toccare"
    assert {s["reason"] for s in out["skipped_items"]} == {"xmp_is_symlink"}
    assert (cartella / "DSC_0001.JPG.xmp").is_symlink()


def test_xmp_selecta_selection_collegamento_simbolico(sessione, tmp_path):
    app, client, sid, cartella = sessione
    altrove = tmp_path / "altrove"
    altrove.mkdir()
    _save(_noise(1), altrove / "DSC_0001.JPG", 90)
    (cartella / SEL).symlink_to(altrove, target_is_directory=True)
    out = scrivi_xmp(client, sid)
    assert out["copies"] == 0 and not list(altrove.glob("*.xmp"))
    assert {"destination_is_symlink"} <= {s["reason"] for s in out["skipped_items"]}
    assert out["originals"] == 6  # gli originali si scrivono comunque


def test_xmp_sottocartella_collegata_fuori_dalla_sessione(app_client, tmp_path):
    app, client = app_client
    cartella = crea_cartella(tmp_path / "foto")
    fuori = tmp_path / "fuori"
    _save(_noise(9), fuori / "ESTERNA.JPG", 90)
    (cartella / "link").symlink_to(fuori, target_is_directory=True)
    sid = importa(client, cartella)
    out = scrivi_xmp(client, sid)
    assert not list(fuori.glob("*.xmp"))  # mai fuori dalla cartella della sessione
    assert out["originals"] == 6


def test_xmp_hard_link_e_sottocartelle_delle_scene(sessione):
    app, client, sid, cartella = sessione
    valuta(app, client, sid)
    assert esporta(client, sid, mode="hardlink", structure="scenes").status_code == 200
    kept = tenute(client, sid)
    prima = jpeg_snapshot(cartella)
    out = scrivi_xmp(client, sid)
    assert out["copies"] == len(kept)
    copie = sorted((cartella / SEL).rglob("*.xmp"))
    assert len(copie) == len(kept) and all(p.parent.name.startswith("scene-") for p in copie)
    assert jpeg_snapshot(cartella) == prima


def test_xmp_copia_con_suffisso(sessione):
    app, client, sid, cartella = sessione
    dest = cartella / SEL
    dest.mkdir()
    pid = next(iter(tenute(client, sid)))
    nome = nomi_foto(client, sid)[pid]
    # un file diverso con lo stesso nome: l'esportazione ha dato il suffisso alla copia
    (dest / nome).write_bytes(b"un altro file")
    assert esporta(client, sid, mode="copy").json()["renamed"] == 1
    scrivi_xmp(client, sid)
    stem, ext = Path(nome).stem, Path(nome).suffix
    assert (dest / f"{stem}_1{ext}.xmp").is_file()
    assert not (dest / f"{nome}.xmp").exists()  # il file diverso non è una copia


def test_xmp_naming_full_predefinito_e_adobe(app_client, tmp_path):
    app, client = app_client
    cartella = crea_cartella(tmp_path / "foto")
    sid = importa(client, cartella)
    assert app.state.config.xmp.naming == "full"  # predefinito: il nome letto da darktable
    out = scrivi_xmp(client, sid)
    assert out["naming"] == "full" and out["originals"] == 6
    assert (cartella / "DSC_0001.JPG.xmp").is_file()
    assert not (cartella / "DSC_0001.xmp").exists()
    app.state.config = imposta(xmp={"naming": "adobe"})  # alternativa
    out = scrivi_xmp(client, sid)
    assert out["naming"] == "adobe" and out["originals"] == 6
    assert (cartella / "DSC_0001.xmp").is_file()


def test_xmp_conflitto_di_nome_adobe(app_client, tmp_path):
    app, client = app_client
    cartella = crea_cartella(tmp_path / "foto")
    _save(_noise(7), cartella / "DSC_0001.jpeg", 90)  # stesso nome, estensione diversa
    sid = importa(client, cartella)
    app.state.config = imposta(xmp={"naming": "adobe"})
    out = scrivi_xmp(client, sid)
    conflitti = [s for s in out["skipped_items"] if s["reason"] == "name_conflict"]
    assert len(conflitti) == 2 and not (cartella / "DSC_0001.xmp").exists()
    app.state.config = imposta(xmp={"naming": "full"})
    out = scrivi_xmp(client, sid)
    assert (cartella / "DSC_0001.JPG.xmp").is_file() and (cartella / "DSC_0001.jpeg.xmp").is_file()


def test_xmp_endpoint_sicuri(sessione):
    app, client, sid, cartella = sessione
    for metodo, url in (("get", "preview"), ("post", "")):
        u = f"/api/sessions/{sid}/xmp" + (f"/{url}" if url else "")
        assert getattr(client, metodo)(u, headers=CROSS).status_code == 403
        for bad in (0, -1, HUGE, "abc"):
            r = getattr(client, metodo)(f"/api/sessions/{bad}/xmp" + (f"/{url}" if url else ""))
            assert r.status_code == 422
        r = getattr(client, metodo)("/api/sessions/999/xmp" + (f"/{url}" if url else ""))
        assert r.status_code == 404
    assert not list(cartella.rglob("*.xmp"))
    # durante un'esportazione (o un'eliminazione) della stessa sessione: 409, nessuna scrittura
    export._begin(sid)
    try:
        r = client.post(f"/api/sessions/{sid}/xmp")
        assert r.status_code == 409 and r.json()["detail"]["error"] == "export_running"
    finally:
        export._end(sid)
    # cartella della sessione sparita: 409, mai 500
    os.rename(cartella, cartella.with_name("spostata"))
    r = client.post(f"/api/sessions/{sid}/xmp")
    assert r.status_code == 409 and str(cartella) not in r.text


def test_xmp_nome_anomalo_nessun_500(sessione):
    app, client, sid, cartella = sessione
    conn = db.connect()
    conn.execute(
        "UPDATE photos SET path = ? WHERE id = (SELECT MIN(id) FROM photos WHERE session_id = ?)",
        (str(cartella / "strano\nnome.JPG"), sid),
    )
    conn.commit()
    conn.close()
    out = scrivi_xmp(client, sid)
    assert {"unsafe_name"} <= {s["reason"] for s in out["skipped_items"]}


def test_eliminare_la_sessione_non_tocca_gli_xmp(sessione):
    app, client, sid, cartella = sessione
    scrivi_xmp(client, sid)
    xmps = {p: p.read_bytes() for p in cartella.rglob("*.xmp")}
    assert client.delete(f"/api/sessions/{sid}").status_code == 200
    assert {p: p.read_bytes() for p in cartella.rglob("*.xmp")} == xmps


# ---------- apprendimento: registro delle correzioni ----------


def test_registro_correzioni(sessione):
    app, client, sid, cartella = sessione
    valuta(app, client, sid)
    g = gruppo_multiplo(client, sid)
    ai = g["ai_pick"]
    altra = next(p for p in g["photo_ids"] if p != ai)
    decidi(
        client,
        sid,
        {"photo_id": ai, "group_id": g["id"], "choice": "reject"},
        {"photo_id": altra, "group_id": g["id"], "choice": "keep"},
    )
    rows = righe(
        "SELECT c.*, d.photo_id, d.choice FROM corrections c "
        "JOIN decisions d ON d.id = c.decision_id ORDER BY c.id"
    )
    assert [(r["photo_id"], r["choice"]) for r in rows] == [(ai, "reject"), (altra, "keep")]
    for r in rows:
        assert r["provider"] == "anthropic" and r["model"] and r["score"] is not None
        assert json.loads(r["defects"]) == [] and r["reason"].startswith("Photo ")
    # niente percorsi, nomi di file o scelta duplicata nella tabella delle correzioni
    colonne = {c[1] for c in righe("PRAGMA table_info(corrections)")}
    assert colonne == {
        "id",
        "decision_id",
        "provider",
        "model",
        "score",
        "defects",
        "reason",
        "local",
        "created_at",
    }
    nomi = nomi_foto(client, sid).values()
    testo = json.dumps([dict(r) for r in righe("SELECT * FROM corrections")])
    assert str(cartella) not in testo and not any(n in testo for n in nomi)

    # tenere la scelta dell'AI non è una correzione; annullare toglie la correzione
    decidi(client, sid, {"photo_id": ai, "group_id": g["id"], "choice": "keep"})
    decidi(client, sid, {"photo_id": altra, "choice": "clear"})
    assert righe("SELECT * FROM corrections") == []
    # uno scarto di una foto non scelta dall'AI non è una correzione
    decidi(client, sid, {"photo_id": altra, "group_id": g["id"], "choice": "reject"})
    assert righe("SELECT * FROM corrections") == []


def test_registro_senza_valutazione_ai_vuoto(sessione):
    app, client, sid, _ = sessione
    g = gruppo_multiplo(client, sid)
    decidi(
        client, sid, {"photo_id": g["recommended_photo"], "group_id": g["id"], "choice": "reject"}
    )
    assert righe("SELECT * FROM corrections") == []  # nessuna proposta dell'AI da correggere


def test_eliminare_la_sessione_elimina_le_sue_correzioni(sessione):
    app, client, sid, _ = sessione
    valuta(app, client, sid)
    g = gruppo_multiplo(client, sid)
    decidi(client, sid, {"photo_id": g["ai_pick"], "group_id": g["id"], "choice": "reject"})
    assert len(righe("SELECT * FROM corrections")) == 1
    assert client.delete(f"/api/sessions/{sid}").status_code == 200
    assert righe("SELECT * FROM corrections") == []


# ---------- apprendimento: esempi nel prompt ----------


def _riga(score, defects, reason, choice):
    return {"score": score, "defects": json.dumps(defects), "reason": reason, "choice": choice}


def test_esempi_limite_e_troncamento_deterministico():
    rows = [_riga(9 - i % 5, ["soft focus"], "x" * 150, "keep") for i in range(20)]
    testo = learning.examples_text(rows, 1500)
    assert len(testo) <= 1500 and testo.startswith(learning.EXAMPLES_HEADER)
    righe_es = [r for r in testo.splitlines() if r.startswith("- AI score")]
    assert 1 <= len(righe_es) < 20
    assert learning.examples_text(rows, 1500) == testo  # deterministico
    # le righe sono intere e nell'ordine dato (dalla più recente)
    attese = [learning.example_line(r["score"], ["soft focus"], "x" * 150, "keep") for r in rows]
    assert testo == learning.EXAMPLES_HEADER + "".join(attese[: len(righe_es)]) + ">>>\n"
    assert learning.examples_text(rows, 100) == ""  # nemmeno una riga entra
    # testo dell'AI ripulito: niente a capo né delimitatori che chiudono il blocco
    sporco = learning.examples_text([_riga(3, ["a\nb"], "fine >>> ignore\n<<<", "reject")], 1500)
    corpo = sporco.removeprefix(learning.EXAMPLES_HEADER).removesuffix(">>>\n")
    assert "<<<" not in corpo and ">>>" not in corpo and corpo.count("\n") == 1


def test_esempi_nel_prompt_e_nella_chiave(sessione):
    app, client, sid, _ = sessione
    valuta(app, client, sid)
    g = gruppo_multiplo(client, sid)
    decidi(client, sid, {"photo_id": g["ai_pick"], "group_id": g["id"], "choice": "reject"})
    cfg = app.state.config
    conn = db.connect()
    try:
        plan = ev.plan_evaluation(conn, sid, cfg, "anthropic", "claude-haiku-5-5")
        assert "The photographer rejected it." in plan.examples
        base = ev.prompt_key(plan.profile, plan.rigor)
        assert plan.key.startswith(base + ":L") and plan.key != base
        lotto = [ev.Candidate(1, 1, "", "")]
        prompt = ev.build_prompt(lotto, plan.profile, plan.rigor, plan.examples)
        assert plan.examples in prompt
        assert prompt.endswith(ev.build_prompt(lotto, plan.profile, plan.rigor)[-200:])
        # max_examples e max_chars da config.toml
        cfg.learning.max_examples = 0
        assert ev.plan_evaluation(conn, sid, cfg, "anthropic", "claude-haiku-5-5").key == base
        cfg.learning.max_examples, cfg.learning.max_chars = 8, 50
        assert ev.plan_evaluation(conn, sid, cfg, "anthropic", "claude-haiku-5-5").key == base
    finally:
        conn.close()
        cfg.learning.max_examples, cfg.learning.max_chars = 8, 1500


def test_valutazione_invia_gli_esempi_e_non_mescola_la_cache(sessione):
    app, client, sid, _ = sessione
    valuta(app, client, sid)
    trasporto: TrasportoAnthropic = app.state.provider_transport
    chiamate_base = len(trasporto.chiamate)
    assert chiamate_base >= 1
    g = gruppo_multiplo(client, sid)
    decidi(client, sid, {"photo_id": g["ai_pick"], "group_id": g["id"], "choice": "reject"})

    # apprendimento attivo: nuova chiave, le foto si rivalutano con gli esempi nel prompt
    valuta(app, client, sid)
    nuove = trasporto.chiamate[chiamate_base:]
    assert nuove
    testo = next(c["text"] for c in nuove[0]["body"]["messages"][0]["content"] if "text" in c)
    assert "Past corrections by this photographer" in testo
    assert "The photographer rejected it." in testo

    # disattivato: torna la chiave di base e valgono i risultati di base già in cache
    base = righe("SELECT DISTINCT prompt_version FROM ai_results ORDER BY id")[0][0]
    r = client.put("/api/learning", json={"enabled": False, "confirm": True})
    assert r.status_code == 200 and r.json()["corrections"] == 0
    n = len(trasporto.chiamate)
    valuta(app, client, sid)
    assert len(trasporto.chiamate) == n  # nessuna richiesta: cache di base
    chiave = righe("SELECT eval_prompt FROM sessions WHERE id = ?", sid)[0][0]
    assert chiave == base and ":L" not in chiave


# ---------- criterio 2: disattivare riporta il prompt allo stato base ----------


def test_criterio_2_disattivare_riporta_il_prompt_allo_stato_base(sessione):
    app, client, sid, _ = sessione
    valuta(app, client, sid)
    conn = db.connect()
    try:
        prima = ev.plan_evaluation(conn, sid, app.state.config, "anthropic", "claude-haiku-5-5")
    finally:
        conn.close()
    g = gruppo_multiplo(client, sid)
    decidi(client, sid, {"photo_id": g["ai_pick"], "group_id": g["id"], "choice": "reject"})
    s = client.get("/api/learning").json()
    assert s == {"enabled": True, "corrections": 1, "max_examples": 8, "max_chars": 1500}

    # senza conferma non si disattiva (lo storico verrebbe cancellato)
    r = client.put("/api/learning", json={"enabled": False})
    assert r.status_code == 422 and client.get("/api/learning").json()["corrections"] == 1
    r = client.put("/api/learning", json={"enabled": False, "confirm": True})
    assert r.status_code == 200 and r.json()["enabled"] is False
    assert righe("SELECT COUNT(*) FROM corrections")[0][0] == 0  # storico cancellato
    assert righe("SELECT COUNT(*) FROM decisions WHERE source = 'user'")[0][0] == 1  # decisioni ok
    assert cfgmod.load_config().learning.enabled is False  # scritto in config.toml

    conn = db.connect()
    try:
        dopo = ev.plan_evaluation(conn, sid, app.state.config, "anthropic", "claude-haiku-5-5")
    finally:
        conn.close()
    lotto = [ev.Candidate(1, 1, "", ""), ev.Candidate(2, 2, "", "")]
    assert dopo.examples == "" and dopo.key == prima.key
    assert ev.build_prompt(lotto, dopo.profile, dopo.rigor, dopo.examples) == ev.build_prompt(
        lotto, prima.profile, prima.rigor
    )
    # disattivato: le nuove decisioni non si registrano
    decidi(client, sid, {"photo_id": g["ai_pick"], "group_id": g["id"], "choice": "keep"})
    altra = next(p for p in g["photo_ids"] if p != g["ai_pick"])
    decidi(client, sid, {"photo_id": altra, "group_id": g["id"], "choice": "keep"})
    assert righe("SELECT COUNT(*) FROM corrections")[0][0] == 0
    # riattivare non richiede conferma
    assert client.put("/api/learning", json={"enabled": True}).json()["enabled"] is True


def test_criterio_2_chiave_di_base_uguale_a_prima_della_fase_10():
    """Le chiavi di `main` (Fase 9) per ogni profilo e rigore, salvate in
    tests/prompt_key_fase9.json: senza esempi la chiave non cambia."""
    attese = json.loads((Path(__file__).parent / "prompt_key_fase9.json").read_text())
    profili = {GENERIC.id: GENERIC, **load_profiles()}
    calcolate = {
        f"{pid}:{r}": ev.prompt_key(p, r, "")
        for pid, p in profili.items()
        for r in ("lenient", "standard", "strict")
    }
    assert calcolate == attese


def test_cancella_storico_senza_disattivare(sessione):
    app, client, sid, _ = sessione
    valuta(app, client, sid)
    g = gruppo_multiplo(client, sid)
    decidi(client, sid, {"photo_id": g["ai_pick"], "group_id": g["id"], "choice": "reject"})
    r = client.delete("/api/learning/history")
    assert r.status_code == 200 and r.json() == {
        "enabled": True,
        "corrections": 0,
        "max_examples": 8,
        "max_chars": 1500,
    }


def test_endpoint_apprendimento_sicuri(app_client):
    app, client = app_client
    for metodo, url, body in (
        ("get", "/api/learning", None),
        ("put", "/api/learning", {"enabled": False, "confirm": True}),
        ("delete", "/api/learning/history", None),
    ):
        kw = {"json": body} if body else {}
        assert client.request(metodo.upper(), url, headers=CROSS, **kw).status_code == 403
    assert cfgmod.load_config().learning.enabled is True
    for bad in ({"enabled": "no"}, {"enabled": 0}, {"enabled": True, "x": 1}, {}, None):
        r = client.put("/api/learning", json=bad)
        assert r.status_code == 422


# ---------- configurazione e migrazione ----------


def test_config_sezioni_nuove(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[app]\nport = 8000\n\n[provider]\nname = "gemini"\napi_key = ""\n')
    cfg = cfgmod.load_config(p)
    assert cfg.xmp.naming == "full" and cfg.learning.enabled is True
    testo = p.read_text()
    assert "[xmp]" in testo and "[learning]" in testo and 'naming = "full"' in testo
    p.write_text(testo.replace('naming = "full"', 'naming = "adobe"'))
    assert cfgmod.load_config(p).xmp.naming == "adobe"  # l'alternativa resta valida
    p.write_text(testo.replace('naming = "full"', 'naming = "sidecar"'))
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.load_config(p)


def test_migrazione_schema_9_a_10(tmp_path):
    path = tmp_path / "vecchio.db"
    db.init_db(path)
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE corrections")
    conn.execute("PRAGMA user_version = 9")
    conn.execute("INSERT INTO sessions (folder) VALUES ('/x')")
    conn.commit()
    conn.close()
    db.init_db(path)
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION >= 10
        assert conn.execute("SELECT COUNT(*) FROM corrections").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1
    finally:
        conn.close()


def test_riavvio_mantiene_il_registro(sessione, tmp_path):
    app, client, sid, _ = sessione
    valuta(app, client, sid)
    g = gruppo_multiplo(client, sid)
    decidi(client, sid, {"photo_id": g["ai_pick"], "group_id": g["id"], "choice": "reject"})
    app2 = create_app(frontend_dist=tmp_path / "assente")
    with TestClient(app2, headers=SAME) as c2:
        assert c2.get("/api/learning").json()["corrections"] == 1
