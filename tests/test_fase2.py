"""Test della Fase 2: CSRF, importazione di cartelle di JPEG, EXIF, anteprime in cache."""

import hashlib
import os
import resource
import sqlite3
import stat
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from selecta import config as cfgmod
from selecta import db
from selecta.app import create_app
from selecta.imaging import UnreadableImage, create_preview, read_meta_from_file

# Origine valida: la porta predefinita del server (config.toml creato al primo avvio).
ORIGIN_OK = f"http://127.0.0.1:{cfgmod.DEFAULT_PORT}"


# ---------- Strumenti per i test ----------


def crea_jpeg(path: Path, size=(1600, 1200), colore=(120, 160, 200), exif=None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, colore)
    kwargs = {"exif": exif} if exif is not None else {}
    img.save(path, "JPEG", quality=85, **kwargs)
    return path


def exif_completo(orientamento: int | None = None) -> Image.Exif:
    ex = Image.Exif()
    ex[0x010F] = "Canon"  # Make
    ex[0x0110] = "Canon EOS R6"  # Model
    ex[0x0132] = "2024:05:01 10:20:30"
    if orientamento:
        ex[0x0112] = orientamento
    ifd = ex.get_ifd(0x8769)
    ifd[0x9003] = "2024:05:01 10:20:30"  # DateTimeOriginal
    ifd[0x829A] = (1, 500)  # ExposureTime
    ifd[0x829D] = (28, 10)  # FNumber
    ifd[0x8827] = 400  # ISO
    ifd[0xA434] = "RF70-200mm F2.8 L IS USM"  # LensModel
    return ex


@pytest.fixture
def client():
    with TestClient(create_app()) as c:
        yield c


def crea_sessione(client, cartella, **extra):
    return client.post(
        "/api/sessions",
        json={"folder": str(cartella), **extra},
        headers={"Origin": ORIGIN_OK},
    )


def attendi(client, sid, timeout=60):
    fine = time.time() + timeout
    while time.time() < fine:
        r = client.get(f"/api/sessions/{sid}/progress")
        assert r.status_code == 200
        if r.json()["status"] not in ("processing", "new"):
            return r.json()
        time.sleep(0.05)
    raise AssertionError("importazione non terminata")


def righe(sql, *args):
    conn = db.connect()
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def impronta_cartella(cartella: Path) -> dict:
    out = {}
    for p in sorted(cartella.rglob("*")):
        if p.is_file():
            out[str(p)] = (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
    return out


# ---------- CSRF ----------


def test_origin_falsa_403_e_nessuna_sessione(client, tmp_path):
    crea_jpeg(tmp_path / "foto" / "a.jpg")
    r = client.post(
        "/api/sessions",
        json={"folder": str(tmp_path / "foto")},
        headers={"Origin": "https://evil.example"},
    )
    assert r.status_code == 403
    assert righe("SELECT COUNT(*) FROM sessions")[0][0] == 0


@pytest.mark.parametrize("valore", ["cross-site", "same-site"])
def test_sec_fetch_site_non_same_origin_403(client, tmp_path, valore):
    crea_jpeg(tmp_path / "foto" / "a.jpg")
    r = client.post(
        "/api/sessions",
        json={"folder": str(tmp_path / "foto")},
        headers={"Sec-Fetch-Site": valore},
    )
    assert r.status_code == 403
    assert righe("SELECT COUNT(*) FROM sessions")[0][0] == 0


def test_sec_fetch_site_decide_anche_con_origin_valida(client, tmp_path):
    crea_jpeg(tmp_path / "foto" / "a.jpg")
    r = client.post(
        "/api/sessions",
        json={"folder": str(tmp_path / "foto")},
        headers={"Sec-Fetch-Site": "cross-site", "Origin": ORIGIN_OK},
    )
    assert r.status_code == 403


def test_403_prima_della_validazione_del_corpo(client):
    r = client.post("/api/sessions", json={}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_origin_porta_sbagliata_403(client, tmp_path):
    r = client.post(
        "/api/sessions",
        json={"folder": str(tmp_path)},
        headers={"Origin": "http://127.0.0.1:9999"},
    )
    assert r.status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": ORIGIN_OK},
        # Fase 12: Origin e Host devono coincidere (pagina aperta su localhost).
        {
            "Origin": f"http://localhost:{cfgmod.DEFAULT_PORT}",
            "Host": f"localhost:{cfgmod.DEFAULT_PORT}",
        },
        {"Sec-Fetch-Site": "same-origin"},
        {"Sec-Fetch-Site": "none"},
        {},  # client non-browser (curl, script): nessuna delle due intestazioni
    ],
)
def test_origine_valida_funziona(client, tmp_path, headers):
    crea_jpeg(tmp_path / "foto" / "a.jpg")
    r = client.post("/api/sessions", json={"folder": str(tmp_path / "foto")}, headers=headers)
    assert r.status_code == 201


