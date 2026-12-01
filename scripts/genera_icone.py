"""Genera le icone degli eseguibili dal logo ufficiale (Fase 12). Strumento di sola build.

    python scripts/genera_icone.py

Sorgente: `backend/selecta/icons/selecta.svg`, copia esatta di `logo-dark.svg` fornito dall'utente
(S bianca su quadrato nero, vettoriale). Ogni dimensione si rasterizza direttamente dal vettore
con ImageMagick (`magick`, solo su chi rigenera le icone), poi Pillow assembla:
In `packaging/icons`:
- `selecta.ico` (Windows): 16, 24, 32, 48, 64, 128, 256 px;
- `selecta.icns` (macOS, Selecta.app): 16…1024 px;
In `backend/selecta/icons` (unica fonte, anche per la wheel e l'archivio Linux):
- `selecta.png` (Linux, 256 px, per il tema di icone dell'utente).
I file generati sono nel repository: la CI non ha bisogno di ImageMagick e la build è
riproducibile. `tests/test_fase12_avvio.py` controlla dimensioni e formati.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "packaging" / "icons"  # .ico e .icns (solo eseguibili)
PACKAGE_ICONS = ROOT / "backend" / "selecta" / "icons"  # .svg e .png (pacchetto Python)
SVG = PACKAGE_ICONS / "selecta.svg"
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
ICNS_SIZES = (16, 32, 64, 128, 256, 512, 1024)
LINUX_PNG = 256


def render(size: int) -> Image.Image:
    """PNG `size`×`size` dal vettore (densità scelta per non ingrandire mai un raster)."""
    magick = shutil.which("magick")
    if magick is None:
        raise SystemExit("ImageMagick (magick) is required to regenerate the icons")
    out = subprocess.run(
        [magick, "-background", "none", "-density", "300", str(SVG),
         "-resize", f"{size}x{size}", "-strip", "png32:-"],
        check=True,
        capture_output=True,
    ).stdout  # fmt: skip
    img = Image.open(io.BytesIO(out)).convert("RGBA")
    if img.size != (size, size):
        raise SystemExit(f"unexpected size {img.size} for {size}")
    return img


def main() -> int:
    images = {s: render(s) for s in sorted({*ICO_SIZES, *ICNS_SIZES, LINUX_PNG})}
    biggest = images[256]
    biggest.save(
        ICONS / "selecta.ico",
        format="ICO",
        sizes=[(s, s) for s in ICO_SIZES],
        append_images=[images[s] for s in ICO_SIZES if s != 256],
    )
    images[1024].save(
        ICONS / "selecta.icns",
        format="ICNS",
        append_images=[images[s] for s in ICNS_SIZES if s != 1024],
    )
    images[LINUX_PNG].save(PACKAGE_ICONS / "selecta.png", format="PNG", optimize=True)
    for path in (ICONS / "selecta.ico", ICONS / "selecta.icns", PACKAGE_ICONS / "selecta.png"):
        print(path.name, path.stat().st_size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
