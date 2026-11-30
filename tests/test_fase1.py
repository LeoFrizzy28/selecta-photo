"""Test della Fase 1: bind locale, filtro dei log, config e database."""

import copy
import io
import logging
import os
import re
import socket
import sqlite3
import stat
import threading
import time
import urllib.request

import pytest
import uvicorn
from fastapi.testclient import TestClient

from selecta import config as cfgmod
from selecta import db, logging_filter, server
from selecta.app import create_app

CHIAVE_FINTA = "sk-FAKE1234567890abcdefghijklmnop"  # finta: non è una chiave reale


# ---------- Bind: solo 127.0.0.1 ----------


def _ip_non_loopback() -> str | None:
    """Indirizzo IPv4 della macchina sulla rete locale (nessun pacchetto inviato)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()
    return None if ip.startswith("127.") else ip


def _porta_libera() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server_attivo():
    porta = _porta_libera()
    cfg = server.build_config(porta)  # qui uvicorn installa i suoi handler e formatter
    # Gli handler di uvicorn puntano allo stdout/stderr catturato da pytest durante la
    # preparazione, che pytest poi chiude: li facciamo scrivere su un buffer del test,
    # mantenendo i formatter installati da uvicorn.
    log = io.StringIO()
    for nome in ("uvicorn", "uvicorn.access"):
        for h in logging.getLogger(nome).handlers:
            h.stream = log
    srv = uvicorn.Server(cfg)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    assert srv.started, "il server non è partito"
    srv.log_catturato = log
    yield srv, porta
    srv.should_exit = True
    thread.join(timeout=5)


def test_host_costante_e_loopback():
    assert server.HOST == "127.0.0.1"
    assert server.build_config(8000).host == "127.0.0.1"


def test_il_socket_ascolta_solo_su_127_0_0_1(server_attivo):
    """Fallisce se il server ascolta su 0.0.0.0 (o su qualunque altro indirizzo)."""
    srv, _ = server_attivo
    indirizzi = {sock.getsockname()[0] for s in srv.servers for sock in s.sockets}
    assert indirizzi == {"127.0.0.1"}, f"indirizzi in ascolto inattesi: {indirizzi}"


def test_nessuna_risposta_da_altri_indirizzi(server_attivo):
    _, porta = server_attivo
    with socket.create_connection(("127.0.0.1", porta), timeout=2):
        pass  # su loopback risponde
    ip = _ip_non_loopback()
    if ip is None:
        pytest.skip("nessun indirizzo di rete non-loopback disponibile")
    with pytest.raises(OSError):
        socket.create_connection((ip, porta), timeout=2)


def test_host_header_estraneo_rifiutato():
    with TestClient(create_app()) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400


# ---------- Health e frontend ----------


def test_health():
    with TestClient(create_app()) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"


def test_frontend_servito_con_fallback(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>")
    (dist / "assets" / "a.js").write_text("x=1")
    (tmp_path / "segreto.txt").write_text("fuori")
    with TestClient(create_app(dist)) as c:
        assert c.get("/assets/a.js").text == "x=1"
        assert c.get("/sessions/3").text == "<html>app</html>"  # fallback pagine app
        assert c.get("/api/inesistente").status_code == 404
        assert "fuori" not in c.get("/..%2fsegreto.txt").text
        assert "fuori" not in c.get("/%2e%2e/segreto.txt").text


def test_byte_nullo_nel_percorso_da_404_senza_traceback(tmp_path, caplog):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>app</html>")
    caplog.set_level(logging.DEBUG)
    with TestClient(create_app(dist), raise_server_exceptions=False) as c:
        r = c.get("/a%00b")
    assert r.status_code == 404
    assert "Traceback" not in caplog.text and "null character" not in caplog.text
    assert not any(rec.exc_info for rec in caplog.records)


# ---------- Filtro dei log ----------


def _logger_con_buffer():
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(logging.Formatter("%(message)s"))
    lg = logging.getLogger("selecta.test")
    lg.handlers = [handler]
    lg.propagate = False
    lg.setLevel(logging.DEBUG)
    return lg, buf


def test_chiave_finta_non_compare_nei_log():
    logging_filter.install_log_redaction()
    lg, buf = _logger_con_buffer()
    logging_filter.register_secret("valoreSegretoCustom99")
    lg.info("chiave %s", CHIAVE_FINTA)
    lg.info('api_key = "%s"', "abcdef-qualunque-valore")
    lg.info("GET https://x/y?key=AIzaSyFAKEFAKEFAKEFAKEFAKEFAKE123456&alt=json")
    lg.info("Authorization: Bearer tokenFinto.123456")
    lg.info("registrato: valoreSegretoCustom99")
    try:
        raise RuntimeError(f"fallita con {CHIAVE_FINTA}")
    except RuntimeError:
        lg.exception("errore")
    out = buf.getvalue()
    for frammento in (
        CHIAVE_FINTA,
        "abcdef-qualunque-valore",
        "AIzaSyFAKE",
        "tokenFinto",
        "valoreSegretoCustom99",
    ):
        assert frammento not in out
    assert logging_filter.REDACTED in out


def test_log_non_oscura_testo_normale_e_hash_esadecimali():
    logging_filter.install_log_redaction()
    lg, buf = _logger_con_buffer()
    h = "a" * 64
    lg.info("scanning %d photos hash=%s", 42, h)
    assert "scanning 42 photos" in buf.getvalue() and h in buf.getvalue()


def test_chiave_in_config_non_compare_nei_log_ne_in_repr(caplog):
    cfg = cfgmod.Config()
    cfg.provider.api_key = CHIAVE_FINTA
    cfgmod.save_config(cfg)
    assert CHIAVE_FINTA not in repr(cfg)
    caplog.set_level(logging.DEBUG)
    with TestClient(create_app()) as client:
        logging.getLogger("selecta").info("la chiave è %s", CHIAVE_FINTA)
        assert CHIAVE_FINTA not in client.get("/api/health").text
    assert CHIAVE_FINTA not in caplog.text


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _formatter_installati_da_uvicorn(colori: bool):
    """I formatter che uvicorn stesso installa (LOGGING_CONFIG) per la nostra configurazione."""
    from uvicorn.config import LOGGING_CONFIG
    from uvicorn.logging import AccessFormatter, DefaultFormatter

    cfg = server.build_config(8000)  # crea l'app: installa anche il filtro dei log
    # Copia: configure_logging() modifica il dizionario, che è globale in uvicorn.
    cfg.log_config = copy.deepcopy(LOGGING_CONFIG)
    cfg.use_colors = colori
    cfg.configure_logging()
    access = logging.getLogger("uvicorn.access").handlers[0].formatter
    default = logging.getLogger("uvicorn").handlers[0].formatter
    assert type(access) is AccessFormatter and type(default) is DefaultFormatter
    return access, default


@pytest.mark.parametrize("colori", [False, True])
def test_formatter_di_uvicorn_record_di_accesso_con_chiave(colori):
    access, _ = _formatter_installati_da_uvicorn(colori)
    record = logging.getLogger("uvicorn.access").makeRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        0,
        '%s - "%s %s HTTP/%s" %d',  # stesso messaggio e argomenti di uvicorn
        ("127.0.0.1:5000", "GET", f"/api/health?key={CHIAVE_FINTA}", "1.1", 200),
        None,
    )
    testo = access.format(record)  # un TypeError qui farebbe fallire il test
    out = _ANSI.sub("", testo)
    assert out == 'INFO:     127.0.0.1:5000 - "GET /api/health?key=[REDACTED] HTTP/1.1" 200 OK'
    assert CHIAVE_FINTA not in testo


@pytest.mark.parametrize("colori", [False, True])
def test_formatter_di_uvicorn_record_di_avvio_con_color_message(colori):
    _, default = _formatter_installati_da_uvicorn(colori)
    lg = logging.getLogger("uvicorn.error")

    def formatta(msg, args, color_message):
        rec = lg.makeRecord(
            "uvicorn.error", logging.INFO, __file__, 0, msg, args, None,
            extra={"color_message": color_message},
        )  # fmt: skip
        return default.format(rec)

    avvio = formatta(
        "Uvicorn running on %s://%s:%d (Press CTRL+C to quit)",
        ("http", "127.0.0.1", 8000),
        "Uvicorn running on \x1b[1m%s://%s:%d\x1b[0m (Press CTRL+C to quit)",
    )
    chiave = formatta("chiave %s", (CHIAVE_FINTA,), "chiave \x1b[1m%s\x1b[0m")
    assert _ANSI.sub("", avvio) == (
        "INFO:     Uvicorn running on http://127.0.0.1:8000 (Press CTRL+C to quit)"
    )
    assert _ANSI.sub("", chiave) == "INFO:     chiave [REDACTED]"
    assert CHIAVE_FINTA not in chiave


def test_log_non_oscura_nomi_di_file_e_percorsi_lunghi():
    """I nomi lunghi delle foto devono restare leggibili (es. file corrotti segnalati nei log)."""
    logging_filter.install_log_redaction()
    lg, buf = _logger_con_buffer()
    nomi = [
        "IMG_20240101_123456_abcdefghijklmnopqrstu.jpg",
        "/home/u/Foto/2024-08-15_Airshow_RIAT_Fairford_F35B_hover_001.jpg",
        r"C:\Foto\2024-08-15_Airshow_RIAT_Fairford_F35B_hover_001\x.jpg",
        "550e8400-e29b-41d4-a716-446655440000",  # UUID
    ]
    for nome in nomi:
        lg.warning("skipped corrupted file %s", nome)
    out = buf.getvalue()
    for nome in nomi:
        assert nome in out
    assert logging_filter.REDACTED not in out


def test_log_oscura_token_generici_lunghi():
    logging_filter.install_log_redaction()
    lg, buf = _logger_con_buffer()
    # Valore palesemente finto, senza prefisso noto, costruito a runtime (niente falsi
    # allarmi di gitleaks): lettere e cifre, 40 caratteri, non esadecimale.
    lungo = "FAKE0" * 8
    lg.info("valore %s ricevuto", lungo)
    lg.info("valore '%s'.", lungo)
    out = buf.getvalue()
    assert lungo not in out and out.count(logging_filter.REDACTED) == 2


def test_lingua_predefinita_inglese():
    assert cfgmod.Config().app.language == "en"
    assert cfgmod.load_config().app.language == "en"


def test_log_di_accesso_uvicorn_con_richiesta_vera(capfd, server_attivo):
    """Server reale su 127.0.0.1 con gli handler e i formatter installati da uvicorn:
    richiesta a /api/health?key=..., output catturato formattato e chiave oscurata."""
    srv, porta = server_attivo
    url = f"http://127.0.0.1:{porta}/api/health?key={CHIAVE_FINTA}"
    with urllib.request.urlopen(url, timeout=5) as r:
        assert r.status == 200
    for _ in range(40):  # la riga di accesso viene scritta dal thread del server
        if "GET /api/health" in srv.log_catturato.getvalue():
            break
        time.sleep(0.05)
    log = srv.log_catturato.getvalue()
    cattura = capfd.readouterr()  # "--- Logging error ---" andrebbe su stderr
    tutto = _ANSI.sub("", log + cattura.out + cattura.err)
    assert "Uvicorn running on http://127.0.0.1:" in tutto
    assert re.search(
        r'INFO: +127\.0\.0\.1:\d+ - "GET /api/health\?key=\[REDACTED\] HTTP/1\.1" 200 OK', tutto
    ), tutto
    assert CHIAVE_FINTA not in log + cattura.out + cattura.err
    assert "Logging error" not in tutto and "Traceback" not in tutto
    assert "%s" not in tutto and "%d" not in tutto


def test_log_di_librerie_con_argomenti_restano_formattati():
    logging_filter.install_log_redaction()
    lg, buf = _logger_con_buffer()
    lg.info("%s ha %d foto (%.1f%%)", "cartella", 3, 12.5)
    assert buf.getvalue().strip() == "cartella ha 3 foto (12.5%)"


# ---------- Configurazione ----------


def test_primo_avvio_crea_config_e_database(cartella_dati):
    assert not cartella_dati.exists()
    with TestClient(create_app()):
        pass
    assert (cartella_dati / "config.toml").is_file()
    assert (cartella_dati / "selecta.db").is_file()
    conn = sqlite3.connect(cartella_dati / "selecta.db")
    tabelle = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    assert {"sessions", "photos", "photo_metrics", "groups", "ai_results", "decisions"} <= tabelle


@pytest.mark.skipif(os.name == "nt", reason="permessi POSIX")
def test_permessi_ristretti(cartella_dati):
    cfgmod.save_config(cfgmod.Config())
    assert stat.S_IMODE((cartella_dati / "config.toml").stat().st_mode) == 0o600
    assert stat.S_IMODE(cartella_dati.stat().st_mode) == 0o700
    # Se qualcuno allarga i permessi, il caricamento li ripristina.
    os.chmod(cartella_dati / "config.toml", 0o644)
    cfgmod.load_config()
    assert stat.S_IMODE((cartella_dati / "config.toml").stat().st_mode) == 0o600


def test_config_roundtrip_e_valori_speciali():
    cfg = cfgmod.Config()
    cfg.provider.api_key = "a\"b\\c'd#e=f"
    cfg.provider.model = "riga\nnuova\ttab\x01ctrl\x7fdel"
    cfg.provider.name = "openai"
    cfg.app.port = 8123
    cfgmod.save_config(cfg)
    letto = cfgmod.load_config()
    assert letto.provider.api_key == "a\"b\\c'd#e=f"
    assert letto.provider.model == "riga\nnuova\ttab\x01ctrl\x7fdel"
    assert letto.provider.name == "openai" and letto.app.port == 8123


@pytest.mark.parametrize("ch", ["\x01", "\x00", "\x1f", "\x7f", "\n"])
def test_escape_toml_dei_caratteri_di_controllo(ch):
    """Qualunque carattere di controllo produce comunque un TOML valido e rileggibile."""
    import tomllib

    valore = f"sk-abc{ch}def"
    letto = tomllib.loads(f"k = {cfgmod._toml_str(valore)}\n")["k"]
    assert letto == valore


def test_chiave_con_caratteri_di_controllo_rifiutata_e_file_intatto(cartella_dati):
    cfg = cfgmod.Config()
    cfg.provider.api_key = CHIAVE_FINTA
    cfgmod.save_config(cfg)
    cfg.provider.api_key = "sk-abc\x01def"
    with pytest.raises(cfgmod.ConfigError) as exc:
        cfgmod.save_config(cfg)
    assert "sk-abc" not in str(exc.value)
    # Il file precedente resta leggibile e invariato: l'app riparte.
    assert cfgmod.load_config().provider.api_key == CHIAVE_FINTA
    assert not list(cartella_dati.glob(".config-*.tmp"))


def test_config_non_valida_rifiutata_senza_citare_il_contenuto(cartella_dati):
    cfgmod.save_config(cfgmod.Config())
    path = cartella_dati / "config.toml"
    path.write_text(f'api_key = "{CHIAVE_FINTA}\nrotto')
    with pytest.raises(cfgmod.ConfigError) as exc:
        cfgmod.load_config()
    assert CHIAVE_FINTA not in str(exc.value)
    path.write_text("[app]\nport = 80\n")
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.load_config()


def test_config_usa_solo_la_cartella_dati(cartella_dati):
    assert cfgmod.config_path().parent == cartella_dati
    assert cfgmod.db_path().parent == cartella_dati


# ---------- Database ----------


def test_secondo_avvio_non_perde_dati(cartella_dati):
    with TestClient(create_app()):
        pass
    conn = db.connect()
    conn.execute("INSERT INTO sessions (folder, genre) VALUES ('/foto', 'aviation')")
    conn.commit()
    conn.close()
    with TestClient(create_app()):
        pass
    conn = db.connect()
    righe = conn.execute("SELECT folder, genre FROM sessions").fetchall()
    conn.close()
    assert [tuple(r) for r in righe] == [("/foto", "aviation")]


def test_chiavi_esterne_attive():
    db.init_db()
    conn = db.connect()
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO photos (session_id, path) VALUES (999, 'x.jpg')")
    conn.close()
