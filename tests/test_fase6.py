"""Test della Fase 6: provider di visione, chiave, Ollama, stato e impostazioni.

Nessuna richiesta esce dal PC: i provider usano un trasporto simulato (`FintoTrasporto`) e
una fixture blocca qualsiasi connessione verso indirizzi non locali. Gli unici socket aperti
sono verso un piccolo server finto su 127.0.0.1 (prove del trasporto reale: reindirizzamenti,
timeout, errori). Le chiavi sono finte e costruite a runtime (nessun valore simile a un
segreto nel sorgente).
"""

from __future__ import annotations

import base64
import http.server
import ipaddress
import json
import logging
import os
import socket
import stat
import threading
import tomllib

import pytest
from fastapi.testclient import TestClient

from selecta import config as cfgmod
from selecta import logging_filter
from selecta.app import create_app
from selecta.providers import (
    AnthropicProvider,
    GeminiProvider,
    OllamaProvider,
    OllamaUrlError,
    OpenAIProvider,
    ProviderError,
    detect_provider,
    is_valid_key_format,
    validate_ollama_url,
)
from selecta.providers.catalog import CATALOG, default_model
from selecta.providers.http import HttpResponse, TransportError, UrllibTransport

# Chiavi finte costruite a runtime: hanno il prefisso giusto ma non sono chiavi reali.
CORPO = "Finta" + "0123456789abcdef" * 2
K_ANT = "sk-" + "ant-" + "api03-" + CORPO
K_OAI = "sk-" + "proj-" + CORPO
K_GEM = "AI" + "za" + CORPO
K_ALTRA = "zz-" + CORPO  # prefisso non riconosciuto
TUTTE = (K_ANT, K_OAI, K_GEM, K_ALTRA)

JPEG = b"\xff\xd8\xff\xe0finto-jpeg\xff\xd9"


# ---------- Niente rete ----------


@pytest.fixture(autouse=True)
def niente_rete(monkeypatch):
    """Qualsiasi connessione verso un indirizzo non di loopback fa fallire il test."""
    originale = socket.socket.connect

    def connect(self, addr):
        host = addr[0] if isinstance(addr, tuple) else addr
        try:
            locale = ipaddress.ip_address(host).is_loopback
        except ValueError:
            locale = host == "localhost"
        if not locale:
            raise AssertionError("connessione di rete nei test")
        return originale(self, addr)

    def getaddrinfo(host, *a, **k):
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError("risoluzione DNS nei test")
        return socket_getaddrinfo(host, *a, **k)

    socket_getaddrinfo = socket.getaddrinfo
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


# ---------- Trasporto simulato ----------


class FintoTrasporto:
    """Registra le richieste e risponde con quanto preparato (o solleva un errore)."""

    def __init__(self, *risposte):
        self.risposte = list(risposte)
        self.chiamate: list[dict] = []

    def request(self, method, url, headers, body, timeout):
        self.chiamate.append(
            {"method": method, "url": url, "headers": headers, "body": body, "timeout": timeout}
        )
        r = self.risposte.pop(0) if len(self.risposte) > 1 else self.risposte[0]
        if isinstance(r, Exception):
            raise r
        return r


def ok_anthropic(testo="ok"):
    return HttpResponse(
        200,
        {
            "content": [{"type": "text", "text": testo}],
            "usage": {"input_tokens": 12, "output_tokens": 3},
        },
    )