def test_progress_protetto_e_health_libero(client):
    assert client.get("/api/health", headers={"Origin": "https://evil.example"}).status_code == 200
    r = client.get("/api/sessions/1/progress", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


# ---------- Percorsi anomali: 4xx puliti, mai 500 ----------


@pytest.mark.parametrize(
    "folder",
    [
        "/tmp/abc\x00def",
        "",
        "relativo/senza/radice",
        "/percorso/che/non/esiste/affatto",
        "/" + "a" * 5000,
        "/" + "/".join(["a" * 200] * 30),
        "\x00",
    ],
)
def test_percorsi_anomali_4xx(client, folder):
    r = client.post("/api/sessions", json={"folder": folder}, headers={"Origin": ORIGIN_OK})
    assert 400 <= r.status_code < 500
    assert righe("SELECT COUNT(*) FROM sessions")[0][0] == 0


def test_surrogato_isolato_nel_json_4xx(client):
    # JSON valido con escape \ud800 (surrogato isolato): non codificabile in UTF-8.
    r = client.post(
        "/api/sessions",
        content=b'{"folder": "/tmp/\\ud800isolato"}',
        headers={"Origin": ORIGIN_OK, "Content-Type": "application/json"},
    )
    assert 400 <= r.status_code < 500
    assert righe("SELECT COUNT(*) FROM sessions")[0][0] == 0


def test_percorso_e_un_file_non_una_cartella(client, tmp_path):
    f = crea_jpeg(tmp_path / "a.jpg")
    assert crea_sessione(client, f).status_code == 400


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="permessi POSIX, non root")
def test_cartella_non_leggibile(client, tmp_path):
    chiusa = tmp_path / "chiusa"
    chiusa.mkdir()
    chiusa.chmod(0)
    try:
        assert crea_sessione(client, chiusa).status_code == 400
    finally:
        chiusa.chmod(0o700)


@pytest.mark.parametrize("extra", [{"genre": "sconosciuto"}, {"strictness": "x"}, {"folder": 5}])
def test_corpo_non_valido_422(client, tmp_path, extra):
    corpo = {"folder": str(tmp_path), **extra}
    r = client.post("/api/sessions", json=corpo, headers={"Origin": ORIGIN_OK})
    assert r.status_code == 422


def test_progress_sessione_inesistente_404(client):
    assert client.get("/api/sessions/999/progress").status_code == 404


# ---------- Importazione, EXIF, anteprime ----------


def test_importa_cartella_con_exif_e_anteprime(client, tmp_path):
    cartella = tmp_path / "Uscita Aeroporto è Città"  # spazi e accenti
    crea_jpeg(cartella / "uno.jpg", size=(3000, 2000), exif=exif_completo())
    crea_jpeg(cartella / "due.JPEG", size=(800, 600))
    (cartella / "note.txt").write_text("non è una foto")
    r = crea_sessione(client, cartella, genre="aviation", strictness="strict")
    assert r.status_code == 201
    sid = r.json()["id"]
    fin = attendi(client, sid)
    assert fin["status"] == "done"
    assert (fin["total"], fin["processed"], fin["skipped"]) == (2, 2, 0)

    foto = {Path(f["path"]).name: f for f in righe("SELECT * FROM photos")}
    uno = foto["uno.jpg"]
    assert uno["camera"] == "Canon EOS R6"
    assert uno["lens"] == "RF70-200mm F2.8 L IS USM"
    assert uno["taken_at"] == "2024-05-01T10:20:30"
    assert uno["shutter"] == "1/500"
    assert uno["aperture"] == "f/2.8"
    assert uno["iso"] == 400
    due = foto["due.JPEG"]
    assert due["camera"] is None and due["iso"] is None  # senza EXIF: campi vuoti, nessun errore

    with Image.open(cfgmod.data_dir() / uno["preview_path"]) as prev:
        assert prev.format == "JPEG" and max(prev.size) == 1024
        assert prev.size == (1024, 683)
    with Image.open(cfgmod.data_dir() / due["preview_path"]) as prev:
        assert prev.size == (800, 600)  # già piccola: non viene ingrandita

    sess = righe("SELECT genre, strictness FROM sessions WHERE id = ?", sid)[0]
    assert (sess["genre"], sess["strictness"]) == ("aviation", "strict")


