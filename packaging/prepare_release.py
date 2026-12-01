"""Prepara i file della GitHub Release (Fase 12), eseguito dal job `release`.

    python packaging/prepare_release.py <cartella degli artefatti> <versione> [--no-fetch]

Nella cartella (gli artefatti dei job degli eseguibili, scaricati con merge-multiple) devono
esserci, direttamente, i quattro archivi `selecta-<versione>-<sistema>.zip|.tar.gz` e i report
`build-<sistema>.json`. Lo script:
1. si ferma se manca un archivio o un report, o se ci sono archivi in più;
2. controlla che ogni archivio contenga LICENSE.txt, THIRD_PARTY_LICENSES.txt e i file per
   l'avvio con doppio clic (Selecta.app su macOS, selecta.desktop e icone su Linux, identiche a
   backend/selecta/icons), con i
   permessi di esecuzione conservati negli archivi tar;
3. scarica i sorgenti di LibRaw (SHA-256 verificati), salvo `--no-fetch`;
4. scrive SHA256SUMS (archivi e sorgenti) e note.md (note di rilascio);
5. stampa l'elenco dei file da pubblicare, uno per riga (per `gh release create`).
Si prova senza rilasciare sugli artefatti di un run qualsiasi (vedi docs/distribution.md).
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import tarfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import release_notes  # noqa: E402
import third_party_licenses  # noqa: E402
from targets import TARGETS  # noqa: E402

REQUIRED_IN_ARCHIVE = ("LICENSE.txt", "THIRD_PARTY_LICENSES.txt")
# Fase 12, avvio con doppio clic: file attesi per sistema; quelli in EXECUTABLE devono avere il
# permesso di esecuzione nell'archivio (tar.gz: macOS e Linux).
LAUNCH_FILES = {
    "windows": ("selecta.exe",),
    "macos": (
        "Selecta.app/Contents/MacOS/selecta",
        "Selecta.app/Contents/Info.plist",
        "Selecta.app/Contents/Resources/selecta.icns",
    ),
    "linux": ("selecta", "selecta.desktop", "selecta.svg", "selecta.png"),
}
# Icone Linux: una sola fonte nel repository (anche per la wheel); quelle dell'archivio devono
# essere identiche.
ICON_SOURCE = Path(__file__).resolve().parents[1] / "backend" / "selecta" / "icons"
LINUX_ICONS = ("selecta.svg", "selecta.png")
EXECUTABLE = {
    "windows": (),
    "macos": ("Selecta.app/Contents/MacOS/selecta",),
    "linux": ("selecta", "selecta.desktop"),
}


def archive_entries(path: Path) -> dict[str, int | None]:
    """Nome -> permessi (None negli zip, dove Windows non li usa)."""
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as z:
            return dict.fromkeys(z.namelist())
    with tarfile.open(path, "r:gz") as t:
        return {m.name: m.mode for m in t.getmembers()}


def archive_names(path: Path) -> list[str]:
    return list(archive_entries(path))


def find_archives(folder: Path, version: str) -> dict[str, Path]:
    found = {}
    for target in TARGETS:
        ext = ".zip" if target.startswith("windows") else ".tar.gz"
        p = folder / f"selecta-{version}-{target}{ext}"
        if not p.is_file():
            raise SystemExit(f"missing archive {p.name} in {folder}")
        if not (folder / f"build-{target}.json").is_file():
            raise SystemExit(f"missing build report build-{target}.json in {folder}")
        found[target] = p
    extra = {p.name for p in folder.glob("selecta-*")} - {p.name for p in found.values()}
    if extra:
        raise SystemExit(f"unexpected archives: {sorted(extra)}")
    return found


def check_licenses(archives: dict[str, Path], version: str) -> None:
    for target, path in archives.items():
        entries = archive_entries(path)
        top = f"selecta-{version}-{target}"
        system = target.split("-", 1)[0]
        for required in (*REQUIRED_IN_ARCHIVE, *LAUNCH_FILES[system]):
            if f"{top}/{required}" not in entries:
                raise SystemExit(f"{required} missing in {path.name}")
        for name in EXECUTABLE[system]:
            mode = entries[f"{top}/{name}"]
            if mode is not None and not mode & 0o111:
                raise SystemExit(f"{name} is not executable in {path.name}")
        if system == "linux":
            check_linux_icons(path, top)


def check_linux_icons(path: Path, top: str) -> None:
    with tarfile.open(path, "r:gz") as t:
        for name in LINUX_ICONS:
            member = t.extractfile(f"{top}/{name}")
            if member is None or member.read() != (ICON_SOURCE / name).read_bytes():
                raise SystemExit(f"{name} in {path.name} differs from backend/selecta/icons")


def sha256sums(files: list[Path], folder: Path) -> Path:
    lines = []
    for p in sorted(files, key=lambda x: x.name):
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        lines.append(f"{digest}  {p.name}\n")
    out = folder / "SHA256SUMS"
    out.write_text("".join(lines), "utf-8", newline="\n")
    return out


def prepare(folder: Path, version: str, fetch: bool = True) -> list[Path]:
    archives = find_archives(folder, version)
    check_licenses(archives, version)
    sources = third_party_licenses.fetch_sources(folder) if fetch else []
    if not fetch:
        sources = sorted(folder.glob("libraw-*-source-*.tar.gz"))
    files = [*archives.values(), *sources]
    sums = sha256sums(files, folder)
    notes = folder / "note.md"
    notes.write_text(release_notes.main(version, folder), "utf-8", newline="\n")
    return [*files, sums]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("version")
    parser.add_argument("--no-fetch", action="store_true", help="do not download LibRaw sources")
    args = parser.parse_args()
    for p in prepare(args.folder, args.version, fetch=not args.no_fetch):
        print(p.as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
