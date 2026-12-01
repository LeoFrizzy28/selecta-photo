# ruff: noqa: F811  (le fixture importate da test_fase8 si usano come parametri)
"""Correzioni dei controlli della Fase 8 (C3 e C3b).

Importanti:
- «Your pick» sostituisce la scelta dell'AI (prima si aggiungeva);
- elenco TXT e CSV riportano il nome reale del file esportato (suffisso, sottocartella);
- il tempo nelle statistiche segue l'ultima attività (prima restava quasi sempre 0);
- i temporanei `.selecta-tmp-*` rimasti da un crash si tolgono all'esportazione successiva;
- una FIFO al posto di una foto non blocca l'esportazione (O_NONBLOCK);
- senza descrittori di cartella (Windows) una cartella sostituita durante l'esportazione ferma
  tutto con 409, senza scrivere fuori.

Suggerimenti: nomi con a capo, varianti delle formule nel CSV, data di modifica delle copie,
ripiego della rinomina solo senza collegamenti fisici, «Local» con valutazione dalla cache,
niente percorsi nella risposta dell'esportazione, finestra tra controllo ed eliminazione.

Nessuna rete: fixture `niente_rete` di test_fase7.
"""

from __future__ import annotations

import csv
import errno
import io
import os
import shutil
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_fase7 import niente_rete  # noqa: E402, F401  (fixture automatica)
from test_fase8 import (  # noqa: E402, F401
    SEL,
    app_client,
    crea_cartella,
    esporta,
    foto,
    gruppi,
    importa,
    nomi,
    originale,
    righe,
    sessione,
    snapshot,
    tenute,
)

from selecta import db, export  # noqa: E402

TMP_OK = ".selecta-tmp-0123456789abcdef"


def decidi(client, sid, *items):
    r = client.put("/api/decisions", json={"session_id": sid, "decisions": list(items)})
    assert r.status_code == 200, r.text


def gruppo_multiplo(client, sid):
    g = next(g for g in gruppi(client, sid) if len(g["photo_ids"]) > 1)
    ai = g["ai_pick"] or g["recommended_photo"]
    altra = next(p for p in g["photo_ids"] if p != ai)
    return g, ai, altra


# ---------- «Your pick» sostituisce la scelta dell'AI ----------


def test_your_pick_sostituisce_la_scelta_dell_ai(sessione):
    _, client, sid, cartella = sessione
    g, ai, altra = gruppo_multiplo(client, sid)
    prima = tenute(client, sid)
    assert ai in prima
    decidi(client, sid, {"photo_id": altra, "group_id": g["id"], "choice": "keep"})
    dopo = tenute(client, sid)
    assert altra in dopo and ai not in dopo  # sostituita, non aggiunta
    assert dopo == (prima - {ai}) | {altra}
    r = esporta(client, sid).json()
    esportati = {p.name for p in (cartella / SEL).iterdir()}
    f = foto(client, sid)
    assert f[altra]["name"] in esportati and f[ai]["name"] not in esportati
    assert r["written"] == len(dopo)
    # la scelta dell'AI resta solo se l'utente la tiene a mano
    decidi(client, sid, {"photo_id": ai, "group_id": g["id"], "choice": "keep"})
    assert {ai, altra} <= tenute(client, sid)
    # uno scarto da solo non sostituisce nulla
    decidi(
        client,
        sid,
        {"photo_id": ai, "choice": "clear"},
        {"photo_id": altra, "group_id": g["id"], "choice": "reject"},
    )
    assert ai in tenute(client, sid) and altra not in tenute(client, sid)


# ---------- elenco e CSV con i nomi reali ----------


def test_elenco_e_csv_riportano_il_nome_col_suffisso(sessione):
    _, client, sid, cartella = sessione
    kept = tenute(client, sid)
    nome = nomi(client, sid, kept)[0]
    stem, ext = nome.rsplit(".", 1)
    dest = cartella / SEL
    dest.mkdir()
    (dest / nome).write_bytes(b"file dell'utente con lo stesso nome")
    r = esporta(client, sid, text_list=True, csv=True).json()
    assert r["ok"] and r["renamed"] == 1
    righe_txt = (dest / "Selecta_favorites.txt").read_text("utf-8").splitlines()
    assert f"{stem}_1.{ext}" in righe_txt and nome not in righe_txt
    testo = (dest / "Selecta_favorites.csv").read_bytes().decode("utf-8-sig")
    file_csv = {row["file"] for row in csv.DictReader(io.StringIO(testo))}
    assert f"{stem}_1.{ext}" in file_csv and nome not in file_csv
    for riga in righe_txt:  # ogni riga è un file vero della cartella
        assert (dest / riga).is_file()