def ok_openai(testo="ok"):
    return HttpResponse(
        200,
        {
            "choices": [{"message": {"content": testo}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 4},
        },
    )


def ok_gemini(testo="ok"):
    return HttpResponse(
        200,
        {
            "candidates": [{"content": {"parts": [{"text": testo}]}}],
            "usageMetadata": {"promptTokenCount": 30, "candidatesTokenCount": 5},
        },
    )


OK = {"anthropic": ok_anthropic(), "openai": ok_openai(), "gemini": ok_gemini()}
CHIAVE = {"anthropic": K_ANT, "openai": K_OAI, "gemini": K_GEM}


def errore(status, tipo="", messaggio="", codice=""):
    """Corpo d'errore che ripete la chiave: non deve mai arrivare all'interfaccia."""
    return HttpResponse(
        status,
        {
            "error": {
                "type": tipo,
                "code": codice,
                "message": f"{messaggio} (key {K_ANT} {K_OAI} {K_GEM})",
            }
        },
    )


# ---------- App di test ----------

STESSA_ORIGINE = {"Sec-Fetch-Site": "same-origin"}


@pytest.fixture
def app_e_client(tmp_path):
    app = create_app(frontend_dist=tmp_path / "dist-assente")
    with TestClient(app, headers=STESSA_ORIGINE) as client:
        app.state.provider_transport = FintoTrasporto(ok_anthropic())
        yield app, client


@pytest.fixture
def client(app_e_client):
    return app_e_client[1]


def usa(app, *risposte) -> FintoTrasporto:
    t = FintoTrasporto(*risposte)
    app.state.provider_transport = t
    return t


def config_bytes() -> bytes:
    return cfgmod.config_path().read_bytes()


def nessuna_chiave_in(testo: str) -> None:
    for k in TUTTE:
        assert k not in testo
        assert k[8:30] not in testo  # nemmeno un frammento


# ---------- Riconoscimento del provider dalla chiave ----------


def test_prefissi_delle_chiavi():
    assert detect_provider(K_ANT) == "anthropic"  # sk-ant- prima di sk-
    assert detect_provider(K_OAI) == "openai"
    assert detect_provider("sk-" + CORPO) == "openai"
    assert detect_provider(K_GEM) == "gemini"
    assert detect_provider(K_ALTRA) is None  # l'interfaccia mostra il menu di riserva
    assert detect_provider("") is None


@pytest.mark.parametrize(
    "chiave",
    ["", "corta", "x" * 600, K_OAI + "\n", K_OAI + "\x00", "sk-con spazio" + CORPO, "sk-è" + CORPO],
    # Id descrittivi: le chiavi finte non compaiono nei nomi dei test.
    ids=["vuota", "corta", "lunga", "a-capo", "byte-nullo", "spazio", "non-ascii"],
)
def test_formato_chiave_non_valido(chiave):
    assert not is_valid_key_format(chiave)


# ---------- Stato della configurazione ----------


def test_stato_senza_chiave_mostra_il_benvenuto(client):
    r = client.get("/api/config/status")
    assert r.status_code == 200
    s = r.json()
    assert s["configured"] is False  # il frontend mostra la finestra di benvenuto
    assert s["key_saved"] is False and s["key_provider"] is None
    assert s["ollama"] == {
        "url": "http://127.0.0.1:11434",
        "local": True,
        "url_invalid": False,
        "model": None,
        "configured": False,
    }
    assert '"api_key":"' not in r.text and 'key":"' not in r.text
    assert s["custom"]["api_key_saved"] is False


def test_catalogo_modelli_con_prezzi(client):
    r = client.get("/api/providers")
    assert r.status_code == 200
    dati = r.json()
    assert [p["id"] for p in dati["providers"]] == ["gemini", "openai", "anthropic"]
    ant = next(p for p in dati["providers"] if p["id"] == "anthropic")
    haiku = ant["models"][0]
    assert haiku == {
        "id": "claude-haiku-5-5",
        "label": "Claude Haiku 5.5",
        "input_price": 0.10,
        "output_price": 0.50,
    }
    for pid, modelli in CATALOG.items():
        assert default_model(pid) == modelli[0].id


# ---------- Criterio 1: una chiave valida si salva e il benvenuto non compare più ----------


@pytest.mark.parametrize("provider", ["anthropic", "openai", "gemini"])
def test_chiave_valida_salvata_e_benvenuto_chiuso(app_e_client, provider):
    app, client = app_e_client
    t = usa(app, OK[provider])
    r = client.post("/api/key/test", json={"key": "  " + CHIAVE[provider] + "  "})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "provider": provider, "model": default_model(provider)}
    nessuna_chiave_in(r.text)
    assert len(t.chiamate) == 1  # una sola richiesta di prova, di pochi token

    path = cfgmod.config_path()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    salvato = tomllib.loads(path.read_text("utf-8"))["provider"]
    assert salvato["api_key"] == CHIAVE[provider]  # spazi attorno tolti
    assert salvato["key_provider"] == provider and salvato["name"] == provider
    assert not list(path.parent.glob(".config-*.tmp"))  # scrittura atomica

    s = client.get("/api/config/status")
    assert s.json()["configured"] is True  # la finestra di benvenuto non compare più
    assert s.json()["key_saved"] is True and s.json()["key_provider"] == provider
    nessuna_chiave_in(s.text)


def test_chiave_valida_resta_dopo_il_riavvio(tmp_path):
    app = create_app(frontend_dist=tmp_path / "x")
    with TestClient(app, headers=STESSA_ORIGINE) as c:
        app.state.provider_transport = FintoTrasporto(ok_openai())
        assert c.post("/api/key/test", json={"key": K_OAI}).status_code == 200
    app2 = create_app(frontend_dist=tmp_path / "x")
    with TestClient(app2, headers=STESSA_ORIGINE) as c2:
        s = c2.get("/api/config/status").json()
        assert s["configured"] is True and s["active_provider"] == "openai"


