# ruff: noqa: F811  (le fixture importate da test_fase11 si usano come parametri)
"""Test delle correzioni della Fase 11 dopo il controllo C3 (punti I1–I6).

Nessuna richiesta di rete. Alcune prove sono adattate da quelle del controllore
(`prova_figlio.py`, `prova_memoria_area.py`, `modulo_*.py`, `test_controllo_fase11.py`):
- I1: LibRaw non scrive percorsi su stdout/stderr (cattura a livello di descrittore, figlio
  compreso);
- I2: limiti di memoria del figlio e stima della memoria reale di LibRaw prima dello sviluppo;
- I3: il figlio muore con il server (Linux) e ha un limite di CPU proprio;
- I4: dal figlio solo byte in un formato fisso, letti con un limite (niente pickle);
- I5: il figlio apre il RAW una volta sola, dentro la cartella della sessione, e passa a LibRaw
  lo stesso file;
- I6: esportazione, la coppia RAW+JPEG resta con lo stesso nome anche in caso di conflitto.
"""

from __future__ import annotations

import json
import os
import signal
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from PIL import Image, ImageStat

sys.path.insert(0, str(Path(__file__).parent))
from raw_sintetici import jpeg_bytes, make_raw, noise_image  # noqa: E402
from test_fase8 import SEL, esporta, niente_rete  # noqa: E402, F401  (niente_rete: automatica)
from test_fase11 import (  # noqa: E402, F401
    app_client,
    chiamate,
    con_rawpy,
    figlio_pulito,  # fixture automatica: nessun figlio rimasto tra un test e l'altro
    finto,
    importa,
    impronta,
)

from selecta import config as cfgmod  # noqa: E402
from selecta import raw, raw_child  # noqa: E402
from selecta.config import RawConfig  # noqa: E402

HERE = Path(__file__).resolve().parent
LINUX = sys.platform.startswith("linux") and os.path.isdir("/proc/self")
solo_linux = pytest.mark.skipif(not LINUX, reason="prova basata su /proc e prctl (Linux)")


def _dichiara_sensore(p: Path, w: int, h: int, area: tuple[int, int] | None = None) -> None:
    """Riscrive le dimensioni dichiarate del sensore di un DNG di `make_raw` (senza i dati).

    Con `area` aggiunge un `ActiveArea` (alto, sinistra, basso, destra) piccolo: LibRaw dichiara
    allora un'immagine utile piccola ma un buffer grezzo `w × h`."""
    b = bytearray(p.read_bytes())
    extra = len(b)
    if area is not None:
        b += struct.pack("<4H", 0, 0, area[1], area[0])
    ifd = struct.unpack_from("<I", b, 4)[0]
    for i in range(struct.unpack_from("<H", b, ifd)[0]):
        e = ifd + 2 + 12 * i
        tag = struct.unpack_from("<H", b, e)[0]
        if tag == 256:
            struct.pack_into("<I", b, e + 8, w)
        elif tag in (257, 278):
            struct.pack_into("<I", b, e + 8, h)
        elif tag == 279:
            struct.pack_into("<I", b, e + 8, w * h * 2)
        elif tag == 50778 and area is not None:  # tag qualsiasi trasformato in ActiveArea
            struct.pack_into("<HHII", b, e, 50829, 3, 4, extra)
    p.write_bytes(bytes(b))


def _picco_virtuale_kb(pid: int) -> int:
    try:
        with open(f"/proc/{pid}/status") as fh:
            for line in fh:
                if line.startswith("VmPeak"):
                    return int(line.split()[1])
    except OSError:
        pass
    return 0


def _limiti(pid: int) -> dict[str, str]:
    out = {}
    with open(f"/proc/{pid}/limits") as fh:
        for line in fh.readlines()[1:]:
            name = line[:26].strip()
            out[name] = line[26:47].strip()
    return out


# ---------- I1: nessun percorso su stdout/stderr ----------


