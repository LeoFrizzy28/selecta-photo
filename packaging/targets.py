"""Unica fonte dei dati dichiarati per ogni eseguibile (Fase 12).

Li usano il test di fumo (il valore reale misurato deve COINCIDERE con quello dichiarato), le
note di rilascio e i test (`tests/test_fase12.py` controlla che il workflow usi gli stessi
runner e le stesse versioni di Python). Il README va tenuto allineato a mano.

Python: la stessa patch (3.14.10) sui tre sistemi principali. Python 3.12 e 3.13 sono «solo
sicurezza»: setup-python non ha più build Windows e macOS delle patch nuove. Eccezione dichiarata:
macOS Intel resta su 3.13.17 perché rawpy 0.25.1 (l'ultima con wheel macOS x86_64) non ha wheel
per Python 3.14.

macOS minimo, misurato dal test di fumo sui comandi di caricamento Mach-O:
- arm64: **15.0**. Su macOS arm64 si usa opencv-python-headless 5.1.0.95 (`macosx_15_0_arm64`),
  l'unica wheel arm64 senza librerie GPL (scelta dell'utente, giro di correzione C3);
- Intel: **14.0** (numpy 2.5.5 e opencv-python-headless 5.0.0.93 `macosx_14_0_x86_64`).
"""

from __future__ import annotations

# Patch di Python dei tre sistemi principali (Windows, macOS arm64, Linux).
PYTHON_MAIN = "3.14.10"
# Eccezione: macOS Intel (rawpy 0.25.1 arriva fino a Python 3.13).
PYTHON_MACOS_INTEL = "3.13.17"

TARGETS: dict[str, dict[str, str]] = {
    "windows-x64": {
        "runner": "windows-2025",
        "python": PYTHON_MAIN,
        "system": "Windows 10/11, 64-bit",
    },
    "macos-arm64": {
        "runner": "macos-15",
        "python": PYTHON_MAIN,
        "arch": "arm64",
        "macos_min": "15.0",
        "system": "macOS 15 or later, Apple Silicon",
    },
    "macos-x86_64": {
        "runner": "macos-15-intel",
        "python": PYTHON_MACOS_INTEL,
        "arch": "x86_64",
        "macos_min": "14.0",
        "system": "macOS 14 or later, Intel",
    },
    "linux-x64": {
        "runner": "ubuntu-22.04",
        "python": PYTHON_MAIN,
        "glibc": "2.35",
        "system": "Linux x86-64 with glibc 2.35 or later (Ubuntu 22.04+, Debian 12+, Fedora 36+)",
    },
}

# I sistemi che devono avere la stessa patch di Python.
MAIN_TARGETS = ("windows-x64", "macos-arm64", "linux-x64")
