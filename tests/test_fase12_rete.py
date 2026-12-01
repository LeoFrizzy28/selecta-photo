"""Fase 12 – difetto: «Network error» nel test della chiave dall'eseguibile Linux (Fedora KDE).

Causa: il Python incluso nell'eseguibile della CI porta OpenSSL 3.0.2 di Ubuntu, che cerca le
CA in /usr/lib/ssl; su Fedora quella cartella non esiste → nessuna CA → «certificate verify
failed», mostrato come errore di rete. Qui: ricerca delle CA del sistema, errori distinti
(rete, certificato, proxy, timeout, chiave rifiutata, risposta inattesa) con la sola classe
dell'eccezione nel log, `selecta --check-connection`. Tutto in locale: un finto server HTTPS su
127.0.0.1 con una CA di prova (tests/tls), nessuna rete vera.
"""

from __future__ import annotations

import http.server
import json
import logging
import socket
import ssl
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_fase6 import (  # noqa: F401  (niente_rete: fixture automatica, blocca la rete)
    CHIAVE,
    K_ANT,
    STESSA_ORIGINE,
    nessuna_chiave_in,
    niente_rete,
    usa,
)

from selecta import cli, netcheck
from selecta.app import create_app
from selecta.evaluation import FATAL_ERRORS
from selecta.providers import http as trasporto
from selecta.providers.base import ERROR_KINDS
from selecta.providers.http import CaSource, TransportError, UrllibTransport

ROOT = Path(__file__).resolve().parents[1]
TLS = Path(__file__).with_name("tls")
CA = TLS / "ca.pem"