def test_elenco_con_struttura_per_scena_riporta_la_sottocartella(sessione):
    _, client, sid, cartella = sessione
    r = esporta(client, sid, structure="scenes", text_list=True).json()
    assert r["ok"]
    righe_txt = (cartella / SEL / "Selecta_favorites.txt").read_text("utf-8").splitlines()
    assert len(righe_txt) == len(tenute(client, sid))
    for riga in righe_txt:
        assert riga.startswith("scene-") and (cartella / SEL / riga).is_file()


# ---------- statistiche: tempo e «Local» ----------


def test_tempo_trascorso_segue_l_ultima_attivita(sessione):
    _, client, sid, _ = sessione
    conn = db.connect()
    conn.execute(
        "UPDATE sessions SET created_at = datetime('now', '-1 hour'), "
        "updated_at = datetime('now', '-1 hour') WHERE id = ?",
        (sid,),
    )
    conn.commit()
    conn.close()
    assert client.get(f"/api/sessions/{sid}/stats").json()["elapsed_seconds"] < 60
    g, ai, _ = gruppo_multiplo(client, sid)
    decidi(client, sid, {"photo_id": ai, "group_id": g["id"], "choice": "reject"})
    assert client.get(f"/api/sessions/{sid}/stats").json()["elapsed_seconds"] >= 3500


def test_tempo_trascorso_conta_anche_l_esportazione(sessione):
    _, client, sid, _ = sessione
    conn = db.connect()
    conn.execute(
        "UPDATE sessions SET created_at = datetime('now', '-2 hours'), "
        "updated_at = datetime('now', '-2 hours') WHERE id = ?",
        (sid,),
    )
    conn.commit()
    conn.close()
    assert esporta(client, sid).status_code == 200
    assert client.get(f"/api/sessions/{sid}/stats").json()["elapsed_seconds"] >= 7100


def test_local_con_valutazione_tutta_dalla_cache(sessione):
    _, client, sid, _ = sessione
    conn = db.connect()
    conn.execute("UPDATE sessions SET eval_provider = 'ollama' WHERE id = ?", (sid,))
    conn.commit()
    conn.close()
    ai = client.get(f"/api/sessions/{sid}/stats").json()["ai"]
    assert ai["requests"] == 0 and ai["local"] is True
    conn = db.connect()
    conn.execute("UPDATE sessions SET eval_provider = 'anthropic' WHERE id = ?", (sid,))
    conn.commit()
    conn.close()
    assert client.get(f"/api/sessions/{sid}/stats").json()["ai"]["local"] is False


# ---------- temporanei rimasti da un crash ----------


def test_i_temporanei_di_un_crash_si_tolgono_al_rilancio(sessione, tmp_path):
    _, client, sid, cartella = sessione
    dest = cartella / SEL
    scena = dest / "scene-001"
    scena.mkdir(parents=True)
    (dest / TMP_OK).write_bytes(b"copia a meta")
    (scena / ".selecta-tmp-fedcba9876543210").write_bytes(b"copia a meta")
    # nomi simili ma non nostri: restano
    (dest / ".selecta-tmp-mio").write_text("utente")
    (dest / "selecta-tmp-0123456789abcdef").write_text("utente")
    fuori = tmp_path / "fuori.txt"
    fuori.write_text("intatto")
    (dest / ".selecta-tmp-aaaaaaaaaaaaaaaa").symlink_to(fuori)  # collegamento: non si tocca
    r = esporta(client, sid)
    assert r.status_code == 200, r.text
    assert not (dest / TMP_OK).exists()
    assert not (scena / ".selecta-tmp-fedcba9876543210").exists()
    assert (dest / ".selecta-tmp-mio").read_text() == "utente"
    assert (dest / "selecta-tmp-0123456789abcdef").read_text() == "utente"
    assert (dest / ".selecta-tmp-aaaaaaaaaaaaaaaa").is_symlink() and fuori.read_text() == "intatto"


def test_una_esportazione_per_cartella_alla_volta(app_client, tmp_path):
    """Due sessioni sulla stessa cartella: la pulizia non tocca i temporanei dell'altra."""
    _, client = app_client
    cartella = crea_cartella(tmp_path / "foto")
    sid = importa(client, cartella)
    with export._root_lock(os.path.realpath(cartella), sid):
        r = esporta(client, sid)
    assert r.status_code == 409 and r.json()["detail"] == {"error": "export_running"}
    with export._root_lock(os.path.realpath(cartella), sid + 1000):  # un'altra sessione
        r = esporta(client, sid)
    assert r.status_code == 409 and r.json()["detail"] == {"error": "folder_busy"}
    assert esporta(client, sid).status_code == 200


