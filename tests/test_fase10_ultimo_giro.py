"""Test dell'ultimo giro della Fase 10 (dopo C3 e C4).

S5: 409 `folder_busy` quando la cartella è occupata da un'altra sessione (stessa cartella o
annidata). S7/S8: conteggi dell'anteprima e dell'esito degli XMP (da scrivere, aggiornati,
saltati perché di un altro programma, saltati per sicurezza, errori). S9: originali e copie
tutti riscritti da un altro programma dopo la scrittura (il caso della C4).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_fase8 import SEL, crea_cartella, esporta, importa, tenute  # noqa: E402
from test_fase10 import (  # noqa: E402
    DARKTABLE_XMP,
    app_client,
    decidi,
    gruppo_multiplo,
    path_foto,
    scrivi_xmp,
    sessione,
    sidecar,
    valuta,
)

from selecta import db, export, xmp  # noqa: E402

# Le fixture importate si usano come parametri dei test (pytest le trova per nome).
_FIXTURE = (app_client, sessione)


def anteprima(client, sid) -> dict:
    r = client.get(f"/api/sessions/{sid}/xmp/preview")
    assert r.status_code == 200, r.text
    return r.json()


def riscrivi_tutti(cartella: Path) -> int:
    """Come darktable dopo l'importazione: ogni sidecar diventa «di un altro programma»."""
    xmps = sorted(cartella.rglob("*.xmp"))
    for p in xmps:
        p.write_bytes(DARKTABLE_XMP)
    return len(xmps)


# ---------- S5: cartella occupata da un'altra sessione ----------


def radice(sid: int) -> str:
    conn = db.connect()
    try:
        return export._root_real(export._session_folder(conn, sid))
    finally:
        conn.close()


@pytest.mark.parametrize("annidata", [False, True])
def test_s5_folder_busy_per_un_altra_sessione(app_client, tmp_path, annidata):
    _, client = app_client
    cartella = crea_cartella(tmp_path / "foto")
    a = importa(client, cartella)
    b = importa(client, cartella / "sotto" if annidata else cartella)
    for chi_blocca, altra in ((a, b), (b, a)):
        with export._root_lock(radice(chi_blocca), chi_blocca):
            for url in (f"/api/sessions/{altra}/xmp", f"/api/sessions/{altra}/export"):
                r = client.post(url, json={} if url.endswith("export") else None)
                assert r.status_code == 409, (url, r.text)
                assert r.json() == {"detail": {"error": "folder_busy"}}  # nessun percorso
                assert str(tmp_path) not in r.text
    assert not list(cartella.rglob("*.xmp"))


def test_s5_stessa_sessione_resta_export_running(sessione):
    _, client, sid, _ = sessione
    with export._root_lock(radice(sid), sid):
        r = esporta(client, sid)
    assert r.status_code == 409 and r.json()["detail"] == {"error": "export_running"}
    export._begin(sid)  # esportazione della stessa sessione in corso: XMP rifiutati
    try:
        r = client.post(f"/api/sessions/{sid}/xmp")
        assert r.status_code == 409 and r.json()["detail"] == {"error": "export_running"}
    finally:
        export._end(sid)


def test_s5_testo_dedicato_nel_file_di_costanti():
    testi = (Path(__file__).parents[1] / "frontend" / "src" / "texts.ts").read_text()
    assert "Another session is working on this folder. Try again in a moment." in testi
    assert testi.count("folder_busy: FOLDER_BUSY") == 2  # esportazione e XMP


# ---------- S7 e S8: anteprima ed esito ----------


def test_s7_s8_conteggi_distinti(sessione):
    app, client, sid, cartella = sessione
    valuta(app, client, sid)
    p = anteprima(client, sid)
    assert (p["total"], p["created"], p["updated"], p["unchanged"]) == (6, 6, 0, 0)
    assert (p["skipped_foreign"], p["skipped_other"], p["errors"]) == (0, 0, 0)
    out = scrivi_xmp(client, sid)
    assert (out["total"], out["created"], out["updated"], out["errors"]) == (6, 6, 0, 0)
    assert out["ok"]
    # tutto aggiornato: niente da scrivere, nessun salto
    p = anteprima(client, sid)
    assert (p["total"], p["unchanged"], p["skipped"]) == (0, 6, 0)
    # una foto riscritta da un altro programma: 5 aggiornati, 1 saltato (non «tutto aggiornato»)
    sidecar(cartella / "DSC_0001.JPG").write_bytes(DARKTABLE_XMP)
    p = anteprima(client, sid)
    assert (p["total"], p["unchanged"], p["skipped_foreign"], p["skipped_other"]) == (0, 5, 1, 0)
    # scrittura senza niente da scrivere: 200 con l'esito, nessun file toccato
    prima = {q: q.stat().st_mtime_ns for q in cartella.rglob("*.xmp")}
    out = scrivi_xmp(client, sid)
    assert (out["total"], out["unchanged"], out["skipped_foreign"], out["errors"]) == (0, 5, 1, 0)
    assert {q: q.stat().st_mtime_ns for q in cartella.rglob("*.xmp")} == prima