def test_chiave_con_prefisso_sconosciuto_chiede_il_provider(app_e_client):
    app, client = app_e_client
    prima = config_bytes()
    r = client.post("/api/key/test", json={"key": K_ALTRA})
    assert r.status_code == 400 and r.json()["detail"] == {"error": "unknown_provider"}
    assert config_bytes() == prima
    # Menu di riserva: l'utente sceglie il provider.
    usa(app, ok_gemini())
    r = client.post("/api/key/test", json={"key": K_ALTRA, "provider": "gemini"})
    assert r.status_code == 200 and r.json()["provider"] == "gemini"


def test_modello_scelto_e_modello_sconosciuto(app_e_client):
    app, client = app_e_client
    t = usa(app, ok_anthropic())
    r = client.post("/api/key/test", json={"key": K_ANT, "model": "claude-sonnet-5-5"})
    assert r.status_code == 200 and r.json()["model"] == "claude-sonnet-5-5"
    assert t.chiamate[0]["body"]["model"] == "claude-sonnet-5-5"
    prima = config_bytes()
    r = client.post("/api/key/test", json={"key": K_ANT, "model": "../../etc"})
    assert r.status_code == 400 and r.json()["detail"] == {"error": "invalid_model"}
    assert config_bytes() == prima


# ---------- Criterio 2: una chiave errata dà un errore chiaro e non scrive nulla ----------

CASI_ERRORE = [
    ("anthropic", errore(401, "authentication_error", "invalid x-api-key"), "invalid_key"),
    ("anthropic", errore(402, "billing_error", "billing"), "quota"),
    ("anthropic", errore(400, "invalid_request_error", "Your credit balance is too low"), "quota"),
    ("anthropic", errore(429, "rate_limit_error", "slow down"), "rate_limited"),
    ("anthropic", errore(404, "not_found_error", "model"), "model_not_found"),
    ("anthropic", errore(529, "overloaded_error", "overloaded"), "unavailable"),
    (
        "openai",
        errore(401, "invalid_request_error", "Incorrect API key", "invalid_api_key"),
        "invalid_key",
    ),
    ("openai", errore(429, "insufficient_quota", "quota", "insufficient_quota"), "quota"),
    ("openai", errore(429, "billing", "no credits", "credit_balance_exhausted"), "quota"),
    ("openai", errore(429, "rate_limit_error", "slow", "slow_down"), "rate_limited"),
    (
        "openai",
        errore(404, "invalid_request_error", "missing", "model_not_found"),
        "model_not_found",
    ),
    ("openai", errore(403, "", "Country not supported"), "forbidden"),
    ("openai", errore(503, "service_unavailable_error", "overloaded"), "unavailable"),
    ("gemini", errore(400, "", "API key not valid. Please pass a valid API key."), "invalid_key"),
    ("gemini", errore(401, "", "unauthenticated"), "invalid_key"),
    ("gemini", errore(403, "", "Your API key was reported as leaked"), "forbidden"),
    ("gemini", errore(429, "", "Resource has been exhausted (e.g. check quota)."), "quota"),
    ("gemini", errore(404, "", "models/x is not found"), "model_not_found"),
    ("gemini", HttpResponse(500, None), "unavailable"),
]


@pytest.mark.parametrize("provider,risposta,tipo", CASI_ERRORE)
def test_chiave_errata_errore_chiaro_e_nessuna_scrittura(
    app_e_client, caplog, provider, risposta, tipo
):
    app, client = app_e_client
    usa(app, risposta)
    prima = config_bytes()
    caplog.set_level(logging.DEBUG)
    r = client.post("/api/key/test", json={"key": CHIAVE[provider]})
    assert r.status_code in (400, 502)
    assert r.json() == {"detail": {"error": tipo}}  # niente corpo del provider, niente chiave
    assert config_bytes() == prima  # byte per byte identico
    nessuna_chiave_in(r.text)
    nessuna_chiave_in(caplog.text)
    assert client.get("/api/config/status").json()["configured"] is False


@pytest.mark.parametrize(
    "errore_rete,tipo",
    [
        ("network", "network"),
        ("timeout", "timeout"),
        ("refused", "network"),
        ("redirect", "redirect"),
    ],
)
def test_rete_assente_errore_chiaro(app_e_client, errore_rete, tipo):
    app, client = app_e_client
    usa(app, TransportError(errore_rete))
    prima = config_bytes()
    r = client.post("/api/key/test", json={"key": K_OAI})
    assert r.status_code == 502 and r.json()["detail"] == {"error": tipo}
    assert config_bytes() == prima


def test_eccezione_inattesa_del_trasporto_non_da_500(app_e_client):
    app, client = app_e_client
    usa(app, HttpResponse(200, {"forma": "inattesa"}))
    prima = config_bytes()
    r = client.post("/api/key/test", json={"key": K_OAI})
    assert r.status_code == 502 and r.json()["detail"] == {"error": "bad_response"}
    assert config_bytes() == prima


