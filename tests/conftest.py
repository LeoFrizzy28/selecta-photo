"""Fixture comuni: ogni test lavora in una cartella dati temporanea (mai quella reale)."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from platformdirs import user_data_dir

from selecta import config, logging_filter

REAL_DATA_DIR = Path(user_data_dir(config.APP_NAME, appauthor=False)).resolve()


@pytest.fixture(autouse=True)
def cartella_dati(tmp_path, monkeypatch):
    dati = tmp_path / "dati"
    monkeypatch.setenv(config.DATA_DIR_ENV, str(dati))
    # Rete di sicurezza: se un giorno la variabile non venisse letta, i test si fermano invece
    # di scrivere nella cartella dati reale dell'utente (config.toml con la chiave, database).
    attuale = config.data_dir().resolve()
    assert attuale.is_relative_to(tmp_path.resolve()) and attuale != REAL_DATA_DIR
    dati.rmdir()  # creata dal controllo: i test del primo avvio la vogliono assente
    yield dati
    logging_filter.clear_secrets()


# Fase 12: il controllo Origin usa l'Host e la porta reale della connessione. I client di prova
# si presentano come il browser (http://127.0.0.1:8000), non come «testserver».
TEST_BASE_URL = f"http://127.0.0.1:{config.DEFAULT_PORT}"
_init_originale = TestClient.__init__


@pytest.fixture(autouse=True)
def client_su_loopback(monkeypatch):
    def init(self, app, *args, **kwargs):
        if not args and "base_url" not in kwargs:
            kwargs["base_url"] = TEST_BASE_URL
        _init_originale(self, app, *args, **kwargs)

    monkeypatch.setattr(TestClient, "__init__", init)
