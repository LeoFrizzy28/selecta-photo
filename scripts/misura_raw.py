#!/usr/bin/env python3
"""Tempi di estrazione dell'anteprima dei RAW (Fase 11, criterio 2 e C4).

Uso:
    python scripts/misura_raw.py <cartella_di_RAW> [--ricorsiva] [--thumb 1024] [--timeout 30]
    python scripts/misura_raw.py --sintetici 20      # senza RAW veri: file di prova
    python scripts/misura_raw.py <cartella> --min-preview 5000   # forza il ripiego half_size
    python scripts/misura_raw.py <cartella> --salva /tmp/anteprime  # anteprime da guardare (C4)

Per ogni RAW della cartella misura il tempo dell'intero percorso dell'app: processo figlio
(rawpy/LibRaw), anteprima incorporata o ripiego a metà risoluzione, riduzione a `--thumb` px
con Pillow in modalità draft, metadati. Stampa per file: tempo, origine dell'anteprima
(`embedded` o `developed`), dimensioni, fotocamera; alla fine tempo medio e massimo, con e senza
il primo file (che paga anche l'avvio del processo figlio).

Sola lettura: i RAW si aprono solo in lettura e le anteprime si scrivono in una cartella
temporanea che si cancella alla fine. Nessun accesso alla rete. Serve l'extra [raw]
(`pip install -e ".[raw]"`).
"""

from __future__ import annotations

import argparse
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from PIL import Image  # noqa: E402

from selecta import raw  # noqa: E402
from selecta.config import RawConfig  # noqa: E402
from selecta.scanner import scan_photos  # noqa: E402


def _sintetici(cartella: Path, n: int) -> None:
    """DNG di prova (come nei test): metà con anteprima incorporata grande, metà senza."""
    sys.path.insert(0, str(ROOT / "tests"))
    from raw_sintetici import jpeg_bytes, make_raw, noise_image

    marche = [("Canon", "EOS R6", "CR2"), ("NIKON CORPORATION", "NIKON Z 6", "NEF")]
    for i in range(n):
        make, model, ext = marche[i % 2]
        preview = None
        if i % 4 != 3:  # uno su quattro senza anteprima: ripiego half_size
            preview = jpeg_bytes(0, 0, img=noise_image(i, 1620, 1080), quality=85)
        make_raw(cartella / f"PROVA_{i:04d}.{ext}", make=make, model=model, preview=preview)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("cartella", nargs="?", type=Path)
    ap.add_argument("--ricorsiva", action="store_true")
    ap.add_argument("--thumb", type=int, default=1024)
    ap.add_argument("--timeout", type=int, default=RawConfig().timeout_seconds)
    ap.add_argument("--sintetici", type=int, default=0, help="crea N RAW di prova temporanei")
    ap.add_argument(
        "--min-preview",
        type=int,
        default=RawConfig().min_preview_px,
        help="lato lungo minimo dell'anteprima incorporata (alto = misura il ripiego half_size)",
    )
    ap.add_argument("--salva", type=Path, help="copia qui le anteprime (cartella nuova o vuota)")
    args = ap.parse_args()
    if args.salva is not None:
        args.salva.mkdir(parents=True, exist_ok=True)
        if any(args.salva.iterdir()):
            ap.error("--salva: la cartella deve essere nuova o vuota")

    if not raw.rawpy_available():
        print('rawpy non è installato: pip install -e ".[raw]"')
        return 2
    cfg = RawConfig(timeout_seconds=args.timeout, min_preview_px=args.min_preview)
    cfg.validate()

    with tempfile.TemporaryDirectory(prefix="selecta-misura-") as tmp:
        tmp_dir = Path(tmp)
        if args.sintetici:
            cartella = tmp_dir / "raw"
            cartella.mkdir()
            _sintetici(cartella, args.sintetici)
            print(f"{args.sintetici} RAW sintetici (DNG) creati in una cartella temporanea")
        elif args.cartella is not None:
            cartella = args.cartella
        else:
            ap.error("indica una cartella di RAW oppure --sintetici N")
        files = [p for p in scan_photos(cartella, args.ricorsiva) if raw.is_raw_name(p.name)]
        if not files:
            print("Nessun RAW trovato.")
            return 1

        tempi: list[float] = []
        fonti: dict[str, int] = {}
        errori = 0
        try:
            for i, path in enumerate(files):
                dest = tmp_dir / f"anteprima-{i}.jpg"
                inizio = time.perf_counter()
                try:
                    meta, fonte_meta, fonte = raw.create_raw_preview(path, dest, args.thumb, cfg)
                except raw.RawError as err:
                    durata = time.perf_counter() - inizio
                    errori += 1
                    print(f"{durata:7.3f} s  ERRORE {err.code:<24} {path.name}")
                    continue
                durata = time.perf_counter() - inizio
                tempi.append(durata)
                fonti[fonte] = fonti.get(fonte, 0) + 1
                with Image.open(dest) as img:
                    size = f"{img.size[0]}x{img.size[1]}"
                if args.salva is not None:
                    (args.salva / f"{path.name}.jpg").write_bytes(dest.read_bytes())
                print(
                    f"{durata:7.3f} s  {fonte:<9} {size:>9}  {meta.camera or '?':<28} "
                    f"data: {fonte_meta:<10} {path.name}"
                )
        finally:
            raw.shutdown_worker()

    if not tempi:
        print(f"Nessuna anteprima riuscita ({errori} errori).")
        return 1
    print()
    print(f"File: {len(files)}  riusciti: {len(tempi)}  errori: {errori}  origini: {fonti}")
    print(f"Tempo medio: {statistics.mean(tempi):.3f} s   massimo: {max(tempi):.3f} s")
    if len(tempi) > 1:
        resto = tempi[1:]
        print(
            f"Senza il primo file (avvio del processo figlio): medio "
            f"{statistics.mean(resto):.3f} s, massimo {max(resto):.3f} s"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
