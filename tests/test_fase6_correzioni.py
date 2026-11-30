"""Correzioni della Fase 6 dopo la revisione: un test per ogni problema segnalato.

Come in `test_fase6.py`: nessuna rete (trasporto simulato), chiavi finte costruite a runtime.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from selecta import config as cfgmod
from selecta import logging_filter
from selecta.app import create_app
from selecta.providers import AnthropicProvider
from selecta.providers.http import HttpResponse

RADICE = Path(__file__).resolve().parents[1]
CORPO = "Finta" + "0123456789abcdef" * 2
K_ANT = "sk-" + "ant-" + "api03-" + CORPO
K_OAI = "sk-" + "proj-" + CORPO
STESSA_ORIGINE = {"Sec-Fetch-Site": "same-origin"}


class FintoTrasporto:
    def __init__(self, *risposte):
        self.risposte = list(risposte)
        self.chiamate: list[dict] = []

    def request(self, method, url, headers, body, timeout):
        self.chiamate.append({"url": url, "headers": headers, "body": body})
        return self.risposte.pop(0) if len(self.risposte) > 1 else self.risposte[0]


def ok_anthropic():
    return HttpResponse(200, {"content": [{"type": "text", "text": "ok"}], "usage": {}})


def ok_openai():
    return HttpResponse(200, {"choices": [{"message": {"content": "ok"}}], "usage": {}})


TAGS = HttpResponse(200, {"models": [{"name": "llava:13b"}]})


@pytest.fixture
def app_e_client(tmp_path):
    app = create_app(frontend_dist=tmp_path / "x")
    with TestClient(app, headers=STESSA_ORIGINE) as client:
        app.state.provider_transport = FintoTrasporto(ok_anthropic())
        yield app, client


def usa(app, *risposte):
    t = FintoTrasporto(*risposte)
    app.state.provider_transport = t
    return t


# ---------- 1. Anthropic: intestazione Authorization (Fase 12) e versione con ripiego ----------


def test_anthropic_usa_authorization_bearer():
    t = FintoTrasporto(ok_anthropic())
    AnthropicProvider(K_ANT, "claude-haiku-5-5", t).test_connection()
    h = t.chiamate[0]["headers"]
    # Fase 12: `Authorization: Bearer` (x-api-key è «legacy» nella documentazione ufficiale).
    assert h["Authorization"] == f"Bearer {K_ANT}"
    assert "x-api-key" not in h  # la chiave viaggia in una sola intestazione
    assert "anthropic-workspace-id" not in h  # nessun workspace configurato
    assert h["anthropic-version"] in ("2026-10-21", "2023-06-01")


def test_anthropic_versione_rifiutata_riprova_con_2023_06_01():
    rifiuto = HttpResponse(
        400,
        {
            "type": "error",
            "error": {"type": "invalid_request_error", "message": "invalid anthropic-version"},
        },
    )
    t = FintoTrasporto(rifiuto, ok_anthropic())
    AnthropicProvider(K_ANT, "claude-haiku-5-5", t).test_connection()
    versioni = [c["headers"]["anthropic-version"] for c in t.chiamate]
    assert versioni == ["2026-10-21", "2023-06-01"]


# ---------- 2. Prefissi documentati nel repository e nel piano ----------


def test_prefissi_documentati():
    doc = RADICE / "docs" / "providers-and-keys.md"
    assert doc.is_file()
    testo = doc.read_text("utf-8")
    for prefisso in ("sk-ant-", "AIza", "sk-"):
        assert f"`{prefisso}`" in testo
    # Il codice rimanda a un documento che esiste davvero.
    init = (RADICE / "backend" / "selecta" / "providers" / "__init__.py").read_text("utf-8")
    assert "docs/providers-and-keys.md" in init
    assert "report della Fase 6" not in init


# ---------- 3. Remove key con Ollama configurato ----------


def test_remove_key_passa_a_ollama_se_configurato(app_e_client):
    app, client = app_e_client
    usa(app, TAGS, HttpResponse(200, {}))
    client.post("/api/ollama/test", json={"url": "http://127.0.0.1:11434", "model": "llava:13b"})
    usa(app, ok_openai())
    client.post("/api/key/test", json={"key": K_OAI})  # il cloud diventa attivo
    assert client.get("/api/config/status").json()["active_provider"] == "openai"
    s = client.delete("/api/key").json()
    assert s["active_provider"] == "ollama" and s["configured"] is True  # niente benvenuto
    # Al riavvio resta così.
    app2 = create_app(frontend_dist=Path("/nonexistent"))
    with TestClient(app2, headers=STESSA_ORIGINE) as c2:
        assert c2.get("/api/config/status").json()["configured"] is True


def test_remove_key_senza_ollama_mostra_il_benvenuto(app_e_client):
    app, client = app_e_client
    usa(app, ok_openai())
    client.post("/api/key/test", json={"key": K_OAI})
    s = client.delete("/api/key").json()
    assert s["configured"] is False


# ---------- Minori: filtro dei log limitato ----------


def test_filtro_dei_log_limitato():
    for i in range(1000):
        logging_filter.register_secret(f"segreto-{i:05d}-" + "x" * 20)
    assert len(logging_filter._known_secrets) <= logging_filter.MAX_SECRETS
    logging_filter.register_secret("y" * 5_000_000)
    assert "y" * 5_000_000 not in logging_filter._known_secrets
    assert all(len(s) <= logging_filter.MAX_SECRET_LENGTH for s in logging_filter._known_secrets)


def test_chiave_salvata_mai_dimenticata_dal_filtro():
    logging_filter.register_secret(K_ANT, pinned=True)
    for i in range(1000):
        logging_filter.register_secret(f"altro-{i:05d}-" + "z" * 20)
    assert logging_filter.redact(f"x {K_ANT}") == "x [REDACTED]"


def test_chiave_enorme_rifiutata_senza_registrarla(app_e_client):
    app, client = app_e_client
    t = usa(app, ok_openai())
    prima = cfgmod.config_path().read_bytes()
    enorme = "sk-" + "a" * 5_000_000
    r = client.post("/api/key/test", json={"key": enorme})
    assert r.status_code == 422 and len(r.content) < 2000
    assert enorme not in logging_filter._known_secrets
    assert t.chiamate == [] and cfgmod.config_path().read_bytes() == prima


# ---------- Minori: nessuna chiave finta negli id dei test ----------


def test_id_dei_test_senza_chiavi_finte():
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"]
        + [str(RADICE / "tests" / f) for f in ("test_fase6.py", "test_fase6_correzioni.py")],
        capture_output=True,
        text=True,
        cwd=RADICE,
        env={**os.environ, "PYTHONPATH": str(RADICE / "backend")},
        timeout=120,
    )
    assert out.returncode == 0, out.stdout[-2000:]
    assert "test_fase6.py::" in out.stdout
    for frammento in ("Finta", "AIza", "sk-"):
        assert frammento not in out.stdout


# ---------- Minori: i commenti di config.toml restano ----------

CONFIG_CON_COMMENTI = """# Il mio config, scritto a mano
[app]
port = 8123  # porta scelta da me
language = "en"

