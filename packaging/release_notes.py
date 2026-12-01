"""Note di rilascio della GitHub Release (Fase 12), stampate su stdout.

    python packaging/release_notes.py 0.3.0 <cartella con archivi, build-*.json e sorgenti>

Legge i report del test di fumo (`build-<sistema>.json`: Python, rawpy, LibRaw, minimi misurati)
e si ferma se manca un sistema o se i tre sistemi principali non hanno la stessa patch di Python.
Le note sono in inglese (pagina pubblica, come l'interfaccia) e dicono onestamente cosa manca:
eseguibili non firmati, LibRaw più vecchia e Python 3.13 su macOS Intel, glibc minima su Linux.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from targets import MAIN_TARGETS, TARGETS  # noqa: E402
from version_check import normalize  # noqa: E402


def load_reports(folder: Path) -> dict[str, dict]:
    reports = {}
    for target in TARGETS:
        p = folder / f"build-{target}.json"
        if not p.is_file():
            raise SystemExit(f"missing build report {p.name}")
        reports[target] = json.loads(p.read_text("utf-8"))
    pythons = {reports[t]["python"] for t in MAIN_TARGETS}
    if len(pythons) != 1:
        raise SystemExit(f"Python patch differs between {MAIN_TARGETS}: {sorted(pythons)}")
    return reports


def main(version: str, folder: Path) -> str:
    reports = load_reports(folder)
    rows = []
    for target, r in reports.items():
        files = sorted(folder.glob(f"selecta-{version}-{target}.*"))
        name = files[0].name if files else "(missing)"
        raw = f"rawpy {r['rawpy']}, LibRaw {r['libraw']}"
        rows.append(f"| `{name}` | {TARGETS[target]['system']} | {r['python']} | {raw} |")
    table = "\n".join(rows)
    sources = sorted(p.name for p in folder.glob("libraw-*-source-*.tar.gz"))
    source_list = ", ".join(f"`{s}`" for s in sources) or "(see THIRD_PARTY_LICENSES.txt)"
    intel = reports["macos-x86_64"]
    prerelease = ""
    if normalize(version)[1]:
        prerelease = (
            "\n**This is a pre-release** (release candidate) for testing: it is not the final "
            "version. The Python package is published only to TestPyPI, not to PyPI.\n"
        )
    return f"""Selecta {version}: local, open-source AI photo culling.
{prerelease}
## Downloads

| File | System | Bundled Python | RAW support |
| --- | --- | --- | --- |
{table}

## Start and stop

Unpack the archive and double-click Selecta: no commands needed. The server starts on
`http://127.0.0.1:<port>` (this computer only) and your default browser opens on it.

- **Windows:** double-click `selecta.exe` in the unpacked folder (no console window opens).
- **macOS:** double-click `Selecta.app` (you can move it to Applications). It has no Dock icon.
- **Linux:** double-click `selecta.desktop` in the unpacked folder (on GNOME: right-click →
  **Allow Launching** the first time), or run `./selecta` in a terminal. The Selecta logo
  appears on `selecta.desktop` after the first start (it is added to your icon theme).
  Optionally, and only if you agree, Selecta adds itself to your applications menu so you can
  start it and pin it like any other app (remove it with `selecta --uninstall-launcher`).

Close the Selecta tab and Selecta stops by itself about 20 seconds later (it waits for running
imports, analyses and exports to finish first), or click **Quit Selecta** in the sidebar.
Starting it again while it runs just opens the browser on the running instance. If the browser
does not open, the address is in `instance.json` and `logs/selecta.log` in your user data
folder. Your settings, database and preview cache live there too, never next to the
executable. Verify downloads with `SHA256SUMS`.

**macOS Intel:** RAW files are read with an older LibRaw (rawpy {intel["rawpy"]},
LibRaw {intel["libraw"]}: the last rawpy release with Intel Mac support), and this build uses
Python {intel["python"]} because that rawpy release does not support newer Python. Some recent
camera models may not be readable there; JPEG works as usual.

## Licenses

Each archive contains `LICENSE.txt` (Selecta, MIT) and `THIRD_PARTY_LICENSES.txt`, generated
from the executable itself: it lists the license of every bundled Python package and native
library (including the system libraries copied by PyInstaller, such as OpenSSL and SQLite) and
ends with an inventory mapping each native file to its component. The build fails if a bundled
library is not covered or if a GPL library is present. LibRaw is distributed under the GNU
LGPL 2.1; its corresponding source code is attached to this release: {source_list}.

## Unsigned executables

There is no code-signing certificate yet, so your system will warn you the first time:

- **Windows (SmartScreen):** "Windows protected your PC" → **More info** → **Run anyway**.
- **macOS (Gatekeeper):** the first launch is blocked. On macOS 15 or later open **System
  Settings → Privacy & Security** and click **Open Anyway** next to the Selecta message; on
  macOS 14 (Intel) right-click `Selecta.app` → **Open**. Alternatively, in Terminal:
  `xattr -dr com.apple.quarantine selecta-{version}-macos-*/Selecta.app`. Apple notarization
  requires a paid developer account and is postponed.
- **Linux:** no warning; if needed, `chmod +x selecta selecta.desktop`.

Only open files you downloaded from this Releases page and whose checksum matches `SHA256SUMS`.
"""


if __name__ == "__main__":
    sys.stdout.write(main(sys.argv[1], Path(sys.argv[2])))