@pytest.mark.parametrize(
    "corpo",
    [
        {"key": ""},
        {"key": "   "},
        {"key": "sk-" + "a" * 100_000},
        {"key": K_OAI + "\x00"},
        {"key": "sk-" + "\x00" * 20},
        {"key": K_OAI[:10] + "\r\nX-Evil: 1" + CORPO},
        {"key": K_OAI + "‮"},
        {"key": "sk-" + "é" * 30},
        {"key": 12345},
        {"key": ["sk-" + CORPO]},
        {"key": None, "provider": 3},
        {"key": K_OAI, "provider": "openrouter"},
        {"key": K_OAI, "model": "\x00"},
    ],
)
def test_input_anomali_nessun_500_nessuna_scrittura(app_e_client, corpo):
    app, client = app_e_client
    t = usa(app, ok_openai())
    prima = config_bytes()
    r = client.post("/api/key/test", json=corpo)
    assert r.status_code in (400, 422), r.text
    assert config_bytes() == prima
    assert t.chiamate == []  # nessuna richiesta al provider
    nessuna_chiave_in(r.text)


def test_corpo_non_json_o_assente(client):
    prima = config_bytes()
    for dati in (b"\xff\xfe\x00", b"{", b""):
        r = client.post("/api/key/test", content=dati, headers={"Content-Type": "application/json"})
        assert r.status_code in (400, 422)
    assert config_bytes() == prima


def test_prova_della_chiave_salvata_senza_chiave(client):
    r = client.post("/api/key/test", json={})
    assert r.status_code == 400 and r.json()["detail"] == {"error": "no_key"}


def test_prova_della_chiave_salvata(app_e_client):
    app, client = app_e_client
    usa(app, ok_anthropic())
    assert client.post("/api/key/test", json={"key": K_ANT}).status_code == 200
    prima = config_bytes()
    t = usa(app, ok_anthropic())
    r = client.post("/api/key/test", json={})  # «Test key»
    assert r.status_code == 200 and r.json()["provider"] == "anthropic"
    assert t.chiamate[0]["headers"]["Authorization"] == f"Bearer {K_ANT}"
    assert config_bytes() == prima  # una prova della chiave salvata non riscrive il file
    # Chiave salvata diventata non valida: errore, il file resta com'è.
    usa(app, errore(401, "authentication_error"))
    r = client.post("/api/key/test", json={})
    assert r.json()["detail"] == {"error": "invalid_key"}
    assert config_bytes() == prima


def test_sostituzione_fallita_non_tocca_la_chiave_salvata(app_e_client):
    app, client = app_e_client
    usa(app, ok_anthropic())
    client.post("/api/key/test", json={"key": K_ANT})
    prima = config_bytes()
    usa(app, errore(401, "invalid_api_key"))
    r = client.post("/api/key/test", json={"key": K_OAI})  # «Replace key» con chiave errata
    assert r.status_code == 400
    assert config_bytes() == prima
    assert client.get("/api/config/status").json()["key_provider"] == "anthropic"


def test_remove_key(app_e_client):
    app, client = app_e_client
    usa(app, ok_gemini())
    client.post("/api/key/test", json={"key": K_GEM})
    r = client.delete("/api/key")
    assert r.status_code == 200
    assert r.json()["key_saved"] is False and r.json()["configured"] is False
    assert K_GEM not in cfgmod.config_path().read_text("utf-8")


# ---------- Criterio 3: la chiave non compare mai ----------


def test_chiave_registrata_nel_filtro_prima_dell_uso_anche_se_fallisce(app_e_client):
    app, client = app_e_client
    visti = []

    class Spia(FintoTrasporto):
        def request(self, *a, **k):
            # Al momento della richiesta la chiave è già oscurata dal filtro dei log.
            visti.append(logging_filter.redact(f"chiave {K_OAI}"))
            return super().request(*a, **k)

    app.state.provider_transport = Spia(errore(401))
    client.post("/api/key/test", json={"key": K_OAI})
    assert visti == ["chiave [REDACTED]"]
    assert K_OAI in logging_filter._known_secrets  # resta registrata anche dopo l'errore
    # Anche una chiave rifiutata per il formato viene registrata.
    strana = "qq" + CORPO + "\x01"
    client.post("/api/key/test", json={"key": strana})
    assert strana in logging_filter._known_secrets


