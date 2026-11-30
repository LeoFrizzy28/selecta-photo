"""Selecta: assistente locale per selezionare foto con AI.

Backend locale (FastAPI + SQLite).
"""

from importlib.metadata import PackageNotFoundError, version

# Nome della distribuzione su PyPI (il pacchetto Python resta `selecta`).
DIST_NAME = "selecta-photo"

# Unica fonte: `version` in pyproject.toml, letta dai metadati installati (anche nell'eseguibile
# PyInstaller, che li include). Senza installazione (sorgenti copiati a mano) resta un segnaposto.
try:
    __version__ = version(DIST_NAME)
except PackageNotFoundError:  # pragma: no cover - solo fuori da un'installazione
    __version__ = "0.0.0+unknown"