[provider]
# provider preferito
name = "gemini"
api_key = ""
model = ""

[analysis]
thumb_size = 1024
batch_size = 10  # lotti piccoli

[ollama]
url = "http://127.0.0.1:11434"  # predefinito
model = ""
"""


def _scrivi(testo):
    path = cfgmod.config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(testo, encoding="utf-8")
    os.chmod(path, 0o600)
    return path


def test_salvataggio_conserva_commenti_e_righe(app_e_client):
    app, client = app_e_client
    path = _scrivi(CONFIG_CON_COMMENTI)
    usa(app, ok_openai())
    assert client.post("/api/key/test", json={"key": K_OAI}).status_code == 200
    assert client.put("/api/settings", json={"batch_size": 12}).status_code == 200
    testo = path.read_text("utf-8")
    for riga in (
        "# Il mio config, scritto a mano",
        "port = 8123  # porta scelta da me",
        "# provider preferito",
        "batch_size = 12  # lotti piccoli",
        'url = "http://127.0.0.1:11434"  # predefinito',
    ):
        assert riga in testo, riga
    letto = tomllib.loads(testo)
    assert letto["provider"]["api_key"] == K_OAI and letto["provider"]["name"] == "openai"
    assert letto["provider"]["key_provider"] == "openai"
    assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_salvataggio_con_forma_non_riconosciuta_ripiega_sul_file_completo():
    path = _scrivi('provider = { name = "openai" }\n[app]\nport = 8123\n')
    cfg = cfgmod.Config()
    cfg.app.port = 8124
    cfgmod.save_config(cfg, path)
    assert cfgmod.load_config(path).app.port == 8124  # comunque valido e corretto


# ---------- Minori: indirizzo Ollama non locale va confermato ----------


def test_ollama_non_locale_richiede_conferma(app_e_client):
    app, client = app_e_client
    t = usa(app, TAGS, HttpResponse(200, {}))
    prima = cfgmod.config_path().read_bytes()
    corpo = {"url": "http://192.168.1.20:11434", "model": "llava:13b"}
    r = client.post("/api/ollama/test", json=corpo)
    assert r.status_code == 400
    assert r.json()["detail"] == {"error": "remote_not_confirmed", "local": False}
    assert t.chiamate == [] and cfgmod.config_path().read_bytes() == prima
    r = client.post("/api/ollama/test", json={**corpo, "allow_remote": True})
    assert r.status_code == 200 and r.json()["local"] is False


# ---------- Minori: URL con credenziali scritto a mano ----------


def test_url_ollama_non_valido_nel_file_segnalato(tmp_path):
    _scrivi(
        '[provider]\nname = "ollama"\n'
        '[ollama]\nurl = "http://io:segreto@127.0.0.1:11434"\nmodel = "llava"\n'
    )
    app = create_app(frontend_dist=tmp_path / "x")
    with TestClient(app, headers=STESSA_ORIGINE) as c:
        r = c.get("/api/config/status")
    s = r.json()
    assert s["ollama"]["url_invalid"] is True
    assert s["configured"] is False  # non utilizzabile: si chiede di reinserirlo
    assert "segreto" not in r.text


# ---------- Minori: chiave endpoint inutilizzata ----------


def test_endpoint_rimossa():
    assert "endpoint" not in {f.name for f in cfgmod.fields(cfgmod.ProviderConfig)}
    path = cfgmod.config_path()
    cfgmod.save_config(cfgmod.Config(), path)
    assert "endpoint" not in tomllib.loads(path.read_text("utf-8"))["provider"]


def test_endpoint_nei_file_esistenti_ignorata_senza_errori():
    path = _scrivi('[provider]\nname = "gemini"\nendpoint = "http://x"\n')
    cfg = cfgmod.load_config(path)
    cfg.app.port = 8125
    cfgmod.save_config(cfg, path)
    assert tomllib.loads(path.read_text("utf-8"))["provider"]["endpoint"] == "http://x"


# ---------- Avvio con config.toml non valido: messaggio chiaro, senza chiave ----------


def test_avvio_con_config_non_valido_esce_con_messaggio_chiaro(tmp_path, monkeypatch):
    from selecta import server

    monkeypatch.setenv("SELECTA_DATA_DIR", str(tmp_path))
    cfg = '[provider]\napi_key = "sk-FAKE-SEGRETA-0000" oops\n'
    (tmp_path / "config.toml").write_text(cfg)
    with pytest.raises(SystemExit) as exc:
        server.run()
    msg = str(exc.value)
    assert "Selecta cannot start" in msg and "config.toml" in msg
    assert "SEGRETA" not in msg