def test_chiave_mai_in_log_risposte_o_errori(app_e_client, caplog):
    """Percorso completo con log al livello più dettagliato: la chiave non compare mai."""
    app, client = app_e_client
    caplog.set_level(logging.DEBUG)
    testi = []
    for k, risposta in ((K_OAI, errore(401)), (K_OAI, ok_openai())):
        usa(app, risposta)
        testi.append(client.post("/api/key/test", json={"key": k}).text)
    testi.append(client.post("/api/key/test", json={}).text)
    testi.append(client.get("/api/config/status").text)
    testi.append(client.put("/api/settings", json={"batch_size": 12}).text)
    testi.append(client.get("/openapi.json").text)
    usa(app, TransportError("network"))
    testi.append(client.post("/api/key/test", json={}).text)
    # Un log che citi la chiave per sbaglio viene comunque oscurato.
    logging.getLogger("selecta.test").warning("errore con %s", K_OAI)
    for t in testi + [caplog.text]:
        nessuna_chiave_in(t)


def test_eccezioni_e_repr_senza_chiave():
    t = FintoTrasporto(errore(401))
    for cls, k in ((AnthropicProvider, K_ANT), (OpenAIProvider, K_OAI), (GeminiProvider, K_GEM)):
        p = cls(k, "m", t)
        assert k not in repr(p) and k not in str(vars(p).get("model"))
        with pytest.raises(ProviderError) as exc:
            p.test_connection()
        assert k not in str(exc.value) and k not in repr(exc.value)
        # Nessuna eccezione della libreria agganciata (né causa né contesto visibile).
        err = exc.value
        assert err.__cause__ is None and (err.__context__ is None or err.__suppress_context__)
    cfg = cfgmod.Config()
    cfg.provider.api_key = K_OAI
    assert K_OAI not in repr(cfg)


def test_intestazioni_e_url_dei_provider():
    """La chiave viaggia solo nell'intestazione: mai nell'URL (Gemini: x-goog-api-key)."""
    t = FintoTrasporto(ok_gemini())
    GeminiProvider(K_GEM, "gemini-2.5-flash-lite", t).test_connection()
    c = t.chiamate[0]
    assert c["url"] == (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        "gemini-2.5-flash-lite:generateContent"
    )
    assert "key=" not in c["url"] and K_GEM not in c["url"]
    assert c["headers"] == {"x-goog-api-key": K_GEM}
    assert K_GEM not in json.dumps(c["body"])

    t = FintoTrasporto(ok_openai())
    OpenAIProvider(K_OAI, "gpt-6-luna", t).test_connection()
    c = t.chiamate[0]
    assert c["url"] == "https://api.openai.com/v1/chat/completions"
    assert c["headers"] == {"Authorization": f"Bearer {K_OAI}"}
    assert c["body"]["max_completion_tokens"] <= 16  # richiesta di prova di pochi token

    t = FintoTrasporto(ok_anthropic())
    AnthropicProvider(K_ANT, "claude-haiku-5-5", t).test_connection()
    c = t.chiamate[0]
    assert c["url"] == "https://api.anthropic.com/v1/messages"
    assert c["headers"]["Authorization"] == f"Bearer {K_ANT}"
    assert "anthropic-version" in c["headers"]
    assert c["body"]["max_tokens"] <= 16
    for c in t.chiamate:
        assert c["timeout"] and c["timeout"] <= 30


def test_nessun_file_di_test_contiene_chiavi_letterali():
    """Le chiavi finte dei test sono costruite a runtime: nessun letterale nel sorgente."""
    sorgente = open(__file__, encoding="utf-8").read()
    for k in TUTTE:
        assert k not in sorgente


# ---------- evaluate(): richiesta strutturata e lettura della risposta ----------


@pytest.mark.parametrize(
    "cls,chiave,risposta,tok",
    [
        (AnthropicProvider, K_ANT, ok_anthropic('{"best": 1}'), (12, 3)),
        (OpenAIProvider, K_OAI, ok_openai('```json\n{"best": 1}\n```'), (20, 4)),
        (GeminiProvider, K_GEM, ok_gemini('{"best": 1}'), (30, 5)),
    ],
    ids=["anthropic", "openai", "gemini"],
)
def test_evaluate_cloud(cls, chiave, risposta, tok):
    t = FintoTrasporto(risposta)
    ev = cls(chiave, "m", t).evaluate([JPEG, JPEG], "Pick the best photo. Reply in JSON.")
    assert ev.data == {"best": 1}
    assert (ev.input_tokens, ev.output_tokens) == tok
    corpo = json.dumps(t.chiamate[0]["body"])
    assert corpo.count(base64.b64encode(JPEG).decode()) == 2  # due anteprime in base64
    assert "Pick the best photo" in corpo


def test_evaluate_risposta_non_json():
    ev = OpenAIProvider(K_OAI, "m", FintoTrasporto(ok_openai("not json"))).evaluate([], "x")
    assert ev.text == "not json" and ev.data is None


# ---------- Criterio 4: Ollama verifica servizio e modello senza chiave ----------

TAGS = HttpResponse(
    200, {"models": [{"name": "llava:13b", "model": "llava:13b"}, {"name": "moondream:latest"}]}
)
SHOW_VISION = HttpResponse(200, {"capabilities": ["completion", "vision"], "license": "x"})