@pytest.mark.parametrize(
    "orientamento,atteso", [(1, (1024, 683)), (6, (683, 1024)), (8, (683, 1024))]
)
def test_orientamento_exif_rispettato(tmp_path, orientamento, atteso):
    src = crea_jpeg(tmp_path / "o.jpg", size=(3000, 2000), exif=exif_completo(orientamento))
    dest = tmp_path / "prev" / "o.jpg"
    create_preview(src, dest, 1024)
    with Image.open(dest) as prev:
        assert prev.size == atteso
        assert "exif" not in prev.info  # niente EXIF/GPS nelle anteprime


def test_orientamento_sposta_i_pixel(tmp_path):
    # Immagine 200x100: metà sinistra rossa, destra blu; orientamento 6 = ruota 90° orari.
    img = Image.new("RGB", (200, 100), (255, 0, 0))
    img.paste((0, 0, 255), (100, 0, 200, 100))
    ex = Image.Exif()
    ex[0x0112] = 6
    src = tmp_path / "r.jpg"
    img.save(src, "JPEG", quality=95, exif=ex)
    dest = tmp_path / "p.jpg"
    create_preview(src, dest, 1024)
    with Image.open(dest) as prev:
        assert prev.size == (100, 200)
        alto, basso = prev.getpixel((50, 20)), prev.getpixel((50, 180))
    assert alto[0] > 200 and alto[2] < 60  # la parte rossa va in alto
    assert basso[2] > 200 and basso[0] < 60


