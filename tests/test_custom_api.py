"""Integrazione del provider Custom API (contratto della card Custom API provider)."""

from __future__ import annotations

import tomllib

import pytest
from fastapi.testclient import TestClient

from selecta import config as cfgmod
from selecta import db as dbmod
from selecta.app import create_app
from selecta.evaluation import cost_of
from selecta.providers.custom import (
    custom_cache_namespace,
    make_custom_provider,
)
from selecta.providers.http import HttpResponse
from selecta.urls import ServiceUrlError, validate_custom_origin


class FakeTransport:
    def __init__(self):
        self.calls = []

    def request(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": headers, "body": body})
        if url.endswith("/models"):
            return HttpResponse(200, {"data": [{"id": "model-b"}, {"id": "model-a"}]})
        if url.endswith("/api/tags"):
            return HttpResponse(200, {"models": [{"name": "model-b"}, {"name": "model-a"}]})
        if url.endswith("/chat/completions"):
            return HttpResponse(
                200,
                {
                    "choices": [{"message": {"content": "ok"}}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 2},
                },
            )
        if url.endswith("/messages"):
            return HttpResponse(
                200,
                {
                    "content": [{"type": "text", "text": "ok"}],
                    "usage": {"input_tokens": 3, "output_tokens": 2},
                },
            )
        if url.endswith("/api/chat"):
            return HttpResponse(
                200,
                {"message": {"content": "ok"}, "prompt_eval_count": 3, "eval_count": 2}
            )
        raise AssertionError(url)


@pytest.fixture
def custom_app_client(tmp_path):
    app = create_app(frontend_dist=tmp_path / "dist-assente")
    transport = FakeTransport()
    app.state.provider_transport = transport
    with TestClient(app, headers={"Sec-Fetch-Site": "same-origin"}) as client:
        yield app, client, transport


def test_custom_origin_rejects_paths_and_sensitive_parts():
    origin = "http://127.0.0.1:11434"
    assert validate_custom_origin(origin) == (origin, True)
    assert validate_custom_origin(origin + "/v1/", allow_legacy_path=True) == (origin, True)
    for value in (
        origin + "/v1",
        "http://user:pass@127.0.0.1:11434/v1",
        origin + "/v1?x=1",
        origin + "/v1#fragment",
        "ftp://127.0.0.1:11434/v1",
        "http://127.0.0.1:11434/v 1",
    ):
        with pytest.raises(ServiceUrlError):
            validate_custom_origin(value)


@pytest.mark.parametrize(
    "kind,list_path,inference_path",
    [
        ("openai", "/v1/models", "/v1/chat/completions"),
        ("anthropic", "/v1/models", "/v1/messages"),
        ("ollama", "/api/tags", "/api/chat"),
    ],
)
def test_custom_types_use_automatic_paths(custom_app_client, kind, list_path, inference_path):
    _, client, transport = custom_app_client
    body = {
        "endpoint": "http://127.0.0.1:11434",
        "type": kind,
        "api_key": "secret",
    }
    response = client.post("/api/custom/test", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["models"] == ["model-a", "model-b"]
    assert transport.calls[-1]["url"].endswith(list_path)
    saved = client.post(
        "/api/custom/save",
        json={**body, "model": "model-a", "input_price": 2, "output_price": 4},
    )
    assert saved.status_code == 200, saved.text
    assert transport.calls[-1]["url"].endswith(list_path)
    provider = make_custom_provider(
        "http://127.0.0.1:11434", kind, "secret", "model-a", transport
    )
    provider.evaluate([b"jpeg"], "prompt")
    assert transport.calls[-1]["url"].endswith(inference_path)
    assert provider.name == "custom" and provider.local is True


def test_test_does_not_save_and_save_persists_custom_without_key_in_status(custom_app_client):
    app, client, transport = custom_app_client
    path = cfgmod.config_path()
    before = path.read_bytes()
    body = {
        "endpoint": "http://127.0.0.1:11434",
        "type": "openai",
        "api_key": "secret",
    }
    assert client.post("/api/custom/test", json=body).status_code == 200
    assert path.read_bytes() == before
    response = client.post(
        "/api/custom/save",
        json={**body, "model": "model-a", "input_price": "2.5", "output_price": 0},
    )
    assert response.status_code == 200, response.text
    assert "secret" not in response.text
    status = client.get("/api/config/status").json()
    assert status["active_provider"] == "custom" and status["configured"] is True
    assert status["custom"]["configured"] is True
    assert status["custom"]["api_key_saved"] is True
    raw = tomllib.loads(path.read_text())
    assert raw["custom"]["api_key"] == "secret"
    assert raw["custom"]["input_price"] == 2.5
    assert raw["ollama"]["url"] == cfgmod.DEFAULT_OLLAMA_URL


def test_custom_validation_errors_do_not_touch_config_or_network(custom_app_client):
    _, client, transport = custom_app_client
    path = cfgmod.config_path()
    before = path.read_bytes()
    remote = {
        "endpoint": "https://example.com",
        "type": "openai",
        "api_key": "secret",
    }
    response = client.post("/api/custom/test", json=remote)
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "remote_not_confirmed"
    with_path = client.post(
        "/api/custom/test", json={**remote, "endpoint": remote["endpoint"] + "/v1"}
    )
    assert with_path.status_code == 400
    assert with_path.json()["detail"]["error"] == "invalid_url"
    assert transport.calls == []
    invalid = client.post(
        "/api/custom/save",
        json={
            "endpoint": "http://127.0.0.1:11434",
            "type": "openai",
            "model": "model-a",
            "input_price": -1,
        },
    )
    assert invalid.status_code == 400 and invalid.json()["detail"]["error"] == "invalid_price"
    assert transport.calls == [] and path.read_bytes() == before


def test_custom_key_omitted_reuses_saved_and_empty_clears(custom_app_client):
    _, client, _ = custom_app_client
    body = {
        "endpoint": "http://127.0.0.1:11434",
        "type": "openai",
        "api_key": "secret",
        "model": "model-a",
    }
    assert client.post("/api/custom/save", json=body).status_code == 200
    reused = client.post(
        "/api/custom/test",
        json={"endpoint": body["endpoint"], "type": "openai"},
    )
    assert reused.status_code == 200
    cleared = client.post(
        "/api/custom/save",
        json={**body, "api_key": "", "input_price": 0, "output_price": 0},
    )
    assert cleared.status_code == 200
    assert tomllib.loads(cfgmod.config_path().read_text())["custom"]["api_key"] == ""


def test_custom_prices_and_cache_namespace_are_provider_level(custom_app_client):
    app, _, _ = custom_app_client
    cfg = app.state.config
    cfg.custom_present = True
    cfg.custom.endpoint = "http://127.0.0.1:11434/v1"
    cfg.custom.type = "openai"
    cfg.custom.model = "model-a"
    cfg.custom.input_price = 2.0
    cfg.custom.output_price = 4.0
    assert cost_of("custom", "model-a", 1_000_000, 1_000_000, cfg=cfg) == 6.0
    # Anche Ollama legacy usa i valori provider-level dopo la migrazione, senza caso speciale.
    assert cost_of("ollama", "model-a", 1_000_000, 1_000_000, cfg=cfg) == 6.0
    one = custom_cache_namespace(cfg.custom.endpoint, "openai")
    legacy_other_path = custom_cache_namespace("http://127.0.0.1:11434/v2", "openai")
    assert one == legacy_other_path  # il path legacy viene normalizzato all'origin
    two = custom_cache_namespace("http://127.0.0.1:11435", "openai")
    assert one != two


def test_legacy_custom_path_is_normalized_in_status(custom_app_client):
    app, _, _ = custom_app_client
    cfg = app.state.config
    cfg.custom_present = True
    cfg.custom.endpoint = "http://127.0.0.1:11434/v1"
    cfg.custom.type = "openai"
    cfg.custom.model = "model-a"
    from selecta.settings_api import status_payload

    status = status_payload(cfg)
    assert status["custom"]["endpoint"] == "http://127.0.0.1:11434"
    assert status["custom"]["configured"] is True


def test_legacy_ollama_prefills_custom_without_migrating_on_load(custom_app_client):
    # La fixture ha già creato il file: sostituiamo la configurazione e ricarichiamo l'app.
    path = cfgmod.config_path()
    path.write_text(
        '[provider]\nname = "ollama"\n\n[ollama]\n'
        'url = "http://127.0.0.1:11434"\nmodel = "llava"\n',
        encoding="utf-8",
    )
    cfg = cfgmod.load_config()
    assert cfg.ollama.model == "llava" and not cfg.custom_present
    from selecta.settings_api import status_payload

    status = status_payload(cfg)
    assert status["custom"]["endpoint"] == "http://127.0.0.1:11434"
    assert status["custom"]["type"] == "ollama"
    assert status["custom"]["model"] == "llava"
    assert status["custom"]["configured"] is False
    assert "custom" not in tomllib.loads(path.read_text())


def test_v12_backfill_of_local_flag_is_idempotent(tmp_path):
    # Il backfill delle righe Ollama deve girare una volta sola: `init_db` richiama `_migrate`
    # a ogni avvio e non deve riscrivere tutta la storia locale a ogni avvio del server.
    conn = dbmod.connect(tmp_path / "v12.db")  # row_factory vera, come in produzione
    try:
        conn.executescript(dbmod._SCHEMA)
        conn.execute("INSERT INTO sessions (folder, eval_provider) VALUES ('/x', 'ollama')")
        conn.execute(
            "INSERT INTO ai_requests (session_id, provider, model, photos, outcome) "
            "VALUES (1, 'ollama', 'm', 1, 'ok')"
        )
        conn.execute("INSERT INTO decisions (session_id, choice, source) VALUES (1, 'keep', 'ai')")
        conn.execute(
            "INSERT INTO corrections (decision_id, provider, model, score) "
            "VALUES (1, 'ollama', 'm', 1)"
        )
        conn.commit()
        dbmod._migrate(conn)  # primo passaggio: le righe legacy diventano locali
        assert conn.execute("SELECT eval_local FROM sessions").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM ai_requests WHERE local = 1").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM corrections WHERE local = 1").fetchone()[0] == 1
        changes = conn.total_changes
        dbmod._migrate(conn)  # secondo passaggio, come a ogni avvio: nessuna scrittura
        assert conn.total_changes == changes
    finally:
        conn.close()