def test_ollama_servizio_e_modello_ok_senza_chiave(app_e_client):
    app, client = app_e_client
    t = usa(app, TAGS, SHOW_VISION)
    r = client.post(
        "/api/ollama/test", json={"url": "http://127.0.0.1:11434", "model": "llava:13b"}
    )
    assert r.status_code == 200, r.text
    assert r.json() == {
        "ok": True,
        "url": "http://127.0.0.1:11434",
        "model": "llava:13b",
        "local": True,
        "vision": True,
    }
    assert [c["url"] for c in t.chiamate] == [
        "http://127.0.0.1:11434/api/tags",
        "http://127.0.0.1:11434/api/show",
    ]
    for c in t.chiamate:
        assert c["headers"] == {}  # nessuna chiave, nessuna intestazione di autenticazione
        assert c["timeout"] <= 10
    s = client.get("/api/config/status").json()
    assert s["configured"] is True and s["active_provider"] == "ollama"
    assert s["key_saved"] is False
    assert s["ollama"]["model"] == "llava:13b"


def test_ollama_nome_senza_tag_equivale_a_latest(app_e_client):
    app, client = app_e_client
    usa(app, TAGS, HttpResponse(200, {}))
    r = client.post(
        "/api/ollama/test", json={"url": "http://localhost:11434/", "model": "moondream"}
    )
    assert r.status_code == 200 and r.json()["vision"] is None  # capacità non dichiarate


@pytest.mark.parametrize(
    "risposte,tipo",
    [
        ((TAGS,), "model_not_found"),
        ((TransportError("refused"),), "unreachable"),
        ((TransportError("timeout"),), "unreachable"),
        ((TransportError("network"),), "unreachable"),
        ((TransportError("redirect"),), "redirect"),
        ((HttpResponse(500, None),), "unreachable"),
        ((HttpResponse(200, ["non", "un", "oggetto"]),), "bad_response"),
        ((HttpResponse(200, {"models": "x"}),), "bad_response"),
    ],
)
def test_ollama_errori(app_e_client, risposte, tipo):
    app, client = app_e_client
    usa(app, *risposte)
    prima = config_bytes()
    r = client.post("/api/ollama/test", json={"url": "http://127.0.0.1:11434", "model": "qwen-vl"})
    assert r.status_code in (400, 502)
    assert r.json()["detail"] == {"error": tipo, "local": True}
    assert config_bytes() == prima


def test_ollama_non_restituisce_il_corpo_del_servizio(app_e_client):
    app, client = app_e_client
    usa(app, HttpResponse(200, {"models": [{"name": "SEGRETO-DEL-SERVIZIO"}]}))
    r = client.post("/api/ollama/test", json={"url": "http://127.0.0.1:11434", "model": "llava"})
    assert "SEGRETO-DEL-SERVIZIO" not in r.text


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "ftp://127.0.0.1:11434",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "127.0.0.1:11434",
        "http://user:pass@127.0.0.1:11434",
        "http://user@127.0.0.1:11434",
        "http://127.0.0.1:11434/api?x=1",
        "http://127.0.0.1:11434/#f",
        "http://127.0.0.1:11434/altro",
        "http://127.0.0.1:99999",
        "http://127.0.0.1:abc",
        "http://127.0.0.1\x00:11434",
        "http://127.0.0.1:11434\r\nHost: x",
        "http://[::1",
        "http:///",
        "http://" + "a" * 3000,
    ],
)
def test_ollama_indirizzi_rifiutati(app_e_client, url):
    app, client = app_e_client
    t = usa(app, TAGS)
    prima = config_bytes()
    r = client.post("/api/ollama/test", json={"url": url, "model": "llava"})
    assert r.status_code == 400 and r.json()["detail"] == {"error": "invalid_url"}
    assert t.chiamate == [] and config_bytes() == prima


@pytest.mark.parametrize("modello", ["", " ", "a" * 300, "llava\x00", "../x", "llava 13b", "-x"])
def test_ollama_modelli_rifiutati(app_e_client, modello):
    app, client = app_e_client
    t = usa(app, TAGS)
    r = client.post("/api/ollama/test", json={"url": "http://127.0.0.1:11434", "model": modello})
    assert r.status_code == 400 and r.json()["detail"]["error"] == "invalid_model"
    assert t.chiamate == []


def test_ollama_indirizzo_non_locale_segnalato(app_e_client):
    app, client = app_e_client
    usa(app, TAGS, SHOW_VISION)
    r = client.post(
        "/api/ollama/test",
        # indirizzo fuori dal PC: va confermato (vedi test_fase6_correzioni)
        json={"url": "https://192.168.1.20:11434", "model": "llava:13b", "allow_remote": True},
    )
    assert r.status_code == 200 and r.json()["local"] is False  # l'interfaccia avvisa
    assert client.get("/api/config/status").json()["ollama"]["local"] is False