def test_file_corrotti_saltati_e_segnalati(client, tmp_path):
    cartella = tmp_path / "foto"
    crea_jpeg(cartella / "a.jpg")
    crea_jpeg(cartella / "z.jpg")
    (cartella / "finto.jpg").write_bytes(b"questo non e' un jpeg")
    (cartella / "vuoto.jpg").write_bytes(b"")
    buono = (cartella / "a.jpg").read_bytes()
    (cartella / "troncato.jpg").write_bytes(buono[: len(buono) // 2])
    sid = crea_sessione(client, cartella).json()["id"]
    fin = attendi(client, sid)
    assert fin["status"] == "done"  # la sessione non si ferma
    assert (fin["total"], fin["processed"], fin["skipped"]) == (5, 2, 3)
    assert {e["path"] for e in fin["errors"]} == {"finto.jpg", "vuoto.jpg", "troncato.jpg"}
    assert all(e["reason"] for e in fin["errors"])
    assert {Path(f["path"]).name for f in righe("SELECT path FROM photos")} == {"a.jpg", "z.jpg"}


def test_immagine_non_jpeg_con_estensione_jpg_saltata(client, tmp_path):
    cartella = tmp_path / "foto"
    cartella.mkdir()
    Image.new("RGB", (50, 50)).save(cartella / "png_finto.jpg", "PNG")
    fin = attendi(client, crea_sessione(client, cartella).json()["id"])
    assert (fin["processed"], fin["skipped"]) == (0, 1)


def test_selecta_selection_sempre_esclusa(client, tmp_path):
    cartella = tmp_path / "foto"
    crea_jpeg(cartella / "a.jpg")
    crea_jpeg(cartella / "Selecta_selection" / "copia.jpg")
    crea_jpeg(cartella / "sotto" / "b.jpg")
    crea_jpeg(cartella / "sotto" / "selecta_selection" / "altra.jpg")  # anche annidata
    fin = attendi(client, crea_sessione(client, cartella).json()["id"])
    assert {Path(f["path"]).name for f in righe("SELECT path FROM photos")} == {"a.jpg", "b.jpg"}
    assert fin["total"] == 2
    # Anche con la scansione non ricorsiva la cartella resta fuori.
    fin = attendi(client, crea_sessione(client, cartella, recursive=False).json()["id"])
    assert fin["total"] == 1


def test_sottocartelle_opzionali(client, tmp_path):
    cartella = tmp_path / "foto"
    crea_jpeg(cartella / "a.jpg")
    crea_jpeg(cartella / "giorno 2" / "b.jpg")
    assert attendi(client, crea_sessione(client, cartella).json()["id"])["total"] == 2
    senza = attendi(client, crea_sessione(client, cartella, recursive=False).json()["id"])
    assert senza["total"] == 1


def test_cartella_vuota(client, tmp_path):
    fin = attendi(client, crea_sessione(client, tmp_path).json()["id"])
    assert (fin["status"], fin["total"]) == ("done", 0)


# ---------- Originali intatti ----------


def test_originali_mai_modificati(client, tmp_path):
    cartella = tmp_path / "foto"
    crea_jpeg(cartella / "a.jpg", exif=exif_completo(6))
    crea_jpeg(cartella / "sub" / "b.jpg")
    (cartella / "rotto.jpg").write_bytes(b"xx")
    prima = impronta_cartella(cartella)
    elenco_prima = sorted(str(p) for p in cartella.rglob("*"))
    fin = attendi(client, crea_sessione(client, cartella).json()["id"])
    assert fin["processed"] == 2
    assert impronta_cartella(cartella) == prima  # contenuto e data di modifica identici
    assert sorted(str(p) for p in cartella.rglob("*")) == elenco_prima  # nessun file nuovo


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="permessi POSIX, non root")
def test_funziona_con_originali_e_cartella_in_sola_lettura(client, tmp_path):
    cartella = tmp_path / "foto"
    for nome in ("a.jpg", "b.jpg"):
        crea_jpeg(cartella / nome).chmod(0o444)
    cartella.chmod(0o555)
    try:
        fin = attendi(client, crea_sessione(client, cartella).json()["id"])
        assert (fin["status"], fin["processed"], fin["skipped"]) == ("done", 2, 0)
    finally:
        cartella.chmod(0o755)


# ---------- Cache: anteprime non rifatte ----------


def test_anteprime_in_cache_non_rifatte(client, tmp_path, monkeypatch):
    cartella = tmp_path / "foto"
    for i in range(4):
        crea_jpeg(cartella / f"{i}.jpg")
    attendi(client, crea_sessione(client, cartella).json()["id"])
    anteprime = {
        p: p.stat().st_mtime_ns for p in (cfgmod.data_dir() / "cache" / "previews").rglob("*.jpg")
    }
    assert len(anteprime) == 4

    # "Riavvio": nuova app, stessa cartella dati, stessa cartella di foto.
    from selecta import importer

    chiamate = []
    originale = importer.create_preview
    monkeypatch.setattr(
        importer, "create_preview", lambda *a, **k: chiamate.append(a) or originale(*a, **k)
    )
    with TestClient(create_app()) as c2:
        fin = attendi(c2, crea_sessione(c2, cartella).json()["id"])
    assert (fin["processed"], fin["skipped"]) == (4, 0)
    assert chiamate == []  # nessuna anteprima rifatta
    dopo = {
        p: p.stat().st_mtime_ns for p in (cfgmod.data_dir() / "cache" / "previews").rglob("*.jpg")
    }
    assert dopo == anteprime  # file in cache intatti
    foto = righe("SELECT preview_path FROM photos WHERE session_id = 2")
    assert len(foto) == 4 and all((cfgmod.data_dir() / f[0]).is_file() for f in foto)


def test_anteprima_rifatta_se_l_originale_cambia(client, tmp_path):
    cartella = tmp_path / "foto"
    crea_jpeg(cartella / "a.jpg", size=(2000, 1000))
    attendi(client, crea_sessione(client, cartella).json()["id"])
    crea_jpeg(cartella / "a.jpg", size=(1000, 2000))  # file sostituito
    attendi(client, crea_sessione(client, cartella).json()["id"])
    with Image.open(
        cfgmod.data_dir() / righe("SELECT preview_path FROM photos WHERE session_id=2")[0][0]
    ) as p:
        assert p.size == (512, 1024)


def test_sessioni_interrotte_segnate_all_avvio(tmp_path):
    db.init_db()
    conn = db.connect()
    conn.execute("INSERT INTO sessions (folder, status) VALUES ('/x', 'processing')")
    conn.commit()
    conn.close()
    with TestClient(create_app()) as c:
        assert c.get("/api/sessions/1/progress").json()["status"] == "interrupted"


# ---------- Memoria costante su 300 JPEG ----------


def _rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # ru_maxrss: KB su Linux, byte su macOS (dalla Fase 12 la CI gira anche su macOS).
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024


@pytest.mark.skipif(os.name == "nt", reason="resource non disponibile")
def test_300_jpeg_memoria_costante(client, tmp_path):
    cartella = tmp_path / "foto300"
    cartella.mkdir()
    base = tmp_path / "base.jpg"
    # Immagine da 12 MP con rumore: ~ 36 MB decodificata, ~ qualche MB su disco.
    import random

    random.seed(1)
    img = Image.effect_noise((4000, 3000), 40).convert("RGB")
    img.save(base, "JPEG", quality=80, exif=exif_completo())
    img.close()
    dati = base.read_bytes()
    base.unlink()
    for i in range(300):
        (cartella / f"IMG_{i:04d}.jpg").write_bytes(dati)

    # Riscalda (import di Pillow, primo job) per misurare solo la crescita durante i 300 file.
    warm = tmp_path / "warm"
    crea_jpeg(warm / "w.jpg", size=(4000, 3000))
    attendi(client, crea_sessione(client, warm).json()["id"])
    prima = _rss_mb()
    inizio = time.time()
    fin = attendi(client, crea_sessione(client, cartella).json()["id"], timeout=300)
    durata = time.time() - inizio
    crescita = _rss_mb() - prima
    assert (fin["status"], fin["processed"], fin["skipped"]) == ("done", 300, 0)
    assert len(righe("SELECT id FROM photos")) == 301
    # Tutte e 300 le immagini in memoria sarebbero ~ 10 GB: la soglia lascia ampio margine
    # ma fallirebbe se le immagini si accumulassero.
    assert crescita < 200, f"crescita RSS {crescita:.0f} MB in {durata:.0f}s"


# ---------- Moduli ----------


def test_read_meta_da_file_non_jpeg(tmp_path):
    f = tmp_path / "x.jpg"
    f.write_bytes(b"niente")
    with pytest.raises(UnreadableImage):
        read_meta_from_file(f)


def test_database_v1_viene_migrato(tmp_path):
    # Un database creato dalla Fase 1 (senza colonne di avanzamento) viene aggiornato.
    p = cfgmod.db_path()
    conn = sqlite3.connect(p)
    conn.executescript(
        "CREATE TABLE sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, folder TEXT NOT NULL,"
        " genre TEXT NOT NULL DEFAULT '', strictness TEXT NOT NULL DEFAULT 'normal',"
        " status TEXT NOT NULL DEFAULT 'new', created_at TEXT NOT NULL DEFAULT (datetime('now')),"
        " updated_at TEXT NOT NULL DEFAULT (datetime('now')));"
        "INSERT INTO sessions (folder) VALUES ('/vecchia'); PRAGMA user_version = 1;"
    )
    conn.commit()
    conn.close()
    db.init_db()
    riga = righe("SELECT folder, total, processed, skipped, recursive FROM sessions")[0]
    assert tuple(riga) == ("/vecchia", 0, 0, 0, 1)
    assert righe("PRAGMA user_version")[0][0] == db.SCHEMA_VERSION


def test_nessun_permesso_di_scrittura_richiesto_sugli_originali(tmp_path):
    # Controllo diretto: create_preview funziona su un file senza alcun permesso di scrittura.
    src = crea_jpeg(tmp_path / "s.jpg")
    src.chmod(stat.S_IRUSR)
    create_preview(src, tmp_path / "p" / "s.jpg", 1024)
    assert src.stat().st_mode & 0o222 == 0