def test_s7_aggiornati_e_errori(sessione, monkeypatch):
    app, client, sid, cartella = sessione
    valuta(app, client, sid)
    scrivi_xmp(client, sid)
    g = gruppo_multiplo(client, sid)
    decidi(client, sid, {"photo_id": g["ai_pick"], "group_id": g["id"], "choice": "reject"})
    p = anteprima(client, sid)
    assert p["total"] >= 1 and p["updated"] == p["total"] and p["created"] == 0
    # un errore di scrittura si conta come errore, non come salto per sicurezza
    monkeypatch.setattr(xmp._Session, "_write", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    out = scrivi_xmp(client, sid)
    assert out["errors"] == p["total"] and out["total"] == 0 and not out["ok"]
    assert out["skipped_other"] == 0 and out["skipped_foreign"] == 0


def test_s7_altri_salti_separati(sessione):
    app, client, sid, cartella = sessione
    valuta(app, client, sid)
    fuori = cartella.parent / "altrove.xmp"
    fuori.write_bytes(b"")
    os.symlink(fuori, sidecar(cartella / "DSC_0003.JPG"))
    p = anteprima(client, sid)
    assert (p["skipped_other"], p["skipped_foreign"], p["errors"]) == (1, 0, 0)
    assert p["skipped"] == 1


# ---------- S9: originali e copie riscritti da un altro programma ----------


@pytest.mark.parametrize("structure", ["single", "scenes"])
@pytest.mark.parametrize("mode", ["copy", "hardlink"])
def test_s9_tutti_riscritti_da_un_altro_programma(sessione, structure, mode):
    """Caso della C4: XMP scritti accanto a originali e copie, poi tutti riscritti da darktable.
    L'anteprima deve contarli tutti come «di un altro programma»."""
    app, client, sid, cartella = sessione
    valuta(app, client, sid)
    assert esporta(client, sid, mode=mode, structure=structure).status_code == 200
    out = scrivi_xmp(client, sid)
    tenute_ora = len(tenute(client, sid))
    assert (out["originals"], out["copies"]) == (6, tenute_ora)
    n = riscrivi_tutti(cartella)
    assert n == 6 + tenute_ora
    assert len(list((cartella / SEL).rglob("*.xmp"))) == tenute_ora
    p = anteprima(client, sid)
    assert p["skipped_foreign"] == n and p["skipped"] == n
    assert (p["total"], p["unchanged"], p["skipped_other"]) == (0, 0, 0)


def test_s9_una_decisione_cambiata_dopo_l_esportazione(sessione):
    """Perché la C4 ha visto 48 e non 49: le copie in Selecta_selezione contano solo per le foto
    ancora tenute. Se dopo l'esportazione la scelta dell'AI di una scena diventa «dropped»
    (Keep su un'altra foto, modello della Fase 8), la sua copia non è più un obiettivo e il suo
    XMP non si conta né si tocca; la nuova foto tenuta non ha ancora una copia."""
    app, client, sid, cartella = sessione
    valuta(app, client, sid)
    assert esporta(client, sid, mode="copy").status_code == 200
    scrivi_xmp(client, sid)
    n = riscrivi_tutti(cartella)
    g = gruppo_multiplo(client, sid)
    altra = next(p for p in g["photo_ids"] if p != g["ai_pick"])
    decidi(client, sid, {"photo_id": altra, "group_id": g["id"], "choice": "keep"})
    assert g["ai_pick"] not in tenute(client, sid)
    p = anteprima(client, sid)
    assert p["skipped_foreign"] == n - 1  # 6 originali + (copie − 1)
    copia = cartella / SEL / Path(path_foto(sid)[g["ai_pick"]]).name
    assert sidecar(copia).read_bytes() == DARKTABLE_XMP  # non toccato
