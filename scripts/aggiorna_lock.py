"""Rigenera i lock file delle dipendenze in `requirements/` (Fase 12).

Strumento: `uv pip compile --universal --generate-hashes`, scelto perché risolve **una volta per
tutte le piattaforme** (Windows, macOS arm64 e x86_64, Linux) con i marker di ambiente e scrive
le hash di tutte le wheel: gli eseguibili si costruiscono su tre sistemi dallo stesso file.
pip-tools (`pip-compile`) risolve solo per il sistema su cui gira. Il formato prodotto è il
normale `requirements.txt` di pip: CI, Docker ed eseguibili installano con
`pip install --require-hashes -r ...`, senza uv. uv serve solo a chi aggiorna i lock.

    pipx run uv --version                       # oppure: pip install uv (fuori dal progetto)
    python scripts/aggiorna_lock.py             # mantiene le versioni attuali dove possibile
    python scripts/aggiorna_lock.py --upgrade   # porta tutto all'ultima versione compatibile
    python scripts/aggiorna_lock.py --upgrade-package fastapi

Dopo un aggiornamento: test, `pip-audit` sui lock e una nota nel commit.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQ = ROOT / "requirements"
# Versione minima supportata: la risoluzione «universal» vale da 3.12 in su (anche per 3.13.17
# del Mac Intel e 3.14.10 di eseguibili e Docker: le hash coprono tutte le wheel di ogni versione).
PYTHON = "3.12"

# file di uscita -> (sorgenti, extra di pyproject.toml)
LOCKS = {
    "runtime.txt": (["pyproject.toml"], ["raw"]),
    "dev.txt": (["pyproject.toml"], ["raw", "dev"]),
    "build.txt": (["pyproject.toml", "requirements/build.in"], ["raw"]),
    "audit.txt": (["requirements/audit.in"], []),
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Regenerate requirements/*.txt")
    parser.add_argument("--upgrade", action="store_true")
    parser.add_argument("--upgrade-package", action="append", default=[])
    args = parser.parse_args()
    uv = shutil.which("uv")
    if uv is None:
        print("uv not found (pip install uv, or pipx run uv)", file=sys.stderr)
        return 1
    for out, (sources, extras) in LOCKS.items():
        cmd = [uv, "pip", "compile", *sources, "--universal", "--generate-hashes"]
        cmd += ["--python-version", PYTHON, "--output-file", f"requirements/{out}"]
        cmd += ["--custom-compile-command", "python scripts/aggiorna_lock.py"]
        for extra in extras:
            cmd += ["--extra", extra]
        if args.upgrade:
            cmd.append("--upgrade")
        for pkg in args.upgrade_package:
            cmd += ["--upgrade-package", pkg]
        print("+", " ".join(cmd[1:]), flush=True)
        subprocess.run(cmd, cwd=ROOT, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
