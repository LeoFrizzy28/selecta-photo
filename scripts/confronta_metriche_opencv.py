"""Confronto delle metriche locali tra due versioni di OpenCV (Fase 12).

Su macOS arm64 Selecta usa opencv-python-headless 5.1.0.95 (l'unica wheel arm64 senza librerie
GPL); altrove 5.0.0.93. Questo script verifica che le metriche dell'analisi locale (nitidezza,
mosso, esposizione, hash percettivo) restino uguali entro tolleranze dichiarate, e che la
classificazione delle foto (sfocata, mossa, bruciata, ombre chiuse) non cambi.

    python scripts/confronta_metriche_opencv.py misura > m50.json        # con la versione A
    python scripts/confronta_metriche_opencv.py requisito 5.1.0.95 > r.txt
    pip install --no-deps --require-hashes -r r.txt                      # versione B, dal lock
    python scripts/confronta_metriche_opencv.py misura > m51.json
    python scripts/confronta_metriche_opencv.py confronta m50.json m51.json

Le foto sono quelle di `samples/photos/` (CC0). Nessuna rete.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples" / "photos"

# Tolleranze dichiarate (docs/distribuzione.md, «OpenCV su macOS arm64»).
TOLERANCES = {
    "sharpness": ("relative", 0.02),  # varianza del Laplaciano: 2%
    "motion_ratio": ("absolute", 0.02),  # rapporto 0-1
    "motion_agreement": ("absolute", 0.02),  # 0-1
    "mean_luma": ("absolute", 0.002),  # 0-1
    "clipped": ("absolute", 0.002),  # quota di pixel bruciati
    "crushed": ("absolute", 0.002),  # quota di ombre chiuse
    "phash_bits": ("absolute", 2),  # distanza di Hamming su 64 bit
}


def measure() -> dict:
    import cv2

    from selecta.config import MetricsConfig
    from selecta.metrics import compute, exposure_shares, load_gray

    cfg = MetricsConfig()
    photos = {}
    for p in sorted(SAMPLES.glob("*.jpg")):
        m = compute(load_gray(p, cfg.analysis_size), cfg)
        clipped, crushed = exposure_shares(m.histogram, cfg.highlight_level, cfg.shadow_level)
        motion = (
            m.motion_ratio is not None
            and m.motion_agreement is not None
            and m.motion_ratio < cfg.motion_ratio_threshold
            and m.motion_agreement >= cfg.motion_direction_agreement
        )
        photos[p.name] = {
            "sharpness": m.sharpness,
            "motion_ratio": m.motion_ratio,
            "motion_agreement": m.motion_agreement,
            "mean_luma": m.mean_luma,
            "clipped": clipped,
            "crushed": crushed,
            "phash": m.phash,
            "flags": {
                "blurry": m.sharpness < cfg.blur_threshold,
                "motion": motion,
                "clipped": clipped > cfg.clipped_fraction,
                "crushed": crushed > cfg.crushed_fraction,
            },
        }
    return {"opencv": cv2.__version__, "photos": photos}


def compare(a: dict, b: dict) -> list[str]:
    problems = []
    if set(a["photos"]) != set(b["photos"]):
        return ["different photo sets"]
    for name in sorted(a["photos"]):
        x, y = a["photos"][name], b["photos"][name]
        if x["flags"] != y["flags"]:
            problems.append(f"{name}: classification {x['flags']} != {y['flags']}")
        for key, (kind, tol) in TOLERANCES.items():
            if key == "phash_bits":
                diff = (x["phash"] ^ y["phash"]).bit_count()
            elif x[key] is None or y[key] is None:
                if x[key] != y[key]:
                    problems.append(f"{name}: {key} {x[key]} != {y[key]}")
                continue
            elif kind == "relative":
                diff = abs(x[key] - y[key]) / max(abs(x[key]), 1e-9)
            else:
                diff = abs(x[key] - y[key])
            if diff > tol:
                problems.append(f"{name}: {key} differs by {diff:.4g} (> {tol})")
    return problems


def requirement(version: str, lock: Path) -> str:
    """Riga del lock di quella versione (con le hash), senza marker: per pip --require-hashes."""
    text = lock.read_text("utf-8")
    m = re.search(
        rf"^opencv-python-headless=={re.escape(version)}[^\n]*\n((?:[ \t]+[^\n]*\n)*)", text, re.M
    )
    if m is None:
        raise SystemExit(f"opencv-python-headless=={version} not in {lock}")
    hashes = re.findall(r"--hash=sha256:[0-9a-f]{64}", m.group(1))
    return f"opencv-python-headless=={version} " + " ".join(hashes) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("misura")
    r = sub.add_parser("requisito")
    r.add_argument("version")
    r.add_argument("--lock", type=Path, default=ROOT / "requirements" / "dev.txt")
    c = sub.add_parser("confronta")
    c.add_argument("a", type=Path)
    c.add_argument("b", type=Path)
    args = parser.parse_args()
    if args.cmd == "misura":
        json.dump(measure(), sys.stdout, indent=1)
        return 0
    if args.cmd == "requisito":
        sys.stdout.write(requirement(args.version, args.lock))
        return 0
    a, b = json.loads(args.a.read_text()), json.loads(args.b.read_text())
    problems = compare(a, b)
    print(f"OpenCV {a['opencv']} vs {b['opencv']}: {len(a['photos'])} photos")
    for p in problems:
        print("  " + p)
    print("OK" if not problems else f"{len(problems)} differences beyond tolerance")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