# ---------- FIFO al posto di una foto ----------


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO solo su sistemi POSIX")
def test_una_fifo_al_posto_della_foto_non_blocca(sessione, monkeypatch):
    _, client, sid, cartella = sessione
    vero = export.check_source
    scambiata = {}

    def scambia(src, root, dest_real):
        motivo = vero(src, root, dest_real)
        if motivo is None and not scambiata:  # dopo il controllo: la foto diventa una FIFO
            p = Path(src.path)
            p.rename(p.with_name(p.name + ".bak"))
            os.mkfifo(p)
            scambiata[src.photo_id] = p
        return motivo

    monkeypatch.setattr(export, "check_source", scambia)
    esito = {}
    t = threading.Thread(target=lambda: esito.setdefault("r", esporta(client, sid)), daemon=True)
    t.start()
    t.join(20)
    assert not t.is_alive(), "esportazione bloccata sulla FIFO"
    r = esito["r"].json()
    (pid,) = scambiata
    assert {"photo_id": pid, "reason": "source_changed"} in r["failed"]
    assert sid not in export.active_exports()  # la sessione non resta «in esportazione»
    # nessuna FIFO e nessun temporaneo nella destinazione
    for p in (cartella / SEL).rglob("*"):
        assert p.is_file() and not p.name.startswith(".selecta-tmp-")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO solo su sistemi POSIX")
def test_una_fifo_nella_destinazione_non_blocca(sessione):
    _, client, sid, cartella = sessione
    nome = nomi(client, sid, tenute(client, sid))[0]
    (cartella / SEL).mkdir()
    os.mkfifo(cartella / SEL / nome)
    esito = {}
    t = threading.Thread(target=lambda: esito.setdefault("r", esporta(client, sid)), daemon=True)
    t.start()
    t.join(20)
    assert not t.is_alive()
    assert esito["r"].json()["renamed"] == 1


# ---------- senza descrittori di cartella (Windows) ----------


def test_senza_dir_fd_cartella_sostituita_durante_l_esportazione(sessione, monkeypatch, tmp_path):
    _, client, sid, cartella = sessione
    monkeypatch.setattr(export, "_USE_DIR_FD", False)
    pin = {"aperti": 0, "chiusi": 0}

    def finto_pin(path):
        pin["aperti"] += 1
        return object()

    def finto_unpin(handle):
        if handle is not None:
            pin["chiusi"] += 1

    monkeypatch.setattr(export, "_pin_dir", finto_pin)
    monkeypatch.setattr(export, "_unpin_dir", finto_unpin)
    fuori = tmp_path / "altrove"
    fuori.mkdir()
    vero = export._export_one
    fatto = {}

    def scambia_poi_esporta(d, s, mode, ecfg, count, *altri):
        if not fatto:  # dopo i controlli iniziali: Selecta_selezione diventa un collegamento
            dest = cartella / SEL
            dest.rename(cartella / "spostata")
            dest.symlink_to(fuori, target_is_directory=True)
            fatto["si"] = True
        return vero(d, s, mode, ecfg, count, *altri)  # Fase 11: suffisso della coppia

    monkeypatch.setattr(export, "_export_one", scambia_poi_esporta)
    r = esporta(client, sid, text_list=True, csv=True)
    assert r.status_code == 409 and r.json()["detail"] == {"error": "destination_changed"}
    assert list(fuori.iterdir()) == []  # niente scritto fuori
    assert pin["aperti"] >= 1 and pin["aperti"] == pin["chiusi"]  # handle sempre rilasciati
    assert sid not in export.active_exports()


def test_senza_dir_fd_funziona_e_rilascia_gli_handle(sessione, monkeypatch):
    _, client, sid, cartella = sessione
    monkeypatch.setattr(export, "_USE_DIR_FD", False)
    pin = {"aperti": 0, "chiusi": 0}
    monkeypatch.setattr(
        export, "_pin_dir", lambda p: pin.__setitem__("aperti", pin["aperti"] + 1) or object()
    )
    monkeypatch.setattr(
        export,
        "_unpin_dir",
        lambda h: h is not None and pin.__setitem__("chiusi", pin["chiusi"] + 1),
    )
    prima = snapshot(cartella)
    r = esporta(client, sid, structure="scenes").json()
    assert r["ok"] and r["written"] == len(tenute(client, sid))
    assert pin["aperti"] >= 2 and pin["aperti"] == pin["chiusi"]
    assert snapshot(cartella) == prima


