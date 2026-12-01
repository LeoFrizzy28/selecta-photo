"""Test della Fase 11: RAW (anteprime incorporate, ripiego half_size, isolamento nel processo
figlio, metadati), coppie RAW+JPEG, esportazione, XMP e database.

Nessuna richiesta di rete. I RAW sono piccoli DNG creati al volo (`raw_sintetici.make_raw`):
- con **rawpy vero** (LibRaw), se installato (in CI sì: `pip install -e ".[dev,raw]"`);
- con un **rawpy simulato** (`finto_rawpy`) per i casi che LibRaw non permette di provocare a
  comando: crash e blocco del figlio, conteggio degli sviluppi (`postprocess`).
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import json
import os
import sqlite3
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, JpegImagePlugin

sys.path.insert(0, str(Path(__file__).parent))
from raw_sintetici import jpeg_bytes, make_raw, noise_image  # noqa: E402
from test_fase7 import Orologio, TrasportoAnthropic, configura  # noqa: E402
from test_fase8 import (  # noqa: E402, F401
    CROSS,
    HUGE,
    SAME,
    SEL,
    esporta,
    gruppi,
    niente_rete,  # fixture automatica: niente connessioni verso l'esterno
    righe,
    tenute,
)

from selecta import config as cfgmod  # noqa: E402
from selecta import db, raw, scanner  # noqa: E402
from selecta.app import create_app  # noqa: E402
from selecta.config import RawConfig  # noqa: E402

HAS_RAWPY = importlib.util.find_spec("rawpy") is not None
# In CI (SELECTA_REQUIRE_RAWPY=1) i test con rawpy vero non si saltano mai: senza rawpy falliscono.
con_rawpy = pytest.mark.skipif(
    not HAS_RAWPY and not os.environ.get("SELECTA_REQUIRE_RAWPY"),
    reason="rawpy non installato (extra [raw])",
)


def test_rawpy_presente_se_richiesto():
    if os.environ.get("SELECTA_REQUIRE_RAWPY"):
        assert HAS_RAWPY, "la CI deve installare l'extra [raw]"


XMP_ATTR = "{http://ns.adobe.com/xap/1.0/}"
NS = {"rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#"}


# ---------- aiuti ----------


@pytest.fixture(autouse=True)
def figlio_pulito():
    """Ogni test parte e finisce senza processo figlio e con il modulo RAW predefinito."""
    raw.shutdown_worker()
    yield
    raw.shutdown_worker()
    raw.RAW_MODULE = "rawpy"


@pytest.fixture
def finto(monkeypatch, tmp_path):
    """rawpy simulato nel figlio; restituisce il registro delle chiamate a `postprocess`."""
    log = tmp_path / "finto_rawpy.log"
    monkeypatch.setenv("FINTO_RAWPY_LOG", str(log))
    monkeypatch.setattr(raw, "RAW_MODULE", "finto_rawpy")
    return log


def chiamate(log: Path) -> list[dict]:
    if not log.exists():
        return []
    return [json.loads(x) for x in log.read_text().splitlines()]


def avvia(tmp_path, **raw_cfg):
    configura()
    cfg = cfgmod.load_config()
    for k, v in raw_cfg.items():
        setattr(cfg.raw, k, v)
    cfgmod.save_config(cfg)
    return create_app(frontend_dist=tmp_path / "dist-assente")


@pytest.fixture
def app_client(tmp_path):
    app = avvia(tmp_path)
    with TestClient(app, headers=SAME) as client:
        app.state.provider_transport = TrasportoAnthropic()
        orologio = Orologio()
        app.state.eval_jobs.clock = orologio
        app.state.eval_jobs.sleep = orologio.sleep
        yield app, client


def importa(client, cartella: Path, attesa: float = 60) -> int:
    r = client.post("/api/sessions", json={"folder": str(cartella)})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    fine = time.monotonic() + attesa
    while time.monotonic() < fine:
        p = client.get(f"/api/sessions/{sid}/progress").json()
        if p["status"] == "done" and p["analysis"]["status"] == "done":
            return sid
        assert p["status"] not in ("failed", "interrupted"), p
        time.sleep(0.05)
    raise AssertionError("importazione troppo lenta")


def foto(client, sid) -> dict[str, dict]:
    r = client.get(f"/api/sessions/{sid}/photos")
    assert r.status_code == 200
    return {f["name"]: f for f in r.json()}


def anteprima(client, sid, pid) -> Image.Image:
    r = client.get(f"/api/sessions/{sid}/photos/{pid}/preview")
    assert r.status_code == 200
    img = Image.open(io.BytesIO(r.content))
    img.load()
    return img


def colore_medio(img: Image.Image) -> tuple[int, int, int]:
    small = img.convert("RGB").resize((1, 1), Image.Resampling.BOX)
    return small.getpixel((0, 0))


def vicino(a, b, tol=40) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))


def impronta(cartella: Path) -> dict[str, tuple]:
    """SHA-256, mtime (ns) e dimensione di ogni RAW e JPEG fuori da Selecta_selection."""
    out = {}
    for p in sorted(cartella.rglob("*")):
        if SEL in p.relative_to(cartella).parts or not p.is_file() or p.is_symlink():
            continue
        if p.suffix.lower() == ".xmp":
            continue
        st = p.stat()
        out[str(p.relative_to(cartella))] = (
            hashlib.sha256(p.read_bytes()).hexdigest(),
            st.st_mtime_ns,
            st.st_size,
        )
    return out


def leggi_xmp(path: Path) -> dict:
    root = ET.parse(path).getroot()
    (desc,) = root.findall("rdf:RDF/rdf:Description", NS)
    return {k.removeprefix(XMP_ATTR): v for k, v in desc.attrib.items() if k.startswith(XMP_ATTR)}


ARANCIO, BLU = (200, 120, 40), (40, 90, 200)


def due_marche(d: Path) -> Path:
    """Canon (CR2) e Nikon (NEF) con anteprime incorporate di colore diverso, più un Sony
    (ARW) con l'EXIF dentro l'anteprima incorporata."""
    make_raw(
        d / "IMG_0001.CR2", make="Canon", model="EOS R6", preview=jpeg_bytes(1600, 1067, ARANCIO)
    )
    make_raw(
        d / "DSC_0002.NEF",
        make="NIKON CORPORATION",
        model="NIKON Z 6",
        preview=jpeg_bytes(1200, 800, BLU),
        date="2026:05:02 11:00:00",
        lens=None,
    )
    exif = {0x010F: "SONY", 0x0110: "ILCE-7M4", 0x9003: "2026:05:03 12:00:00", 0x8827: 800}
    make_raw(
        d / "DSC0003.arw",  # estensione minuscola
        make="SONY",
        model="ILCE-7M4",
        preview=jpeg_bytes(1024, 683, (60, 160, 60), exif=exif),
        date="2026:05:03 12:00:00",
        iso=800,
    )
    return d


# ---------- scansione e coppie ----------


def test_estensioni_raw_senza_distinzione_tra_maiuscole():
    for ext in ("CR2", "CR3", "NEF", "NRW", "ARW", "SRF", "SR2", "RAF", "ORF", "RW2", "PEF", "DNG"):
        assert raw.is_raw_name(f"a.{ext}") and raw.is_raw_name(f"a.{ext.lower()}")
        assert raw.is_raw_name(f"a.{ext.capitalize()}")
    assert not raw.is_raw_name("a.tif") and not raw.is_raw_name("a.xmp")


def test_scansione_raw_ignora_selecta_selection_e_nascosti(tmp_path):
    d = tmp_path / "f"
    for rel in ("a.CR2", "b.nef", "c.jpg", ".nascosto.CR2", f"{SEL}/d.CR2", "sotto/e.DNG"):
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_bytes(b"x")
    (d / "x.txt").write_bytes(b"x")
    nomi = sorted(p.name for p in scanner.scan_photos(d, True))
    assert nomi == ["a.CR2", "b.nef", "c.jpg", "e.DNG"]
    assert [p.name for p in scanner.scan_jpegs(d, True)] == ["c.jpg"]  # come prima


def test_coppie_raw_jpeg_maiuscole_e_casi_ambigui(tmp_path):
    d = tmp_path / "f"
    paths = [
        d / "IMG_1.CR2",
        d / "img_1.jpg",  # stesso nome, maiuscole diverse: coppia
        d / "IMG_2.NEF",  # RAW da solo
        d / "IMG_3.jpg",  # JPEG da solo
        d / "DUP.CR2",
        d / "DUP.DNG",  # due RAW con lo stesso nome: non si uniscono
        d / "DUP.jpg",
        d / "TWO.ARW",
        d / "TWO.jpg",
        d / "TWO.JPEG",  # due JPEG accanto a un RAW: non si uniscono
        d / "sotto" / "IMG_1.jpg",  # altra cartella: non è il compagno di IMG_1.CR2
    ]
    items = {
        i.path.name if i.path.parent == d else "sotto/" + i.path.name: i
        for i in scanner.pair_photos(paths)
    }
    assert items["IMG_1.CR2"].kind == "raw" and items["IMG_1.CR2"].companion == d / "img_1.jpg"
    assert "img_1.jpg" not in items  # il compagno non è una foto a sé
    assert items["IMG_2.NEF"].companion is None and not items["IMG_2.NEF"].unpaired
    assert items["IMG_3.jpg"].kind == "jpeg" and not items["IMG_3.jpg"].unpaired
    for n in ("DUP.CR2", "DUP.DNG", "DUP.jpg", "TWO.ARW", "TWO.jpg", "TWO.JPEG"):
        assert items[n].unpaired and items[n].companion is None, n
    assert items["sotto/IMG_1.jpg"].kind == "jpeg" and not items["sotto/IMG_1.jpg"].unpaired
    assert len(items) == 10  # 11 file, una coppia


def test_conteggio_della_stima_con_le_coppie(tmp_path):
    d = tmp_path / "f"
    for n in ("A.CR2", "a.jpg", "B.NEF", "C.jpg", "D.CR2", "D.DNG", f"{SEL}/E.CR2"):
        (d / n).parent.mkdir(parents=True, exist_ok=True)
        (d / n).write_bytes(b"x")
    lim = {"max_seconds": 10, "max_entries": 1000, "max_count": 1000}
    # A+a = 1, B = 1, C = 1, D.CR2 e D.DNG = 2 (non uniti)
    assert scanner.count_jpegs_bounded(d, True, include_raw=True, **lim) == (5, False)
    assert scanner.count_jpegs_bounded(d, True, **lim) == (2, False)  # senza rawpy: solo i JPEG


# ---------- criterio 1: anteprime corrette di più marche ----------


@con_rawpy
def test_criterio_1_raw_di_marche_diverse_producono_anteprime_corrette(app_client, tmp_path):
    """Con rawpy vero (LibRaw): Canon, Nikon e Sony, anteprime incorporate."""
    _, client = app_client
    d = due_marche(tmp_path / "raw")
    prima = impronta(d)
    sid = importa(client, d)
    f = foto(client, sid)
    assert set(f) == {"IMG_0001.CR2", "DSC_0002.NEF", "DSC0003.arw"}
    attesi = {"IMG_0001.CR2": ARANCIO, "DSC_0002.NEF": BLU, "DSC0003.arw": (60, 160, 60)}
    for nome, colore in attesi.items():
        p = f[nome]
        assert p["kind"] == "raw" and p["companion"] is None
        assert p["preview_source"] == "embedded"
        img = anteprima(client, sid, p["id"])
        assert img.format == "JPEG" and max(img.size) <= 1024
        # proporzioni dell'anteprima incorporata (3:2), non quelle del sensore di prova (4:3)
        assert abs(img.size[0] / img.size[1] - 1.5) < 0.02
        # il colore medio è quello dell'anteprima incorporata (banda chiara compresa)
        atteso = colore_medio(Image.open(io.BytesIO(jpeg_bytes(300, 200, colore))))
        assert vicino(colore_medio(img), atteso), (nome, colore_medio(img), atteso)
    # metadati: EXIF dell'anteprima incorporata, completato dall'intestazione del RAW
    assert f["IMG_0001.CR2"]["camera"] == "Canon EOS R6"
    assert f["IMG_0001.CR2"]["taken_at"] == "2026-05-01T10:20:30"
    assert f["IMG_0001.CR2"]["iso"] == 400 and f["IMG_0001.CR2"]["aperture"] == "f/2.8"
    assert f["IMG_0001.CR2"]["lens"] == "RF24-105mm F4 L IS USM"
    assert f["DSC_0002.NEF"]["camera"].upper().endswith("NIKON Z 6")  # LibRaw: «Nikon Z 6»
    assert f["DSC_0002.NEF"]["taken_at"] == "2026-05-02T11:00:00"
    assert f["DSC0003.arw"]["camera"].upper() == "SONY ILCE-7M4"
    assert f["DSC0003.arw"]["taken_at"] == "2026-05-03T12:00:00"
    assert f["DSC0003.arw"]["iso"] == 800
    assert not any(p["date_from_file"] for p in f.values())
    # LibRaw aggiunge un EXIF (marca, modello, data, ISO...) all'anteprima che estrae;
    # l'obiettivo, che lì manca, viene dall'intestazione del RAW
    fonti = dict(righe("SELECT path, meta_source FROM photos WHERE session_id = ?", sid))
    assert set(fonti.values()) == {"exif"}
    assert impronta(d) == prima  # RAW intatti (contenuto e data di modifica)


@con_rawpy
def test_ripiego_half_size_con_rawpy_vero(app_client, tmp_path):
    """Nessuna anteprima incorporata, oppure troppo piccola: sviluppo a metà risoluzione."""
    _, client = app_client
    d = tmp_path / "raw"
    make_raw(d / "senza.DNG", preview=None)
    make_raw(d / "piccola.PEF", make="PENTAX", model="K-3", preview=jpeg_bytes(320, 240))
    sid = importa(client, d)
    f = foto(client, sid)
    for nome in ("senza.DNG", "piccola.PEF"):
        assert f[nome]["preview_source"] == "developed", nome
        img = anteprima(client, sid, f[nome]["id"])
        # sensore di prova 256x192: metà risoluzione = 128x96 (mai 256x192)
        assert img.size == (128, 96), img.size


@con_rawpy
def test_raw_anomali_con_rawpy_vero_nessun_500(app_client, tmp_path):
    _, client = app_client
    d = tmp_path / "raw"
    buono = make_raw(d / "buono.CR2", preview=jpeg_bytes(1200, 800))
    dati = buono.read_bytes()
    (d / "troncato.NEF").write_bytes(dati[:300])
    (d / "vuoto.ARW").write_bytes(b"")
    (d / "falso.CR2").write_bytes(b"questo non e' un raw" * 100)
    (d / "testo.DNG").write_text("ciao")
    os.mkfifo(d / "fifo.CR2")  # mai aperta: la scansione elenca solo file regolari
    (d / "link.NEF").symlink_to(buono)  # collegamento: ignorato
    sid = importa(client, d)
    assert set(foto(client, sid)) == {"buono.CR2"}
    p = client.get(f"/api/sessions/{sid}/progress").json()
    motivi = {e["path"]: e["reason"] for e in p["errors"]}
    assert motivi == {
        "troncato.NEF": "raw_unreadable",
        "vuoto.ARW": "raw_empty",
        "falso.CR2": "raw_unreadable",
        "testo.DNG": "raw_unreadable",
    }
    assert p["skipped"] == 4 and p["processed"] == 1
    assert all(str(tmp_path) not in e["path"] for e in p["errors"])  # mai percorsi assoluti


# ---------- criterio 2: mai sviluppo a piena risoluzione senza motivo ----------


def test_criterio_2_nessuno_sviluppo_con_anteprima_incorporata_sufficiente(
    app_client, tmp_path, finto
):
    _, client = app_client
    d = tmp_path / "raw"
    make_raw(d / "a.CR2", preview=jpeg_bytes(1600, 1067))
    make_raw(d / "b.NEF", make="NIKON CORPORATION", preview=jpeg_bytes(800, 533))  # al limite
    sid = importa(client, d)
    f = foto(client, sid)
    assert {p["preview_source"] for p in f.values()} == {"embedded"}
    ops = chiamate(finto)
    assert [c["op"] for c in ops] == ["extract_thumb", "extract_thumb"]
    assert not any(c["op"] == "postprocess" for c in ops), "sviluppo senza motivo"


def test_criterio_2_il_ripiego_sviluppa_solo_a_meta_risoluzione(app_client, tmp_path, finto):
    _, client = app_client
    d = tmp_path / "raw"
    make_raw(d / "piccola.CR2", preview=jpeg_bytes(400, 300))  # sotto 800 px
    make_raw(d / "senza.NEF", make="NIKON CORPORATION", preview=None)
    sid = importa(client, d)
    f = foto(client, sid)
    assert {p["preview_source"] for p in f.values()} == {"developed"}
    sviluppi = [c for c in chiamate(finto) if c["op"] == "postprocess"]
    assert len(sviluppi) == 2
    assert all(c.get("half_size") is True for c in sviluppi), "sviluppo a piena risoluzione"
    # il figlio riduce già a thumb_size: sensore simulato 2400x1600 -> metà 1200x800 -> 1024
    img = anteprima(client, sid, f["senza.NEF"]["id"])
    assert img.size == (1024, 683)


def test_criterio_2_extract_preview_diretto(tmp_path, finto):
    """Lo stesso controllo senza server: `extract_preview` con anteprime di varie misure."""
    cfg = RawConfig()
    grande = make_raw(tmp_path / "g.CR2", preview=jpeg_bytes(2000, 1333))
    piccola = make_raw(tmp_path / "p.CR2", preview=jpeg_bytes(799, 533))
    assert raw.extract_preview(grande, cfg, 1024).source == "embedded"
    assert not [c for c in chiamate(finto) if c["op"] == "postprocess"]
    assert raw.extract_preview(piccola, cfg, 1024).source == "developed"
    (sviluppo,) = [c for c in chiamate(finto) if c["op"] == "postprocess"]
    assert sviluppo["half_size"] is True


def test_orientamento_del_raw_applicato_all_anteprima_incorporata(app_client, tmp_path, finto):
    _, client = app_client
    d = tmp_path / "raw"
    make_raw(d / "verticale.CR2", preview=jpeg_bytes(1200, 800), marker=b"FLIP6")
    sid = importa(client, d)
    p = foto(client, sid)["verticale.CR2"]
    img = anteprima(client, sid, p["id"])
    assert img.size[1] > img.size[0]  # ruotata di 90°


# ---------- isolamento: crash e blocco del figlio ----------


def test_raw_che_manda_in_crash_o_blocca_il_figlio(tmp_path, finto):
    app = avvia(tmp_path, timeout_seconds=2)
    d = tmp_path / "raw"
    make_raw(d / "a_crash.CR2", preview=jpeg_bytes(1200, 800), marker=b"CRASH")
    make_raw(d / "b_buono.NEF", preview=jpeg_bytes(1200, 800))
    make_raw(d / "c_blocco.ARW", preview=jpeg_bytes(1200, 800), marker=b"HANG")
    make_raw(d / "d_buono.DNG", preview=jpeg_bytes(1200, 800))
    (d / "e.jpg").write_bytes(jpeg_bytes(900, 600))
    with TestClient(app, headers=SAME) as client:
        inizio = time.monotonic()
        sid = importa(client, d)
        durata = time.monotonic() - inizio
        p = client.get(f"/api/sessions/{sid}/progress").json()
        assert {e["path"]: e["reason"] for e in p["errors"]} == {
            "a_crash.CR2": "raw_preview_unavailable",
            "c_blocco.ARW": "raw_preview_unavailable",
        }
        assert set(foto(client, sid)) == {"b_buono.NEF", "d_buono.DNG", "e.jpg"}
        assert client.get("/api/health").status_code == 200  # il server continua
        assert client.get(f"/api/sessions/{sid}/photos").status_code == 200
    assert durata < 30  # il blocco costa al massimo il tempo massimo (2 s), non di più
    assert raw._worker is None  # nessun figlio rimasto acceso dopo l'importazione


def test_figlio_che_non_risponde_viene_terminato(tmp_path, finto):
    cfg = RawConfig(timeout_seconds=1)
    bloccato = make_raw(tmp_path / "x.CR2", preview=jpeg_bytes(1200, 800), marker=b"HANG")
    buono = make_raw(tmp_path / "y.CR2", preview=jpeg_bytes(1200, 800))
    with pytest.raises(raw.RawError) as err:
        raw.extract_preview(bloccato, cfg, 1024)
    assert err.value.code == raw.RAW_PREVIEW_UNAVAILABLE
    assert raw._worker is not None and raw._worker.proc is None  # terminato, non riusato
    assert raw.extract_preview(buono, cfg, 1024).source == "embedded"  # figlio nuovo


def test_arresto_interrompe_subito_l_attesa_del_figlio(tmp_path, finto):
    """Fase 12 (Quit su Windows): con l'arresto in corso il job non aspetta `timeout_seconds`,
    anche se la pipe non segnala la fine del figlio (qui il figlio resta vivo e bloccato)."""
    import threading

    bloccato = make_raw(tmp_path / "x.CR2", preview=jpeg_bytes(1200, 800), marker=b"HANG")
    threading.Timer(1.5, raw._closing.set).start()
    t0 = time.monotonic()
    with pytest.raises(raw.RawError) as err:
        raw.extract_preview(bloccato, RawConfig(timeout_seconds=60), 1024)
    assert time.monotonic() - t0 < 10
    assert err.value.code == raw.RAW_PREVIEW_UNAVAILABLE
    assert raw._worker is not None and raw._worker.proc is None  # figlio terminato


def test_limiti_di_dimensione_del_raw_e_dell_anteprima(tmp_path, finto):
    grande = make_raw(tmp_path / "g.CR2", preview=jpeg_bytes(1200, 800))
    with open(grande, "ab") as fh:  # oltre 1 MB
        fh.write(b"\0" * (1024 * 1024 + 1))
    with pytest.raises(raw.RawError) as err:
        raw.extract_preview(grande, RawConfig(max_file_mb=1), 1024)
    assert err.value.code == raw.RAW_TOO_LARGE
    # anteprima incorporata oltre max_preview_mb: si ignora e si sviluppa a metà risoluzione
    rumore = Image.fromarray(np.random.default_rng(1).integers(0, 255, (1400, 2100, 3), np.uint8))
    enorme = make_raw(tmp_path / "e.CR2", preview=jpeg_bytes(0, 0, img=rumore, quality=95))
    assert (tmp_path / "e.CR2").stat().st_size > 3 * 1024 * 1024
    prev = raw.extract_preview(enorme, RawConfig(max_preview_mb=3), 1024)
    assert prev.source == "developed"
    # e se anche lo sviluppo supera il limite: errore chiaro, nessuna eccezione imprevista
    assert (2400 // 2) * (1600 // 2) * 3 > 1024 * 1024  # sensore simulato
    with pytest.raises(raw.RawError) as err:
        raw.extract_preview(
            make_raw(tmp_path / "s.CR2", preview=None), RawConfig(max_preview_mb=1), 1024
        )
    assert err.value.code == raw.RAW_TOO_LARGE


def test_limiti_di_pillow_restano_attivi():
    assert Image.MAX_IMAGE_PIXELS is not None and Image.MAX_IMAGE_PIXELS > 0


def test_anteprima_incorporata_decodificata_in_modalita_draft(tmp_path, finto, monkeypatch):
    chiamate_draft = []
    originale = JpegImagePlugin.JpegImageFile.draft

    def spia(self, mode, size):
        chiamate_draft.append((mode, size))
        return originale(self, mode, size)

    monkeypatch.setattr(JpegImagePlugin.JpegImageFile, "draft", spia)
    p = make_raw(tmp_path / "a.CR2", preview=jpeg_bytes(3000, 2000))
    dest = tmp_path / "out.jpg"
    meta, _, fonte = raw.create_raw_preview(p, dest, 1024, RawConfig())
    assert fonte == "embedded" and chiamate_draft[0] == ("RGB", (1024, 1024))
    assert max(Image.open(dest).size) == 1024


# ---------- metadati ----------


def test_metadati_ripiego_sulla_data_del_file(app_client, tmp_path, finto):
    _, client = app_client
    d = tmp_path / "raw"
    p = make_raw(d / "a.CR2", preview=jpeg_bytes(1200, 800), date=None)
    t = time.mktime((2025, 3, 4, 5, 6, 7, 0, 0, -1))
    os.utime(p, (t, t))
    sid = importa(client, d)
    f = foto(client, sid)["a.CR2"]
    assert f["taken_at"] == "2025-03-04T05:06:07" and f["date_from_file"] is True
    assert f["camera"] == "Canon EOS R6"  # il resto dall'intestazione del RAW


def test_data_1970_di_libraw_non_e_una_data_di_scatto(app_client, tmp_path, finto):
    """LibRaw mette la data 0 (1970) nell'EXIF dell'anteprima se il RAW non ha una data."""
    _, client = app_client
    d = tmp_path / "raw"
    exif = {0x010F: "Canon", 0x0110: "EOS R6", 0x9003: "1970:01:01 01:00:00"}
    p = make_raw(d / "a.CR2", preview=jpeg_bytes(1200, 800, exif=exif), date=None)
    t = time.mktime((2024, 7, 8, 9, 10, 11, 0, 0, -1))
    os.utime(p, (t, t))
    make_raw(d / "b.CR2", preview=jpeg_bytes(1200, 800, exif=exif))  # data nell'intestazione
    sid = importa(client, d)
    f = foto(client, sid)
    assert f["a.CR2"]["taken_at"] == "2024-07-08T09:10:11" and f["a.CR2"]["date_from_file"]
    assert f["b.CR2"]["taken_at"] == "2026-05-01T10:20:30" and not f["b.CR2"]["date_from_file"]
    fonti = dict(righe("SELECT path, meta_source FROM photos WHERE session_id = ?", sid))
    assert sorted(fonti.values()) == ["file_date", "raw_header"]


def test_metadati_dall_intestazione_di_orf_e_rw2(tmp_path):
    """Firme TIFF «quasi standard»: Olympus (IIRO) e Panasonic (IIU)."""
    for ext, firma in ((".ORF", b"IIRO"), (".RW2", b"IIU\x00")):
        p = make_raw(tmp_path / f"a{ext}", make="OLYMPUS", model="E-M1", preview=None)
        p.write_bytes(firma + p.read_bytes()[4:])
        m = raw.header_meta(p)
        assert m is not None and m.camera == "OLYMPUS E-M1" and m.taken_at == "2026-05-01T10:20:30"
    assert raw.header_meta(tmp_path / "manca.CR3") is None


# ---------- senza rawpy ----------


def test_senza_rawpy_raw_non_supportati_e_jpeg_come_prima(app_client, tmp_path, monkeypatch):
    monkeypatch.setattr(raw, "RAW_MODULE", "modulo_rawpy_inesistente")
    _, client = app_client
    d = tmp_path / "f"
    make_raw(d / "IMG_1.CR2", preview=jpeg_bytes(1200, 800))
    (d / "IMG_1.jpg").write_bytes(jpeg_bytes(900, 600, ARANCIO))
    (d / "IMG_2.jpg").write_bytes(jpeg_bytes(900, 600, BLU))
    sid = importa(client, d)
    f = foto(client, sid)
    assert set(f) == {"IMG_1.jpg", "IMG_2.jpg"}  # il JPEG resta una foto normale
    assert all(p["kind"] == "jpeg" and p["companion"] is None for p in f.values())
    p = client.get(f"/api/sessions/{sid}/progress").json()
    assert p["raw_supported"] is False
    assert p["errors"] == [{"path": "IMG_1.CR2", "reason": "raw_unsupported"}]
    assert p["total"] == 3 and p["skipped"] == 1 and p["processed"] == 2


def test_messaggio_raw_non_supportati_nel_file_dei_testi():
    testi = (Path(__file__).parents[1] / "frontend" / "src" / "texts.ts").read_text()
    for codice in (
        "raw_unsupported",
        "raw_preview_unavailable",
        "raw_unreadable",
        "raw_too_large",
        "raw_empty",
        "raw_not_paired",
    ):
        assert f"{codice}:" in testi, codice
    assert 'pipx install --force "selecta-photo[raw]"' in testi
    assert 'pip install "selecta-photo[raw]" in your virtual environment' in testi


# ---------- coppie RAW+JPEG ----------


def cartella_coppie(d: Path) -> Path:
    make_raw(d / "IMG_1.CR2", preview=jpeg_bytes(1200, 800, BLU))
    exif = {0x010F: "Canon", 0x0110: "EOS R6", 0x9003: "2026:06:01 09:00:00", 0x8827: 200}
    (d / "img_1.JPG").write_bytes(jpeg_bytes(1500, 1000, exif=exif, img=noise_image(7, 1500, 1000)))
    make_raw(d / "IMG_2.NEF", make="NIKON CORPORATION", preview=jpeg_bytes(1200, 800))
    (d / "IMG_3.jpg").write_bytes(jpeg_bytes(900, 600, img=noise_image(3, 900, 600)))
    make_raw(d / "DUP.CR2", preview=jpeg_bytes(1200, 800))
    make_raw(d / "DUP.DNG", preview=jpeg_bytes(1200, 800))
    (d / "DUP.jpg").write_bytes(jpeg_bytes(900, 600))
    return d


def test_coppie_una_foto_sola_con_anteprima_e_metadati_dal_jpeg(app_client, tmp_path, finto):
    _, client = app_client
    d = cartella_coppie(tmp_path / "f")
    prima = impronta(d)
    sid = importa(client, d)
    f = foto(client, sid)
    assert set(f) == {"IMG_1.CR2", "IMG_2.NEF", "IMG_3.jpg", "DUP.CR2", "DUP.DNG", "DUP.jpg"}
    coppia = f["IMG_1.CR2"]
    assert coppia["kind"] == "raw" and coppia["companion"] == "img_1.JPG"
    assert coppia["preview_source"] == "companion"
    assert coppia["taken_at"] == "2026-06-01T09:00:00" and coppia["iso"] == 200
    # anteprima dal JPEG compagno (rumore), non dall'anteprima blu del RAW
    img = anteprima(client, sid, coppia["id"])
    assert img.size == (1024, 683) and not vicino(colore_medio(img), BLU, 20)
    # il JPEG compagno non ha aperto il figlio: solo IMG_2 e i DUP RAW passano da rawpy
    assert len([c for c in chiamate(finto) if c["op"] == "extract_thumb"]) == 3
    p = client.get(f"/api/sessions/{sid}/progress").json()
    assert {n["path"] for n in p["notices"]} == {"DUP.CR2", "DUP.DNG", "DUP.jpg"}
    assert {n["reason"] for n in p["notices"]} == {"raw_not_paired"}
    assert p["errors"] == [] and p["skipped"] == 0 and p["total"] == 6
    assert impronta(d) == prima


def test_coppia_con_jpeg_illeggibile_usa_il_raw(app_client, tmp_path, finto):
    _, client = app_client
    d = tmp_path / "f"
    make_raw(d / "A.CR2", preview=jpeg_bytes(1200, 800, BLU))
    (d / "A.jpg").write_bytes(b"\xff\xd8\xff rotto")
    sid = importa(client, d)
    p = foto(client, sid)["A.CR2"]
    assert p["companion"] == "A.jpg" and p["preview_source"] == "embedded"
    assert vicino(colore_medio(anteprima(client, sid, p["id"])), BLU, 60)


def test_ripresa_dopo_l_installazione_di_rawpy_una_foto_per_coppia(
    app_client, tmp_path, monkeypatch
):
    """Prima senza rawpy (JPEG da solo), poi con rawpy: la coppia sostituisce il JPEG."""
    app, client = app_client
    d = tmp_path / "f"
    make_raw(d / "A.CR2", preview=jpeg_bytes(1200, 800))
    (d / "A.jpg").write_bytes(jpeg_bytes(900, 600))
    monkeypatch.setattr(raw, "RAW_MODULE", "modulo_rawpy_inesistente")
    sid = importa(client, d)
    assert set(foto(client, sid)) == {"A.jpg"}
    monkeypatch.setattr(raw, "RAW_MODULE", "finto_rawpy")
    from selecta.importer import run_import

    run_import(sid, 1024)
    assert set(foto(client, sid)) == {"A.CR2"}
    assert righe("SELECT COUNT(*) FROM photos WHERE session_id = ?", sid)[0][0] == 1


# ---------- nessun RAW all'AI ----------


def test_nessun_raw_inviato_all_ai(app_client, tmp_path, finto):
    app, client = app_client
    d = tmp_path / "f"
    for i in range(4):
        make_raw(
            d / f"R{i}.CR2",
            preview=jpeg_bytes(1600, 1067, img=noise_image(i + 10, 1600, 1067)),
        )
    make_raw(d / "P.NEF", preview=jpeg_bytes(1200, 800))
    (d / "p.jpg").write_bytes(jpeg_bytes(1500, 1000, img=noise_image(99, 1500, 1000)))
    sid = importa(client, d)
    assert client.post(f"/api/sessions/{sid}/evaluate").status_code == 202
    app.state.eval_jobs.wait(30)
    inviate = []
    for c in app.state.provider_transport.chiamate:
        for blocco in c["body"]["messages"][0]["content"]:
            if blocco["type"] == "image":
                inviate.append(base64.b64decode(blocco["source"]["data"]))
    assert inviate, "nessuna immagine inviata: il test non prova nulla"
    originali = {p.read_bytes() for p in d.iterdir() if p.is_file()}
    for dati in inviate:
        assert dati not in originali
        assert dati[:4] not in (b"II*\x00", b"MM\x00*")  # mai un TIFF/RAW
        img = Image.open(io.BytesIO(dati))
        assert img.format == "JPEG" and max(img.size) <= 1024


# ---------- esportazione ----------


@pytest.fixture
def sessione_coppie(app_client, tmp_path, finto):
    app, client = app_client
    d = tmp_path / "f"
    make_raw(d / "IMG_1.CR2", preview=jpeg_bytes(1200, 800))
    (d / "IMG_1.jpg").write_bytes(jpeg_bytes(1500, 1000, img=noise_image(1, 1500, 1000)))
    make_raw(
        d / "IMG_2.NEF",
        make="NIKON CORPORATION",
        preview=jpeg_bytes(1200, 800, img=noise_image(2, 1200, 800)),
    )
    (d / "IMG_3.jpg").write_bytes(jpeg_bytes(1500, 1000, img=noise_image(3, 1500, 1000)))
    sid = importa(client, d)
    f = foto(client, sid)
    ids = [f[n]["id"] for n in ("IMG_1.CR2", "IMG_2.NEF", "IMG_3.jpg")]
    r = client.put(
        "/api/decisions",
        json={"session_id": sid, "decisions": [{"photo_id": i, "choice": "keep"} for i in ids]},
    )
    assert r.status_code == 200, r.text
    return app, client, sid, d


def test_esportazione_coppie_raw_e_jpeg_e_raw_only(sessione_coppie):
    _, client, sid, d = sessione_coppie
    prima = impronta(d)
    pv = client.get(f"/api/sessions/{sid}/export/preview").json()
    assert pv["pairs"] == 1 and pv["files"] == 4 and pv["raw_only"] is False
    pv = client.get(f"/api/sessions/{sid}/export/preview?raw_only=true").json()
    assert pv["files"] == 3 and pv["raw_only"] is True

    r = esporta(client, sid, csv=True, text_list=True)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["ok"] and out["approved"] == 3 and out["companions"] == 1 and out["written"] == 4
    sel = d / SEL
    assert sorted(p.name for p in sel.iterdir()) == [
        "IMG_1.CR2",
        "IMG_1.jpg",
        "IMG_2.NEF",
        "IMG_3.jpg",
        "Selecta_favorites.csv",
        "Selecta_favorites.txt",
    ]
    for n in ("IMG_1.CR2", "IMG_1.jpg", "IMG_2.NEF"):
        assert (sel / n).read_bytes() == (d / n).read_bytes()
        assert (sel / n).stat().st_mtime_ns == (d / n).stat().st_mtime_ns
    # liste: una riga per foto (il RAW per la coppia)
    txt = (sel / "Selecta_favorites.txt").read_text().splitlines()
    assert sorted(txt) == ["IMG_1.CR2", "IMG_2.NEF", "IMG_3.jpg"]
    csv_righe = (sel / "Selecta_favorites.csv").read_text(encoding="utf-8-sig").splitlines()
    assert len(csv_righe) == 4
    # statistiche: una foto per coppia
    st = client.get(f"/api/sessions/{sid}/stats").json()
    assert st["total"] == 3 and st["selected"] == 3
    assert impronta(d) == prima  # originali intatti


def test_esportazione_raw_only_e_rilancio(sessione_coppie):
    _, client, sid, d = sessione_coppie
    out = esporta(client, sid, raw_only=True).json()
    assert out["ok"] and out["written"] == 3 and out["companions"] == 0 and out["raw_only"]
    assert not (d / SEL / "IMG_1.jpg").exists() and (d / SEL / "IMG_1.CR2").exists()
    # rilancio con entrambi: si aggiunge solo il JPEG, il resto è identico
    out = esporta(client, sid).json()
    assert out["written"] == 1 and out["skipped_identical"] == 3


def test_esportazione_raw_nessuna_sovrascrittura_e_hard_link(sessione_coppie):
    _, client, sid, d = sessione_coppie
    sel = d / SEL
    sel.mkdir()
    (sel / "IMG_2.NEF").write_bytes(b"un altro file")  # stesso nome, contenuto diverso
    out = esporta(client, sid, mode="hardlink").json()
    assert out["ok"] and out["renamed"] == 1
    assert (sel / "IMG_2.NEF").read_bytes() == b"un altro file"  # mai sovrascritto
    assert (sel / "IMG_2_1.NEF").stat().st_ino == (d / "IMG_2.NEF").stat().st_ino  # hard link
    assert (sel / "IMG_1.jpg").stat().st_ino == (d / "IMG_1.jpg").stat().st_ino


def test_esportazione_compagno_sostituito_da_un_collegamento(sessione_coppie, tmp_path):
    _, client, sid, d = sessione_coppie
    fuori = tmp_path / "segreto.jpg"
    fuori.write_bytes(b"dati fuori dalla cartella")
    (d / "IMG_1.jpg").unlink()
    (d / "IMG_1.jpg").symlink_to(fuori)
    out = esporta(client, sid).json()
    assert {
        "photo_id": out["rejected"][0]["photo_id"],
        "reason": "source_is_symlink",
    }.items() <= out["rejected"][0].items()
    assert out["rejected"][0]["companion"] is True
    assert (d / SEL / "IMG_1.CR2").exists() and not (d / SEL / "IMG_1.jpg").exists()


def test_esportazione_struttura_per_scene_con_coppie(sessione_coppie):
    _, client, sid, d = sessione_coppie
    out = esporta(client, sid, structure="scenes").json()
    assert out["ok"]
    cr2 = list((d / SEL).rglob("IMG_1.CR2"))
    jpg = list((d / SEL).rglob("IMG_1.jpg"))
    assert len(cr2) == 1 and len(jpg) == 1 and cr2[0].parent == jpg[0].parent


# ---------- XMP ----------


def scrivi_xmp(client, sid):
    r = client.post(f"/api/sessions/{sid}/xmp")
    assert r.status_code == 200, r.text
    return r.json()


def test_xmp_riferito_al_raw_naming_full(sessione_coppie):
    _, client, sid, d = sessione_coppie
    assert esporta(client, sid).json()["ok"]
    prima = impronta(d)
    out = scrivi_xmp(client, sid)
    assert out["ok"]
    sel = d / SEL
    for base in (d, sel):
        assert (base / "IMG_1.CR2.xmp").is_file() and (base / "IMG_2.NEF.xmp").is_file()
        assert (base / "IMG_3.jpg.xmp").is_file()
        assert not (base / "IMG_1.jpg.xmp").exists()  # il JPEG compagno non ha XMP
        assert leggi_xmp(base / "IMG_1.CR2.xmp")["Label"] == "Green"
    assert out["originals"] == 3 and out["copies"] == 3
    assert impronta(d) == prima  # RAW e JPEG intatti (sha256 e mtime)


def test_xmp_raw_naming_adobe_e_xmp_di_lightroom(sessione_coppie):
    _, client, sid, d = sessione_coppie
    cfg = cfgmod.load_config()
    cfg.xmp.naming = "adobe"
    cfgmod.save_config(cfg)
    client.app.state.config.xmp.naming = "adobe"
    lightroom = b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><crs:Exposure2012>+0.5</crs:Exposure2012>'
    (d / "IMG_2.xmp").write_bytes(lightroom)  # sviluppo di Lightroom/Camera Raw
    out = scrivi_xmp(client, sid)
    assert (d / "IMG_1.xmp").is_file() and not (d / "IMG_1.CR2.xmp").exists()
    assert (d / "IMG_2.xmp").read_bytes() == lightroom  # mai sovrascritto
    assert out["skipped_foreign"] == 1
    assert {i["reason"] for i in out["skipped_items"]} == {"foreign_xmp"}


def test_xmp_collegamento_simbolico_accanto_al_raw(sessione_coppie, tmp_path):
    _, client, sid, d = sessione_coppie
    bersaglio = tmp_path / "altrove.xmp"
    bersaglio.write_bytes(b"x")
    (d / "IMG_1.CR2.xmp").symlink_to(bersaglio)
    out = scrivi_xmp(client, sid)
    assert any(i["reason"] == "xmp_is_symlink" for i in out["skipped_items"])
    assert bersaglio.read_bytes() == b"x"


def test_xmp_due_raw_con_lo_stesso_nome_adobe_conflitto(app_client, tmp_path, finto):
    app, client = app_client
    client.app.state.config.xmp.naming = "adobe"
    d = tmp_path / "f"
    make_raw(d / "DUP.CR2", preview=jpeg_bytes(1200, 800))
    make_raw(d / "DUP.DNG", preview=jpeg_bytes(1200, 800))
    sid = importa(client, d)
    out = scrivi_xmp(client, sid)
    assert not (d / "DUP.xmp").exists()
    assert {i["reason"] for i in out["skipped_items"] if i["where"] == "original"} == {
        "name_conflict"
    }


# ---------- endpoint, database, configurazione ----------


def test_endpoint_nuovi_protetti_e_id_limitati(sessione_coppie):
    _, client, sid, _ = sessione_coppie
    r = client.get(f"/api/sessions/{sid}/export/preview?raw_only=true", headers=CROSS)
    assert r.status_code == 403
    r = client.post(f"/api/sessions/{sid}/export", json={"raw_only": True}, headers=CROSS)
    assert r.status_code == 403
    assert client.get(f"/api/sessions/{HUGE}/export/preview?raw_only=true").status_code == 422
    assert client.get(f"/api/sessions/{sid}/export/preview?raw_only=forse").status_code == 422
    r = client.post(f"/api/sessions/{sid}/export", json={"raw_only": "x"})
    assert r.status_code == 422
    r = client.get(f"/api/sessions/{sid}/photos")
    assert (
        r.status_code == 200
        and "companion_path" not in r.text
        and "/" not in str([p["companion"] for p in r.json()])
    )


def test_migrazione_schema_10_a_11(tmp_path):
    path = tmp_path / "vecchio.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, folder TEXT NOT NULL);
        CREATE TABLE import_errors (id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL, path TEXT NOT NULL, reason TEXT NOT NULL);
        CREATE TABLE photos (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL,
            path TEXT NOT NULL, file_hash TEXT NOT NULL DEFAULT '', taken_at TEXT, camera TEXT,
            lens TEXT, shutter TEXT, aperture TEXT, iso INTEGER, preview_path TEXT,
            UNIQUE (session_id, path));
        INSERT INTO sessions (folder) VALUES ('/x');
        INSERT INTO photos (session_id, path) VALUES (1, '/x/a.jpg');
        INSERT INTO import_errors (session_id, path, reason) VALUES (1, 'b.jpg', 'Cannot read');
        PRAGMA user_version = 10;
        """
    )
    conn.commit()
    conn.close()
    db.init_db(path)
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 11
        r = conn.execute(
            "SELECT kind, companion_path, meta_source, preview_source FROM photos"
        ).fetchone()
        assert r == ("jpeg", None, "exif", "jpeg")
        assert conn.execute("SELECT kind FROM import_errors").fetchone() == ("error",)
    finally:
        conn.close()
    db.init_db(path)  # seconda volta: nessun errore, dati invariati


