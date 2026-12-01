"""Prova manuale dell'esportazione contro un server Selecta già avviato (Fase 12).

Serve per le verifiche che i test automatici non coprono: Docker (cartella delle foto in sola
lettura con `Selecta_selection` montata scrivibile) e chiavette o dischi FAT/exFAT (nessun hard
link: con `--mode hardlink` deve scattare il ripiego sulla copia con l'avviso `fallback_copy`).

    python scripts/prova_esportazione.py --url http://127.0.0.1:8000 --folder /percorso/foto \
        [--mode hardlink]

`--folder` è la cartella come la vede il server (nel container, per esempio, /photos).
Importa la cartella (nuova sessione), aspetta l'analisi locale, esporta le foto tenute
(senza AI: la foto consigliata di ogni scena) e stampa l'esito. Solo libreria standard.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request


def call(base: str, method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Sec-Fetch-Site", "same-origin")  # come la pagina dell'app
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as err:
        raise SystemExit(f"{method} {path}: HTTP {err.code} {err.read().decode()}") from None


def main() -> int:
    parser = argparse.ArgumentParser(description="Import + export against a running server")
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--folder", required=True)
    parser.add_argument("--mode", choices=["copy", "hardlink"], default="copy")
    args = parser.parse_args()
    base = args.url.rstrip("/")
    sid = call(base, "POST", "/api/sessions", {"folder": args.folder})["id"]
    for _ in range(600):
        prog = call(base, "GET", f"/api/sessions/{sid}/progress")
        if prog["status"] == "done" and prog["analysis"]["status"] == "done":
            break
        if prog["status"] in ("failed", "interrupted"):
            raise SystemExit(f"import failed: {prog}")
        time.sleep(0.2)
    else:
        raise SystemExit("import too slow")
    print(f"session {sid}: {prog['processed']} photos imported, errors: {prog['errors']}")
    result = call(base, "POST", f"/api/sessions/{sid}/export", {"mode": args.mode})
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