# ---------- nomi, CSV, date ----------


def test_nomi_con_caratteri_di_controllo_rifiutati():
    for nome in ("a\nb.jpg", "a\rb.jpg", "a\tb.jpg", "a\x7fb.jpg", "a b.jpg"):
        assert export.safe_name("/x/" + nome) is None
    assert export.safe_name("/x/Città à é.jpg") == "Città à é.jpg"


def test_a_capo_nel_nome_non_aggiunge_righe_all_elenco(sessione):
    _, client, sid, cartella = sessione
    kept = sorted(tenute(client, sid))
    f = foto(client, sid)
    vecchio = originale(cartella, f[kept[0]]["name"])
    nuovo = vecchio.with_name("riga\nfinta.jpg")
    vecchio.rename(nuovo)
    conn = db.connect()
    conn.execute("UPDATE photos SET path = ? WHERE id = ?", (str(nuovo), kept[0]))
    conn.commit()
    conn.close()
    r = esporta(client, sid, text_list=True).json()
    assert {"photo_id": kept[0], "reason": "unsafe_name"} in r["rejected"]
    righe_txt = (cartella / SEL / "Selecta_favorites.txt").read_text("utf-8").splitlines()
    assert "finta.jpg" not in righe_txt and len(righe_txt) == len(kept) - 1


@pytest.mark.parametrize(
    "valore",
    [" =1+1", "  @cmd", "＝SUM(A1)", "＋1", "－1", "＠x", "\n=1", "\t=1"],
)
def test_csv_varianti_delle_formule(valore):
    assert export.csv_cell(valore) == "'" + valore


def test_csv_testo_normale_intatto():
    for v in ("bella luce", "7.5", "", None, "a=b"):
        assert export.csv_cell(v) == ("" if v is None else v)


def test_la_copia_conserva_la_data_di_modifica(sessione):
    _, client, sid, cartella = sessione
    vecchia = 1_500_000_000_000_000_000
    for pid in tenute(client, sid):
        p = originale(cartella, foto(client, sid)[pid]["name"])
        os.utime(p, ns=(vecchia, vecchia))
    assert esporta(client, sid, mode="copy").json()["ok"]
    for p in (cartella / SEL).iterdir():
        assert p.stat().st_mtime_ns == vecchia
        assert p.stat().st_ino != originale(cartella, p.name).stat().st_ino  # è una copia


# ---------- ripiego «controlla e rinomina» ----------


def _link_name_che_fallisce(err_no):
    def link_name(self, existing, name):
        raise OSError(err_no, os.strerror(err_no))

    return link_name


def test_ripiego_della_rinomina_solo_senza_collegamenti_fisici(sessione, monkeypatch):
    _, client, sid, cartella = sessione
    with monkeypatch.context() as m:
        m.setattr(export._Dir, "link_name", _link_name_che_fallisce(errno.EIO))
        r = esporta(client, sid).json()
    assert r["ok"] is False and r["written"] == 0
    assert all(x["reason"] == "write_failed" for x in r["failed"])
    assert [p for p in (cartella / SEL).iterdir()] == []  # né file né temporanei
    shutil.rmtree(cartella / SEL)
    with monkeypatch.context() as m:  # FAT/exFAT: EPERM → controllo + rinomina
        m.setattr(export._Dir, "link_name", _link_name_che_fallisce(errno.EPERM))
        r = esporta(client, sid).json()
    assert r["ok"] and r["written"] == len(tenute(client, sid))


# ---------- risposte ed eliminazione ----------


def test_la_risposta_dell_esportazione_non_contiene_percorsi(sessione):
    _, client, sid, cartella = sessione
    r = esporta(client, sid, text_list=True).json()
    assert "destination" not in r
    assert str(cartella) not in str(r) and str(cartella.resolve()) not in str(r)


def test_eliminazione_riserva_la_sessione(sessione):
    _, client, sid, _ = sessione
    with export.session_reserved(sid):  # eliminazione in corso: l'esportazione non parte
        r = esporta(client, sid)
        assert r.status_code == 409 and r.json()["detail"] == {"error": "export_running"}
    export._begin(sid)  # esportazione in corso: la riserva fallisce
    try:
        with pytest.raises(export.ExportError), export.session_reserved(sid):
            pass
        assert client.delete(f"/api/sessions/{sid}").status_code == 409
    finally:
        export._end(sid)
    assert client.delete(f"/api/sessions/{sid}").status_code == 200
    assert righe("SELECT 1 FROM sessions WHERE id = ?", sid) == []