def test_config_raw_predefiniti_validazione_e_file_vecchi(tmp_path):
    cfg = cfgmod.Config()
    assert (cfg.raw.max_file_mb, cfg.raw.max_preview_mb) == (1024, 64)
    assert (cfg.raw.min_preview_px, cfg.raw.timeout_seconds) == (800, 30)
    for k, v in (("max_file_mb", 0), ("max_preview_mb", 5000), ("timeout_seconds", 0)):
        bad = cfgmod.Config()
        setattr(bad.raw, k, v)
        with pytest.raises(cfgmod.ConfigError):
            bad.validate()
    p = tmp_path / "config.toml"
    p.write_text("[app]\nport = 8765\n\n[raw]\ntimeout_seconds = 5\n")
    letto = cfgmod.load_config(p)
    assert letto.raw.timeout_seconds == 5 and letto.raw.max_file_mb == 1024
    testo = p.read_text()
    assert "max_file_mb = 1024" in testo and "timeout_seconds = 5" in testo


def test_nessun_percorso_nei_log(tmp_path, finto, caplog):
    app = avvia(tmp_path, timeout_seconds=1)
    d = tmp_path / "cartella_riservata"
    make_raw(d / "blocco.CR2", preview=jpeg_bytes(1200, 800), marker=b"HANG")
    make_raw(d / "crash.CR2", preview=jpeg_bytes(1200, 800), marker=b"CRASH")
    with caplog.at_level("DEBUG"), TestClient(app, headers=SAME) as client:
        importa(client, d)
    assert "cartella_riservata" not in caplog.text and "blocco" not in caplog.text
    assert "crash.CR2" not in caplog.text


