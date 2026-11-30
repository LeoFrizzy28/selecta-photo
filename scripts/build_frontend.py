"""Compila il frontend e lo copia nel pacchetto (`backend/selecta/web`), Fase 12.

Va eseguito prima di `python -m build` (sdist e wheel), della build Docker e di PyInstaller:
così il pacchetto installato con pipx o l'eseguibile non richiedono Node.js.

    python scripts/build_frontend.py            # npm ci + npm run build + copia
    python scripts/build_frontend.py --no-npm   # solo copia di frontend/dist già compilato

Usa solo la libreria standard.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
DIST = FRONTEND / "dist"
TARGET = ROOT / "backend" / "selecta" / "web"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-npm", action="store_true", help="copy an existing frontend/dist")
    args = parser.parse_args()
    if not args.no_npm:
        npm = shutil.which("npm")
        if npm is None:
            print("npm not found: install Node.js or use --no-npm", file=sys.stderr)
            return 1
        subprocess.run([npm, "ci"], cwd=FRONTEND, check=True)
        subprocess.run([npm, "run", "build"], cwd=FRONTEND, check=True)
    if not (DIST / "index.html").is_file():
        print("frontend/dist/index.html missing: build the frontend first", file=sys.stderr)
        return 1
    if TARGET.exists():
        shutil.rmtree(TARGET)
    shutil.copytree(DIST, TARGET)
    files = sum(1 for p in TARGET.rglob("*") if p.is_file())
    print(f"Frontend copied to {TARGET.relative_to(ROOT)} ({files} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