def test_validazione_indirizzo_ollama():
    assert validate_ollama_url("http://127.0.0.1:11434/") == ("http://127.0.0.1:11434", True)
    assert validate_ollama_url("http://[::1]:11434") == ("http://[::1]:11434", True)
    assert validate_ollama_url("HTTP://LocalHost:11434")[1] is True
    assert validate_ollama_url("http://127.5.0.1:8080")[1] is True
    assert validate_ollama_url("http://ollama.lan:11434")[1] is False
    assert validate_ollama_url("http://10.0.0.5")[1] is False
    with pytest.raises(OllamaUrlError) as exc:
        validate_ollama_url("http://utente:segreto@127.0.0.1:11434")
    assert "segreto" not in str(exc.value)


def test_ollama_evaluate():
    t = FintoTrasporto(
        HttpResponse(
            200, {"message": {"content": '{"best": 2}'}, "prompt_eval_count": 7, "eval_count": 2}
        )
    )
    ev = OllamaProvider("http://127.0.0.1:11434", "llava", t).evaluate([JPEG], "json please")
    assert ev.data == {"best": 2} and ev.input_tokens == 7
    corpo = t.chiamate[0]["body"]
    assert corpo["stream"] is False and corpo["messages"][0]["images"] == [
        base64.b64encode(JPEG).decode()
    ]


# ---------- Trasporto reale contro un server finto locale ----------


class _Gestore(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):  # nessun log del server finto
        pass

    def _rispondi(self):
        if self.path.startswith("/redirect"):
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/altrove")
            self.end_headers()
        elif self.path.startswith("/lento"):
            threading.Event().wait(2)
            self.send_response(200)
            self.end_headers()
        elif self.path.startswith("/errore"):
            corpo = json.dumps({"error": {"message": "bad"}}).encode()
            self.send_response(401)
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)
        else:
            corpo = b'{"models": []}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

    do_GET = _rispondi
    do_POST = _rispondi


@pytest.fixture
def server_finto():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Gestore)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def test_trasporto_reale_non_segue_i_reindirizzamenti(server_finto):
    t = UrllibTransport(use_proxy=False)
    with pytest.raises(TransportError) as exc:
        t.request("GET", server_finto + "/redirect", {}, None, 2)
    assert exc.value.kind == "redirect"
    assert "127.0.0.1" not in str(exc.value)  # nessun URL nel messaggio


def test_trasporto_reale_timeout_e_errori(server_finto):
    t = UrllibTransport(use_proxy=False)
    with pytest.raises(TransportError) as exc:
        t.request("GET", server_finto + "/lento", {}, None, 0.3)
    assert exc.value.kind == "timeout"
    r = t.request("POST", server_finto + "/errore", {"x-goog-api-key": K_GEM}, {"a": 1}, 2)
    assert r.status == 401 and r.data == {"error": {"message": "bad"}}
    assert t.request("GET", server_finto + "/", {}, None, 2).data == {"models": []}


def test_trasporto_reale_servizio_spento():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        porta = s.getsockname()[1]  # porta libera: nessuno in ascolto dopo la chiusura
    t = UrllibTransport(use_proxy=False)
    with pytest.raises(TransportError) as exc:
        t.request("GET", f"http://127.0.0.1:{porta}/api/tags", {}, None, 2)
    assert exc.value.kind in ("refused", "network")
    assert str(porta) not in str(exc.value)


def test_ollama_reale_reindirizzamento_non_seguito(app_e_client, server_finto):
    app, client = app_e_client
    app.state.provider_transport = None  # trasporto reale, verso il server finto locale
    r = client.post("/api/ollama/test", json={"url": server_finto, "model": "llava"})
    assert r.json()["detail"]["error"] == "model_not_found"  # /api/tags risponde senza modelli


# ---------- Impostazioni ----------