@con_rawpy
def test_i1_libraw_non_scrive_il_percorso_su_stdout_ne_stderr(tmp_path, capfd):
    d = tmp_path / "CARTELLA_RISERVATA_I1"
    p = make_raw(d / "corto.DNG", preview=None, sensor=(64, 48))
    _dichiara_sensore(p, 4000, 3000)  # dichiara 4000×3000 ma i dati sono pochi: file corto
    # Controllo della prova: letto da rawpy fuori dal figlio, LibRaw scrive il percorso.
    fuori = subprocess.run(
        [
            sys.executable,
            "-c",
            "import rawpy, sys\nr = rawpy.imread(sys.argv[1])\n"
            "try:\n    r.postprocess(half_size=True)\nexcept Exception:\n    pass\n",
            str(p),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "CARTELLA_RISERVATA_I1" in fuori.stdout + fuori.stderr
    capfd.readouterr()
    with pytest.raises(raw.RawError) as err:
        raw.extract_preview(p, RawConfig(), 1024)
    assert err.value.code == raw.RAW_UNREADABLE
    raw.shutdown_worker()
    out, errtxt = capfd.readouterr()
    assert "CARTELLA_RISERVATA_I1" not in out and "CARTELLA_RISERVATA_I1" not in errtxt
    # Nulla di LibRaw: con I5 il messaggio citerebbe `/proc/self/fd/N`, ma su Windows (dove
    # LibRaw riceve il percorso) citerebbe la cartella.
    assert "Unexpected end of file" not in out + errtxt


# ---------- I2: memoria ----------


@solo_linux
def test_i2_limite_di_memoria_e_core_nel_figlio(tmp_path, finto):
    p = make_raw(tmp_path / "a.CR2", preview=jpeg_bytes(1200, 800))
    raw.extract_preview(p, RawConfig(max_child_mb=700), 1024)
    limiti = _limiti(raw._worker.proc.pid)
    assert limiti["Max address space"] == str(700 * 1024 * 1024)
    assert limiti["Max core file size"] == "0"
    assert limiti["Max cpu time"] != "unlimited"  # I3: limite di CPU per richiesta


def test_i2_stima_della_memoria_di_libraw_prima_dello_sviluppo(tmp_path, finto):
    """Buffer grezzo dichiarato 60000×60000 (circa 7 GB) con un'area utile normale: rifiutato
    prima di `postprocess`, anche se l'immagine a metà risoluzione starebbe nei limiti."""
    p = make_raw(tmp_path / "enorme.DNG", preview=None, marker=b"HUGERAW")
    with pytest.raises(raw.RawError) as err:
        raw.extract_preview(p, RawConfig(), 1024)
    assert err.value.code == raw.RAW_TOO_LARGE
    assert not [c for c in chiamate(finto) if c["op"] == "postprocess"]
    # Lo stesso file senza il buffer enorme si sviluppa (il controllo non blocca i RAW normali).
    q = make_raw(tmp_path / "normale.DNG", preview=None)
    assert raw.extract_preview(q, RawConfig(), 1024).source == "developed"


@con_rawpy
@solo_linux
def test_i2_buffer_grezzo_enorme_e_area_attiva_piccola(tmp_path):
    """Prova del controllore (`prova_memoria_area.py`): DNG da 8 KB su disco (file sparso) che
    dichiara un sensore 22000×22000 (buffer grezzo di circa 970 MB) con area attiva 64×48.
    Con `max_child_mb = 512` è rifiutato e il figlio resta sotto il limite."""
    p = make_raw(tmp_path / "area.DNG", preview=None, sensor=(64, 48))
    w = h = 22_000
    _dichiara_sensore(p, w, h, area=(64, 48))
    data = p.read_bytes()
    ifd = struct.unpack_from("<I", data, 4)[0]
    offset = next(
        struct.unpack_from("<I", data, ifd + 2 + 12 * i + 8)[0]
        for i in range(struct.unpack_from("<H", data, ifd)[0])
        if struct.unpack_from("<H", data, ifd + 2 + 12 * i)[0] == 273
    )
    with open(p, "r+b") as fh:
        fh.truncate(max(len(data), offset + w * h * 2))  # dati «presenti»: zeri, senza spazio
    cfg = RawConfig(max_child_mb=512, timeout_seconds=120)
    esito, picco = {}, 0

    def leggi():
        try:
            esito["r"] = raw.extract_preview(p, cfg, 1024).source
        except raw.RawError as exc:
            esito["r"] = exc.code

    t = threading.Thread(target=leggi)
    t.start()
    while t.is_alive():
        w_ = raw._worker
        if w_ is not None and w_.proc is not None and w_.proc.pid:
            picco = max(picco, _picco_virtuale_kb(w_.proc.pid))
        time.sleep(0.005)
    assert esito["r"] == raw.RAW_TOO_LARGE
    assert 0 < picco < 512 * 1024


@con_rawpy
def test_i2_raw_validi_con_il_limite_predefinito(tmp_path):
    """Con il limite di memoria predefinito i RAW validi producono ancora l'anteprima, sia
    incorporata sia con il ripiego half_size (LibRaw vero)."""
    p = make_raw(tmp_path / "IMG_1.CR2", preview=jpeg_bytes(1200, 800), sensor=(600, 400))
    cfg = RawConfig()
    assert cfg.max_child_mb == 2048
    assert raw.extract_preview(p, cfg, 1024).source == "embedded"
    sviluppo = RawConfig(min_preview_px=5000)
    assert raw.extract_preview(p, sviluppo, 1024).source == "developed"


# ---------- I3: figlio orfano e limite di CPU ----------


@solo_linux
def test_i3_il_figlio_muore_con_il_server(tmp_path):
    """Prova del controllore (`prova_figlio.py orfano`): un server finto avvia il figlio su un
    file che lo blocca e viene ucciso con SIGKILL; il figlio deve terminare entro pochi secondi."""
    server = subprocess.Popen(
        [sys.executable, str(HERE / "figlio_prove.py"), "orfano", str(tmp_path)],
        stdout=subprocess.PIPE,
        text=True,
    )
    figlio = None
    try:
        figlio = int(server.stdout.readline())
        assert os.path.exists(f"/proc/{figlio}")
        server.send_signal(signal.SIGKILL)
        server.wait(timeout=10)
        fine = time.monotonic() + 2
        while time.monotonic() < fine and os.path.exists(f"/proc/{figlio}"):
            time.sleep(0.05)
        assert not os.path.exists(f"/proc/{figlio}"), "figlio rimasto orfano"
    finally:
        if server.poll() is None:
            server.kill()
            server.wait()
        if figlio and os.path.exists(f"/proc/{figlio}"):
            os.kill(figlio, signal.SIGKILL)


@pytest.mark.skipif(sys.platform.startswith("win"), reason="RLIMIT_CPU solo POSIX")
def test_i3_limite_di_cpu_del_figlio_indipendente_dal_padre(tmp_path, finto):
    """Un figlio che consuma CPU senza fine si ferma da solo dopo il suo budget di CPU, prima
    del tempo massimo del padre (qui 60 s)."""
    p = make_raw(tmp_path / "ciclo.CR2", preview=jpeg_bytes(1200, 800), marker=b"SPIN")
    cfg = RawConfig(timeout_seconds=60)
    target = raw._check_file(p, cfg, None)
    params = {
        "max_file_bytes": cfg.max_file_mb * 1024 * 1024,
        "max_preview_bytes": cfg.max_preview_mb * 1024 * 1024,
        "max_memory_bytes": cfg.max_child_mb * 1024 * 1024,
        "cpu_seconds": 1,
        "thumb_size": 1024,
    }
    raw._call("thumb", raw._check_file(make_raw(tmp_path / "ok.CR2"), cfg, None), params, cfg)
    t = time.monotonic()
    resp = raw._call("thumb", target, params, cfg)
    assert resp == {"error": "crashed"} and time.monotonic() - t < 20


def test_i3_limiti_senza_errori_dove_non_sono_supportati(monkeypatch):
    """Windows (niente `resource`, niente prctl) e macOS: nessun errore, si prosegue senza."""
    monkeypatch.setitem(sys.modules, "resource", None)  # `import resource` fallisce
    for piattaforma in ("win32", "darwin"):
        monkeypatch.setattr(sys, "platform", piattaforma)
        raw_child._set_limit("RLIMIT_AS", 1 << 30)
        raw_child._cpu_budget(10)
        raw_child._die_with_parent(os.getppid())  # padre giusto: nessuna uscita


# ---------- I4: protocollo a byte con limite ----------


def test_i4_pickle_del_figlio_non_eseguito_nel_padre(tmp_path, monkeypatch):
    mark = tmp_path / "ESEGUITO_NEL_PADRE"
    monkeypatch.setenv("MALEVOLO_MARK", str(mark))
    monkeypatch.setenv("MALEVOLO_MODE", "pickle")
    monkeypatch.setattr(raw, "RAW_MODULE", "malevolo_rawpy")
    p = make_raw(tmp_path / "a.CR2", preview=jpeg_bytes(1200, 800))
    with pytest.raises(raw.RawError) as err:
        raw.extract_preview(p, RawConfig(), 1024)
    assert err.value.code == raw.RAW_PREVIEW_UNAVAILABLE
    assert not mark.exists(), "codice del figlio eseguito nel padre"


@solo_linux
def test_i4_risposta_enorme_non_entra_nella_memoria_del_padre(tmp_path):
    """Prova del controllore (`prova_figlio.py grande`): il figlio manda 400 MB con
    `max_preview_mb = 64`; il padre la rifiuta dall'intestazione senza leggerla."""
    out = subprocess.run(
        [sys.executable, str(HERE / "figlio_prove.py"), "grande", str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    esito = json.loads(out.stdout.strip().splitlines()[-1])
    assert esito["code"] == raw.RAW_PREVIEW_UNAVAILABLE
    assert esito["after_kb"] - esito["before_kb"] < 100 * 1024, esito


def test_i4_risposta_malformata_figlio_fermato_e_poi_nuovo(tmp_path, monkeypatch, finto):
    monkeypatch.setenv("MALEVOLO_MODE", "rotto")
    monkeypatch.setattr(raw, "RAW_MODULE", "malevolo_rawpy")
    p = make_raw(tmp_path / "a.CR2", preview=jpeg_bytes(1200, 800))
    with pytest.raises(raw.RawError) as err:
        raw.extract_preview(p, RawConfig(), 1024)
    assert err.value.code == raw.RAW_PREVIEW_UNAVAILABLE
    assert raw._worker.proc is None  # figlio ucciso e connessione chiusa
    monkeypatch.setenv("MALEVOLO_MODE", "ok")  # la richiesta successiva avvia un figlio nuovo
    assert raw.extract_preview(p, RawConfig(), 1024).source == "embedded"


def test_i4_decodifica_della_risposta():
    ok = raw_child.encode_reply(raw_child.STATUS_OK, 6, raw_child.KIND_JPEG, b"jpeg")
    assert raw._decode("thumb", ok) == {"thumb": b"jpeg", "flip": 6}
    assert raw._decode("develop", ok) is None  # tipo inatteso per l'operazione
    assert raw._decode("thumb", ok[:-1]) is None  # lunghezza diversa da quella dichiarata
    assert raw._decode("thumb", b"X" + ok[1:]) is None  # firma sbagliata
    errore = raw_child.encode_reply(2)
    assert raw._decode("develop", errore) == {"error": "too_large"}
    assert raw._decode("thumb", raw_child.encode_reply(99)) is None  # esito sconosciuto


# ---------- I5: apertura unica dentro la cartella ----------


def _media(path: Path) -> tuple[float, ...]:
    with Image.open(path) as img:
        return tuple(ImageStat.Stat(img.convert("RGB")).mean)


@con_rawpy
def test_i5_file_sostituito_tra_controllo_e_apertura_non_letto(tmp_path, monkeypatch):
    """Prova del controllore (`prova_figlio.py toctou`): dopo i controlli del figlio il RAW
    della cartella diventa un collegamento a un'immagine esterna. L'anteprima deve restare
    quella del file controllato (rosso), non quella esterna (verde)."""
    cartella = tmp_path / "cartella"
    dng = make_raw(cartella / "a.DNG", preview=jpeg_bytes(1200, 800, color=(220, 20, 20)))
    fuori = tmp_path / "fuori"
    segreto = make_raw(fuori / "segreto.DNG", preview=jpeg_bytes(1200, 800, color=(20, 220, 20)))
    monkeypatch.setenv("TOCTOU_ORIG", str(dng))
    monkeypatch.setenv("TOCTOU_TARGET", str(segreto))
    monkeypatch.setattr(raw, "RAW_MODULE", "toctou_rawpy")
    dest = tmp_path / "anteprima.jpg"
    _meta, _ms, origine = raw.create_raw_preview(dng, dest, 1024, RawConfig(), root=cartella)
    assert dng.is_symlink()  # la corsa è avvenuta
    r, g, _b = _media(dest)
    assert origine == "embedded" and r > 150 and g < 100, "letta l'immagine fuori dalla cartella"


def test_i5_raw_fuori_dalla_cartella_della_sessione(tmp_path, finto):
    """Una cartella intermedia che porta fuori dalla sessione: rifiutato prima del figlio."""
    sessione = tmp_path / "sessione"
    sessione.mkdir()
    fuori = tmp_path / "fuori"
    p = make_raw(fuori / "a.CR2", preview=jpeg_bytes(1200, 800))
    (sessione / "dentro").symlink_to(fuori, target_is_directory=True)
    with pytest.raises(raw.RawError) as err:
        raw.extract_preview(sessione / "dentro" / "a.CR2", RawConfig(), 1024, root=sessione)
    assert err.value.code == raw.RAW_UNREADABLE
    assert chiamate(finto) == []  # il figlio non l'ha letto
    # Lo stesso file nella cartella della sessione si legge normalmente.
    assert raw.extract_preview(p, RawConfig(), 1024, root=fuori).source == "embedded"


def test_i5_l_importazione_passa_la_cartella_della_sessione(
    app_client, tmp_path, finto, monkeypatch
):
    _app, client = app_client
    d = tmp_path / "f"
    make_raw(d / "sotto" / "a.CR2", preview=jpeg_bytes(1200, 800))
    visti = []
    vero = raw.extract_preview

    def spia(path, cfg, thumb_size, root=None):
        visti.append(root)
        return vero(path, cfg, thumb_size, root)

    monkeypatch.setattr(raw, "extract_preview", spia)
    importa(client, d)
    assert visti and all(Path(r) == d for r in visti)


@pytest.mark.skipif(not raw_child._USE_DIR_FD, reason="apertura con dir_fd (Linux, macOS)")
def test_i5_il_figlio_non_segue_cartelle_intermedie_ne_file_diversi(tmp_path):
    """Nel figlio: una cartella intermedia sostituita da un collegamento dopo il controllo del
    padre, o un file con un inode diverso da quello controllato, si rifiutano."""
    root = tmp_path / "sessione"
    vera = root / "sotto"
    p = make_raw(vera / "a.CR2", preview=jpeg_bytes(1200, 800))
    st = p.stat()
    params = {"max_file_bytes": 1 << 30}
    req = {"root": str(root), "rel": ["sotto", "a.CR2"], "dev": st.st_dev, "ino": st.st_ino}
    fd = raw_child._open_raw({**req, "params": params})  # caso normale: si apre
    os.close(fd)
    fuori = tmp_path / "fuori"
    vera.rename(fuori)
    vera.symlink_to(fuori, target_is_directory=True)  # stessa foto, ma raggiunta da un link
    with pytest.raises(raw_child._Refused):
        os.close(raw_child._open_raw({**req, "params": params}))
    vera.unlink()
    fuori.rename(vera)
    with pytest.raises(raw_child._Refused):
        os.close(raw_child._open_raw({**req, "ino": st.st_ino + 1, "params": params}))
    for rel in (["..", "a.CR2"], ["sotto/a.CR2"], []):
        with pytest.raises(raw_child._Refused):
            raw_child._open_raw({**req, "rel": rel, "params": params})


# ---------- I6: esportazione, coppia con lo stesso nome ----------


def _tieni_tutte(client, sid):
    ids = [f["id"] for f in client.get(f"/api/sessions/{sid}/photos").json()]
    r = client.put(
        "/api/decisions",
        json={"session_id": sid, "decisions": [{"photo_id": i, "choice": "keep"} for i in ids]},
    )
    assert r.status_code == 200, r.text


@pytest.fixture
def coppia(app_client, tmp_path, finto):
    _app, client = app_client
    d = tmp_path / "f"
    make_raw(d / "IMG_1.CR2", preview=jpeg_bytes(1200, 800))
    (d / "IMG_1.jpg").write_bytes(jpeg_bytes(1500, 1000, img=noise_image(1, 1500, 1000)))
    sid = importa(client, d)
    _tieni_tutte(client, sid)
    return client, sid, d


def _nomi(cartella: Path) -> list[str]:
    return sorted(p.name for p in cartella.iterdir())


@pytest.mark.parametrize("modo", ["copy", "hardlink"])
def test_i6_conflitto_sul_raw_sposta_tutta_la_coppia(coppia, modo):
    """Test del controllore (`test_esportazione_conflitto_separa_la_coppia`), con copia e con
    hard link: un IMG_1.CR2 diverso già presente -> IMG_1_1.CR2 e IMG_1_1.jpg."""
    client, sid, d = coppia
    sel = d / SEL
    sel.mkdir()
    (sel / "IMG_1.CR2").write_bytes(b"altro")
    prima = impronta(d)
    out = esporta(client, sid, mode=modo, text_list=True).json()
    assert out["ok"], out
    assert _nomi(sel) == ["IMG_1.CR2", "IMG_1_1.CR2", "IMG_1_1.jpg", "Selecta_preferiti.txt"]
    assert (sel / "IMG_1.CR2").read_bytes() == b"altro"  # mai sovrascritto
    assert (sel / "IMG_1_1.CR2").read_bytes() == (d / "IMG_1.CR2").read_bytes()
    assert (sel / "IMG_1_1.jpg").read_bytes() == (d / "IMG_1.jpg").read_bytes()
    assert (sel / "Selecta_preferiti.txt").read_text() == "IMG_1_1.CR2\n"
    if modo == "hardlink":
        assert (sel / "IMG_1_1.CR2").stat().st_ino == (d / "IMG_1.CR2").stat().st_ino
    assert impronta(d) == prima  # originali intatti
    # Rilancio: la coppia già esportata è riconosciuta (identica), niente doppioni.
    di_nuovo = esporta(client, sid, mode=modo).json()
    assert di_nuovo["written"] == 0 and di_nuovo["skipped_identical"] == 2
    assert _nomi(sel) == ["IMG_1.CR2", "IMG_1_1.CR2", "IMG_1_1.jpg", "Selecta_preferiti.txt"]


def test_i6_conflitto_sul_jpeg_sposta_tutta_la_coppia(coppia):
    client, sid, d = coppia
    sel = d / SEL
    sel.mkdir()
    (sel / "IMG_1.jpg").write_bytes(b"altro")
    out = esporta(client, sid).json()
    assert out["ok"], out
    assert _nomi(sel) == ["IMG_1.jpg", "IMG_1_1.CR2", "IMG_1_1.jpg"]
    assert (sel / "IMG_1.jpg").read_bytes() == b"altro"


def test_i6_compagno_identico_riusato_solo_con_lo_stesso_nome_del_raw(coppia):
    """Il RAW già esportato con il suo nome ma il JPEG occupato da un altro file: tutta la
    coppia passa a `_1` (il RAW identico non basta a tenere il nome)."""
    client, sid, d = coppia
    sel = d / SEL
    sel.mkdir()
    (sel / "IMG_1.CR2").write_bytes((d / "IMG_1.CR2").read_bytes())  # identico
    (sel / "IMG_1.jpg").write_bytes(b"altro")
    assert esporta(client, sid).json()["ok"]
    assert _nomi(sel) == ["IMG_1.CR2", "IMG_1.jpg", "IMG_1_1.CR2", "IMG_1_1.jpg"]


def test_i6_xmp_seguono_il_nome_finale_del_raw(coppia):
    client, sid, d = coppia
    sel = d / SEL
    sel.mkdir()
    (sel / "IMG_1.CR2").write_bytes(b"altro")
    assert esporta(client, sid).json()["ok"]
    out = client.post(f"/api/sessions/{sid}/xmp").json()
    assert out["ok"], out
    xmp = sorted(n for n in _nomi(sel) if n.endswith(".xmp"))
    assert xmp == ["IMG_1_1.CR2.xmp"]  # niente XMP per il file estraneo né per il JPEG


# ---------- config ----------


def test_config_max_child_mb_predefinito_validazione_e_file_vecchi(tmp_path):
    assert cfgmod.Config().raw.max_child_mb == 2048
    for valore in (0, 256, 1535, 16_385, 70_000):
        bad = cfgmod.Config()
        bad.raw.max_child_mb = valore
        with pytest.raises(cfgmod.ConfigError):
            bad.validate()
    for valore in (1536, 16_384):
        ok = cfgmod.Config()
        ok.raw.max_child_mb = valore
        ok.validate()
    p = tmp_path / "config.toml"
    p.write_text(
        "[app]\nport = 8765\n\n[raw]\nmax_file_mb = 1024\nmax_preview_mb = 64\n"
        "min_preview_px = 800\ntimeout_seconds = 5\n"
    )
    letto = cfgmod.load_config(p)
    assert letto.raw.max_child_mb == 2048 and letto.raw.timeout_seconds == 5
    testo = p.read_text()
    assert "max_child_mb = 2048" in testo and "timeout_seconds = 5" in testo


# ---------- C3 (secondo controllo): flussi del figlio, limite di memoria, arresto ----------


def test_p1_flussi_del_figlio_su_devnull_descrittori_e_oggetti_python():
    """`_silence_std_streams` manda a devnull sia i descrittori 1 e 2 (scritti dal codice C di
    LibRaw) sia `sys.stdout`/`sys.stderr` di Python."""
    codice = (
        "import os, sys\n"
        "from selecta import raw_child\n"
        "raw_child._silence_std_streams()\n"
        "os.write(1, b'DESCRITTORE_1'); os.write(2, b'DESCRITTORE_2')\n"
        "print('OGGETTO_STDOUT'); sys.stderr.write('OGGETTO_STDERR'); sys.stderr.flush()\n"
        "assert sys.stdout.name == os.devnull and sys.stderr.name == os.devnull\n"
    )
    r = subprocess.run([sys.executable, "-c", codice], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0
    assert r.stdout == "" and r.stderr == ""


@solo_linux
def test_o1_limite_di_memoria_applicato_dal_sistema():
    """La funzione che applica il limite, in un sottoprocesso: 256 MB e un'allocazione da 512 MB
    danno `MemoryError` (non un crash del processo)."""
    codice = (
        "from selecta import raw_child\n"
        "raw_child._set_limit('RLIMIT_AS', 256 * 1024 * 1024)\n"
        "try:\n"
        "    b = bytearray(512 * 1024 * 1024)\n"
        "    print('ALLOCATO')\n"
        "except MemoryError:\n"
        "    print('MEMORYERROR')\n"
    )
    r = subprocess.run([sys.executable, "-c", codice], capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "MEMORYERROR", r.stdout + r.stderr


def test_o1_memoryerror_nel_figlio_non_ferma_il_server(tmp_path, monkeypatch, finto):
    """Un `MemoryError` dentro il figlio è un normale rifiuto (`raw_too_large`); il figlio resta
    utilizzabile per il file seguente."""
    p = make_raw(tmp_path / "a.CR2", preview=jpeg_bytes(1200, 800), marker=b"NOMEM")
    with pytest.raises(raw.RawError) as err:
        raw.extract_preview(p, RawConfig(), 1024)
    assert err.value.code == raw.RAW_TOO_LARGE
    q = make_raw(tmp_path / "b.CR2", preview=jpeg_bytes(1200, 800))
    assert raw.extract_preview(q, RawConfig(), 1024).source == "embedded"


def test_o2_arresto_del_server_con_il_figlio_bloccato(tmp_path, finto):
    """Ctrl+C con il figlio bloccato su un file: l'arresto non aspetta `timeout_seconds` (30 s),
    il figlio si ferma e la foto non risulta saltata (si rifà alla ripresa)."""
    from fastapi.testclient import TestClient
    from test_fase8 import SAME
    from test_fase11 import avvia

    from selecta import db

    app = avvia(tmp_path)  # timeout_seconds predefinito: 30
    d = tmp_path / "raw"
    make_raw(d / "bloccato.CR2", preview=jpeg_bytes(1200, 800), marker=b"HANG")
    client = TestClient(app, headers=SAME)
    client.__enter__()
    try:
        r = client.post("/api/sessions", json={"folder": str(d)})
        assert r.status_code == 201, r.text
        sid = r.json()["id"]
        fine = time.monotonic() + 30
        while time.monotonic() < fine and not (raw._worker and raw._worker.proc):
            time.sleep(0.05)
        pid = raw._worker.proc.pid
        time.sleep(1.5)  # il figlio è dentro imread (bloccato)
        assert os.path.exists(f"/proc/{pid}") or not LINUX
    finally:
        inizio = time.monotonic()
        client.__exit__(None, None, None)
        durata = time.monotonic() - inizio
    assert durata < 5, f"arresto in {durata:.1f} s"
    assert raw._worker is None
    if LINUX:
        assert not os.path.exists(f"/proc/{pid}")
    conn = db.connect()
    try:
        stato = conn.execute("SELECT status FROM sessions WHERE id = ?", (sid,)).fetchone()[0]
        errori = conn.execute(
            "SELECT COUNT(*) FROM import_errors WHERE session_id = ?", (sid,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert stato == "interrupted" and errori == 0
