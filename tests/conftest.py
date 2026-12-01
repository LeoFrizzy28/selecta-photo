"""Fixture comuni: ogni test lavora in una cartella dati temporanea (mai quella reale)."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from platformdirs import user_data_dir

from selecta import browser, config, export, launcher, logging_filter

REAL_DATA_DIR = Path(user_data_dir(config.APP_NAME, appauthor=False)).resolve()
# Cartella delle applicazioni e tema delle icone reali, calcolati prima di ogni fixture.
REAL_APPLICATIONS = launcher.applications_dir().resolve()
REFRESH_MENUS = launcher.refresh_menus  # l'originale, per i test che lo provano con un finto PATH


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "real_commands: use the real export.open_in_file_manager and browser.run_command "
        "(only with a fake PATH)",
    )


@pytest.fixture(autouse=True)
def comandi_esterni_finti(request, monkeypatch):
    """Nessun xdg-open, Dolphin o browser veri durante i test: un processo esterno partito con
    la HOME finta resterebbe aperto e scriverebbe nella basetemp dopo la fine della suite.
    I test che provano queste funzioni con un PATH finto usano il marker `real_commands`."""
    if request.node.get_closest_marker("real_commands") is not None:
        return
    monkeypatch.setattr(export, "open_in_file_manager", lambda path: True)
    monkeypatch.setattr(browser, "run_command", lambda argv, env, wait=None: (True, "fake"))


@pytest.fixture(autouse=True)
def cartella_dati(tmp_path, monkeypatch):
    dati = tmp_path / "dati"
    monkeypatch.setenv(config.DATA_DIR_ENV, str(dati))
    # Rete di sicurezza: se un giorno la variabile non venisse letta, i test si fermano invece
    # di scrivere nella cartella dati reale dell'utente (config.toml con la chiave, database).
    attuale = config.data_dir().resolve()
    assert attuale.is_relative_to(tmp_path.resolve()) and attuale != REAL_DATA_DIR
    dati.rmdir()  # creata dal controllo: i test del primo avvio la vogliono assente
    # Home e cartelle XDG finte: la voce del menu (launcher.py) e le icone (desktop_icon.py) non
    # devono mai finire nella home reale.
    casa = tmp_path / "home"
    casa.mkdir()
    monkeypatch.setenv("HOME", str(casa))
    for var, sub in (
        ("XDG_DATA_HOME", ".local/share"),
        ("XDG_CONFIG_HOME", ".config"),
        ("XDG_CACHE_HOME", ".cache"),
    ):
        monkeypatch.setenv(var, str(casa / sub))
    # Rete di sicurezza: se la cartella delle applicazioni risolvesse fuori da tmp_path (o nella
    # home reale) i test si fermano prima di scrivere.
    menu = launcher.applications_dir().resolve()
    assert menu.is_relative_to(tmp_path.resolve()) and menu != REAL_APPLICATIONS
    assert not REAL_APPLICATIONS.is_relative_to(tmp_path.resolve())
    # Nessun update-desktop-database/kbuildsycoca vero durante i test.
    monkeypatch.setattr(launcher, "refresh_menus", lambda folder: None)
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