def test_impostazioni_provider_attivo_e_lotti(app_e_client):
    app, client = app_e_client
    # Senza chiave non si può attivare un provider cloud; senza Ollama provato nemmeno quello.
    assert client.put("/api/settings", json={"active_provider": "openai"}).json()["detail"] == {
        "error": "no_key"
    }
    r = client.put("/api/settings", json={"active_provider": "ollama"})
    assert r.json()["detail"] == {"error": "ollama_not_configured"}

    usa(app, ok_openai())
    client.post("/api/key/test", json={"key": K_OAI})
    usa(app, TAGS, SHOW_VISION)
    client.post("/api/ollama/test", json={"url": "http://127.0.0.1:11434", "model": "llava:13b"})
    assert client.get("/api/config/status").json()["active_provider"] == "ollama"

    r = client.put("/api/settings", json={"active_provider": "openai"})
    assert r.status_code == 200 and r.json()["active_provider"] == "openai"
    assert r.json()["configured"] is True
    r = client.put("/api/settings", json={"active_provider": "anthropic"})  # chiave di openai
    assert r.json()["detail"] == {"error": "no_key"}
    r = client.put("/api/settings", json={"model": "gpt-6.1-sol"})
    assert r.status_code == 200 and r.json()["model"] == "gpt-6.1-sol"
    r = client.put("/api/settings", json={"model": "claude-haiku-5-5"})  # altro provider
    assert r.json()["detail"] == {"error": "invalid_model"}
    r = client.put("/api/settings", json={"batch_size": 12})
    assert r.status_code == 200 and r.json()["batch_size"] == 12
    for valore in (0, -1, 51, 2**70, True, "12", 1.5):
        prima = config_bytes()
        r = client.put("/api/settings", json={"batch_size": valore})
        assert r.status_code in (400, 422)
        assert config_bytes() == prima
    r = client.put("/api/settings", json={"api_key": K_ANT})  # la chiave non passa da qui
    assert r.status_code == 422
    nessuna_chiave_in(r.text)
    # Il provider attivo resta OpenAI e la chiave è ancora salvata.
    s = client.get("/api/config/status").json()
    assert s["active_provider"] == "openai" and s["key_saved"] is True


def test_config_toml_illeggibile_non_si_sovrascrive(app_e_client):
    app, client = app_e_client
    path = cfgmod.config_path()
    path.write_text("[provider\nrotto", encoding="utf-8")
    prima = config_bytes()
    usa(app, ok_openai())
    r = client.post("/api/key/test", json={"key": K_OAI})
    assert r.status_code == 409 and r.json()["detail"] == {"error": "config_invalid"}
    assert config_bytes() == prima


# ---------- Protezione CSRF su ogni endpoint nuovo ----------

ENDPOINT = [
    ("get", "/api/config/status", None),
    ("get", "/api/providers", None),
    ("post", "/api/key/test", {"key": "sk-" + CORPO}),
    ("delete", "/api/key", None),
    ("post", "/api/ollama/test", {"url": "http://127.0.0.1:11434", "model": "llava"}),
    ("put", "/api/settings", {"batch_size": 5}),
]


@pytest.mark.parametrize("metodo,url,corpo", ENDPOINT)
@pytest.mark.parametrize(
    "intestazioni",
    [
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
    ],
)
def test_cross_site_403(tmp_path, metodo, url, corpo, intestazioni):
    app = create_app(frontend_dist=tmp_path / "x")
    with TestClient(app) as c:
        t = FintoTrasporto(ok_openai())
        app.state.provider_transport = t
        prima = config_bytes()
        kwargs = {"headers": intestazioni}
        if corpo is not None:
            kwargs["json"] = corpo
        r = (
            getattr(c, metodo)(url, **kwargs)
            if corpo is None
            else c.request(metodo.upper(), url, **kwargs)
        )
        assert r.status_code == 403
        assert t.chiamate == [] and config_bytes() == prima


# ---------- config.toml esistenti: sezione [ollama] aggiunta senza toccare nulla ----------

CONFIG_FASE5 = """# scritto a mano
[app]
port = 8123
language = "en"

[provider]
name = "anthropic"
api_key = "chiave-finta-di-prova"
model = ""
endpoint = ""

[analysis]
thumb_size = 1024
batch_size = 10
"""


def test_config_esistente_riceve_ollama_senza_cambiare_i_valori():
    path = cfgmod.config_path()
    path.write_text(CONFIG_FASE5, encoding="utf-8")
    os.chmod(path, 0o600)
    cfg = cfgmod.load_config()
    testo = path.read_text("utf-8")
    assert testo.startswith(CONFIG_FASE5)  # nulla di ciò che c'era cambia
    letto = tomllib.loads(testo)
    assert letto["ollama"] == {"url": "http://127.0.0.1:11434", "model": ""}
    assert "key_provider" not in letto["provider"]  # facoltativo: [provider] non si tocca
    # Senza key_provider la chiave appartiene al provider attivo (se cloud).
    assert cfg.key_owner == "anthropic" and cfg.configured
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    prima = path.read_bytes()
    cfgmod.load_config()
    assert path.read_bytes() == prima  # seconda lettura: nulla da aggiungere


def test_config_valori_ollama_sbagliati_tornano_ai_predefiniti():
    path = cfgmod.config_path()
    path.write_text('[ollama]\nurl = 5\nmodel = ["x"]\n', encoding="utf-8")
    cfg = cfgmod.load_config()
    assert cfg.ollama == cfgmod.OllamaConfig()