# ---------- JPEG in formato MPO (DJI e altre fotocamere) ----------


def mpo_bytes(seed: int) -> bytes:
    """JPEG «MPO» con due fotogrammi, come i .JPG dei droni DJI."""
    a = noise_image(seed, 1600, 900)
    b = noise_image(seed + 1, 320, 180)
    buf = io.BytesIO()
    exif = Image.Exif()
    exif[0x010F] = "DJI"
    exif[0x0110] = "FC7703"
    exif.get_ifd(0x8769)[0x9003] = "2024:12:26 11:00:31"
    a.save(buf, "MPO", save_all=True, append_images=[b], exif=exif.tobytes())
    return buf.getvalue()


def test_jpeg_mpo_accettato_da_solo_e_come_compagno(app_client, tmp_path, finto):
    _, client = app_client
    d = tmp_path / "f"
    d.mkdir()
    (d / "DJI_0001.JPG").write_bytes(mpo_bytes(1))
    assert Image.open(d / "DJI_0001.JPG").format == "MPO"
    make_raw(d / "DJI_0002.DNG", make="DJI", model="FC7703", preview=jpeg_bytes(960, 540, BLU))
    (d / "DJI_0002.JPG").write_bytes(mpo_bytes(5))
    sid = importa(client, d)
    f = foto(client, sid)
    assert set(f) == {"DJI_0001.JPG", "DJI_0002.DNG"}
    assert f["DJI_0001.JPG"]["camera"] == "DJI FC7703"
    assert f["DJI_0001.JPG"]["taken_at"] == "2024-12-26T11:00:31"
    assert f["DJI_0002.DNG"]["preview_source"] == "companion"
    assert anteprima(client, sid, f["DJI_0002.DNG"]["id"]).size == (1024, 576)
    assert client.get(f"/api/sessions/{sid}/progress").json()["errors"] == []