class _Gestore(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        corpo = json.dumps({"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def log_message(self, *args):
        pass


@pytest.fixture
def server_https():
    """Finto servizio HTTPS su 127.0.0.1 con il certificato della CA di prova."""
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Gestore)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(TLS / "server.pem", TLS / "server.key")
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"https://127.0.0.1:{httpd.server_address[1]}/"
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def app_client(tmp_path):
    app = create_app(frontend_dist=tmp_path / "dist-assente")
    with TestClient(app, headers=STESSA_ORIGINE) as client:
        yield app, client


@pytest.fixture(autouse=True)
def senza_proxy_e_cache(monkeypatch):
    for nome in (
        "HTTPS_PROXY",
        "https_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "ALL_PROXY",
        "all_proxy",
        "NO_PROXY",
        "no_proxy",
    ):
        monkeypatch.delenv(nome, raising=False)
    trasporto.ssl_context.cache_clear()
    yield
    trasporto.ssl_context.cache_clear()


def _percorsi_openssl(monkeypatch, cafile=None, capath=None):
    """Come l'OpenSSL dell'eseguibile su Fedora: i percorsi predefiniti non esistono."""
    finti = ssl.DefaultVerifyPaths(
        cafile,
        capath,
        "SSL_CERT_FILE",
        "/usr/lib/ssl/cert.pem",
        "SSL_CERT_DIR",
        "/usr/lib/ssl/certs",
    )
    monkeypatch.setattr(trasporto.ssl, "get_default_verify_paths", lambda: finti)


def _solo_linux_o_macos():
    if sys.platform == "win32":
        pytest.skip("Windows usa l'archivio certificati di sistema")


# ---------- Causa e correzione ----------


def test_riproduzione_ca_assenti_errore_certificato(server_https):
    """Senza CA (l'eseguibile su Fedora prima della correzione) l'errore è «certificate»,
    non più «network», e il log ha la classe dell'eccezione."""
    vuoto = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)  # verifica attiva, nessuna CA caricata
    with pytest.raises(TransportError) as exc:
        UrllibTransport(context=vuoto).request("GET", server_https, {}, None, 5)
    assert exc.value.kind == "certificate"
    assert exc.value.cause == "SSLCertVerificationError"
    assert "127.0.0.1" not in str(exc.value)


def test_ca_del_sistema_trovate_se_openssl_cerca_altrove(server_https, monkeypatch, tmp_path):
    _solo_linux_o_macos()
    _percorsi_openssl(monkeypatch)  # /usr/lib/ssl assente, SSL_CERT_FILE inesistente
    monkeypatch.setattr(trasporto, "CA_FILES", (str(tmp_path / "manca.pem"), str(CA)))
    assert trasporto.ca_source() == CaSource("system file", str(CA))
    r = UrllibTransport().request("GET", server_https, {}, None, 5)
    assert r.status == 200 and r.data == {"ok": True}


def test_cartella_di_ca_se_manca_il_file(monkeypatch, tmp_path):
    _solo_linux_o_macos()
    _percorsi_openssl(monkeypatch)
    cartella = tmp_path / "certs"
    cartella.mkdir()
    (cartella / "x.pem").write_bytes(CA.read_bytes())
    monkeypatch.setattr(trasporto, "CA_FILES", (str(tmp_path / "manca.pem"),))
    monkeypatch.setattr(trasporto, "CA_DIRS", (str(tmp_path / "vuota"), str(cartella)))
    assert trasporto.ca_source() == CaSource("system folder", str(cartella))


def test_pacchetto_di_ca_rovinato_non_blocca(monkeypatch, tmp_path):
    _solo_linux_o_macos()
    _percorsi_openssl(monkeypatch)
    rovinato = tmp_path / "ca.pem"
    rovinato.write_text("-----BEGIN CERTIFICATE-----\nnon base64\n-----END CERTIFICATE-----\n")
    monkeypatch.setattr(trasporto, "CA_FILES", (str(rovinato),))
    assert isinstance(trasporto.ssl_context(), ssl.SSLContext)


def test_predefiniti_di_openssl_se_esistono(monkeypatch):
    _solo_linux_o_macos()
    _percorsi_openssl(monkeypatch, cafile=str(CA))  # anche SSL_CERT_FILE passa da qui
    assert trasporto.ca_source() == CaSource("OpenSSL default", str(CA))


def test_nessuna_ca_nel_sistema(monkeypatch, tmp_path, server_https):
    _solo_linux_o_macos()
    _percorsi_openssl(monkeypatch)
    monkeypatch.setattr(trasporto, "CA_FILES", (str(tmp_path / "manca.pem"),))
    monkeypatch.setattr(trasporto, "CA_DIRS", (str(tmp_path / "manca"),))
    assert trasporto.ca_source().label == "none"
    with pytest.raises(TransportError) as exc:
        UrllibTransport().request("GET", server_https, {}, None, 5)
    assert exc.value.kind == "certificate"


def test_windows_usa_l_archivio_di_sistema(monkeypatch):
    monkeypatch.setattr(trasporto.sys, "platform", "win32")
    assert trasporto.ca_source() == CaSource("system store")


# ---------- Errori distinti ----------


def _porta_chiusa() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_proxy_spento(monkeypatch, server_https):
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{_porta_chiusa()}")
    with pytest.raises(TransportError) as exc:
        UrllibTransport().request("GET", server_https, {}, None, 5)
    assert exc.value.kind == "proxy"
    assert exc.value.cause == "ConnectionRefusedError"


def test_proxy_socks_non_supportato(monkeypatch, server_https):
    monkeypatch.setenv("HTTPS_PROXY", "socks5://127.0.0.1:1080")
    with pytest.raises(TransportError) as exc:
        UrllibTransport().request("GET", server_https, {}, None, 5)
    assert (exc.value.kind, exc.value.cause) == ("proxy", "UnsupportedProxyScheme")
    # Ollama ignora i proxy: lì il proxy non c'entra.
    t = UrllibTransport(use_proxy=False, context=_fidato())
    assert t.request("GET", server_https, {}, None, 5).status == 200


def _fidato() -> ssl.SSLContext:
    return ssl.create_default_context(cafile=str(CA))


def test_nome_non_risolto_e_servizio_spento(monkeypatch):
    def nessun_dns(*args, **kwargs):
        raise socket.gaierror(-2, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", nessun_dns)
    with pytest.raises(TransportError) as exc:
        UrllibTransport().request("GET", "https://api.example.invalid/", {}, None, 5)
    assert (exc.value.kind, exc.value.cause) == ("network", "gaierror")


def test_rifiutato_senza_proxy():
    with pytest.raises(TransportError) as exc:
        UrllibTransport().request("GET", f"https://127.0.0.1:{_porta_chiusa()}/", {}, None, 5)
    assert exc.value.kind == "refused"


@pytest.mark.parametrize(
    "errore,tipo",
    [
        (TransportError("network", "gaierror"), "network"),
        (TransportError("certificate", "SSLCertVerificationError"), "certificate"),
        (TransportError("proxy", "ConnectionRefusedError"), "proxy"),
        (TransportError("timeout", "TimeoutError"), "timeout"),
    ],
)
def test_impostazioni_distinguono_gli_errori(app_client, caplog, errore, tipo):
    app, client = app_client
    usa(app, errore)
    caplog.set_level(logging.INFO)
    r = client.post("/api/key/test", json={"key": CHIAVE["anthropic"]})
    assert r.status_code == 502 and r.json()["detail"] == {"error": tipo}
    riga = f"provider=anthropic error={tipo} cause={errore.cause}"
    assert riga in caplog.text
    nessuna_chiave_in(caplog.text)
    nessuna_chiave_in(r.text)


def test_chiave_rifiutata_e_risposta_inattesa(app_client, caplog):
    from selecta.providers.http import HttpResponse

    app, client = app_client
    caplog.set_level(logging.INFO)
    usa(app, HttpResponse(401, {"error": {"type": "authentication_error"}}))
    assert client.post("/api/key/test", json={"key": K_ANT}).json()["detail"] == {
        "error": "invalid_key"
    }
    usa(app, HttpResponse(200, {"forma": "inattesa"}))
    assert client.post("/api/key/test", json={"key": K_ANT}).json()["detail"] == {
        "error": "bad_response"
    }
    assert "error=invalid_key cause=-" in caplog.text
    nessuna_chiave_in(caplog.text)


def test_tipi_noti_ovunque():
    assert {"certificate", "proxy"} <= set(ERROR_KINDS)
    assert {"certificate", "proxy", "network"} <= FATAL_ERRORS
    testi = (ROOT / "frontend" / "src" / "texts.ts").read_text("utf-8")
    for tipo in ("network", "certificate", "proxy", "timeout", "invalid_key", "bad_response"):
        assert testi.count(f"    {tipo}: ") + testi.count(f"      {tipo}: ") >= 1, tipo
    # Due elenchi (Impostazioni e valutazione AI): certificato e proxy in entrambi.
    assert testi.count("certificate: ") == 2 and testi.count("proxy: ") == 2


# ---------- selecta --check-connection ----------


def test_origine_degli_indirizzi():
    assert netcheck.origin("https://api.anthropic.com/v1/x?a=b") == "https://api.anthropic.com/"
    assert netcheck.origin("https://127.0.0.1:8443") == "https://127.0.0.1:8443/"
    assert netcheck.origin("ftp://x/") is None
    assert netcheck.origin("https://user:pw@host/") is None
    assert netcheck.origin("https://h:99999/") is None


def test_indirizzo_rifiutato_non_ristampato(caplog):
    """Un URL rifiutato (utente:password@, schema sbagliato) non torna sul terminale né nel log:
    solo il numero dell'argomento."""
    righe: list[str] = []
    segreti = ["https://utente:segreto-123@host.example/", "ftp://altro-segreto.example/"]
    with caplog.at_level(logging.INFO):
        assert netcheck.check(segreti, out=righe.append) is False
    assert righe[1:] == [
        "argument 1 is not a valid http(s) address",
        "argument 2 is not a valid http(s) address",
    ]
    testo = "\n".join(righe) + caplog.text
    assert "segreto-123" not in testo and "utente" not in testo and "altro-segreto" not in testo


def test_controllo_della_connessione(server_https, caplog):
    righe: list[str] = []
    caplog.set_level(logging.INFO)
    t = UrllibTransport(context=_fidato())
    assert netcheck.check([server_https], out=righe.append, transport=t) is True
    assert righe[0].startswith("Certificates: ")
    assert righe[1] == f"{server_https}: ok (HTTP 200)"
    # Senza la CA di prova: certificato.
    righe.clear()
    vuoto = UrllibTransport(context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    assert netcheck.check([server_https], out=righe.append, transport=vuoto) is False
    assert righe[1] == f"{server_https}: certificate (SSLCertVerificationError)"
    assert f"Connection check: {server_https} certificate" in caplog.text


def test_opzione_della_riga_di_comando(server_https, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("SSL_CERT_FILE", str(CA))  # la CA di prova, come nel test di fumo
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    if sys.platform == "win32":  # Windows non legge SSL_CERT_FILE: contesto di prova
        monkeypatch.setattr(trasporto, "ssl_context", _fidato)
    with pytest.raises(SystemExit) as exc:
        cli.main(["--check-connection", server_https, "--data-dir", str(tmp_path)])
    assert exc.value.code == 0
    assert f"{server_https}: ok (HTTP 200)" in capsys.readouterr().out
    log = (tmp_path / "logs" / "selecta.log").read_text("utf-8")
    assert f"Connection check: {server_https} ok (HTTP 200)" in log
    assert str(CA) not in log  # il percorso delle CA solo sul terminale
