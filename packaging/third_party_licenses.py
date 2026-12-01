"""File delle licenze di terze parti per gli eseguibili (Fase 12), generato dal bundle.

    python packaging/third_party_licenses.py --bundle dist/selecta \
        --output dist/selecta/THIRD_PARTY_LICENSES.txt
    python packaging/third_party_licenses.py --fetch-sources DIR   # per la Release

Si esegue dopo PyInstaller, nell'ambiente da cui è stato costruito l'eseguibile, e parte da ciò
che c'è DAVVERO nel bundle (`--bundle`):
- ogni file nativo (.so, .dylib, .dll, .pyd, il binario `Python` di macOS) viene attribuito a
  un componente: un pacchetto Python (file dentro `numpy/`, `cv2/.dylibs/`, `pillow.libs/`...
  o copie con lo stesso nome nella radice), CPython (libpython, `lib-dynload`, moduli .pyd della
  libreria standard) oppure una libreria di sistema copiata da PyInstaller (OpenSSL, SQLite,
  zlib, runtime GCC o Microsoft...: `SYSTEM_COMPONENTS`, testi ufficiali in packaging/licenses);
- se un file non si può attribuire lo script si FERMA: il file delle licenze copre ogni
  componente incluso, oppure la build fallisce;
- i pacchetti Python puri (nell'archivio PYZ) sono quelli del lock di runtime installati
  nell'ambiente di build, con i file di licenza delle loro wheel.
In fondo c'è l'inventario: ogni file nativo con il suo componente. Uscita ordinata e senza date:
stesso bundle, stesso file.

LibRaw (verificato sul file COPYRIGHT ufficiale, 28/11/2026): doppia licenza **LGPL 2.1 oppure
CDDL 1.0** a scelta di chi la distribuisce. Selecta, come rawpy, la distribuisce con la LGPL 2.1.
Distribuire la libreria compilata (LGPL 2.1 §4 e §6) richiede:
1. il testo della licenza e le note di copyright (questo file, più LICENSE.LibRaw di rawpy);
2. che l'utente possa sostituire la libreria con una versione modificata: nell'eseguibile
   «onedir» LibRaw è un file separato (libraw_r.*) che si può rimpiazzare;
3. il sorgente corrispondente, allegato oppure offerto «dallo stesso posto» da cui si scarica il
   binario: la Release allega l'archivio di LibRaw al commit esatto usato da rawpy
   (`LIBRAW_SOURCES`, verificato con SHA-256 dal workflow).
Lo script si ferma se rawpy è stato compilato con i «demosaic pack» GPL (renderebbero GPL la
libreria): nelle wheel 0.28.0 e 0.25.1 non ci sono (`rawpy.flags`).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as md
import re
import sys
import sysconfig
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LICENSE_TEXTS = Path(__file__).resolve().parent / "licenses"

# rawpy -> LibRaw incluso: commit del sottomodulo external/LibRaw nel tag di rawpy e SHA-256
# dell'archivio GitHub di quel commit (https://github.com/LibRaw/LibRaw/archive/<commit>.tar.gz).
LIBRAW_SOURCES = {
    "0.28.0": {
        "libraw": "0.22.2",
        "commit": "b93f6e45c194f5df9b02a43b1af9a54b4f41f33f",
        "sha256": "95df0a1e14ada99595632ca4556082fe4653cf74ce21ebdfb2f1d8729cab323d",
    },
    "0.25.1": {
        "libraw": "0.21.4",
        "commit": "9646d776c7c61976080a8f2be67928df0750493e",
        "sha256": "5e1d810e0005be42f99361b6a08bafdc7fa0c89f60772d97a7bac0a1700143b8",
    },
}

# Librerie native incorporate nelle wheel di rawpy senza un file di licenza nella wheel stessa.
# Quelle di numpy (OpenBLAS, runtime GCC), opencv-python-headless (FFmpeg e altre) e Pillow
# (libjpeg, libpng, libtiff...) sono descritte nei file di licenza delle loro wheel, riportati.
NATIVE_WITHOUT_LICENSE_FILE = {
    "rawpy": [
        ("LibRaw", "LGPL-2.1 (chosen) or CDDL-1.0", "https://www.libraw.org"),
        ("libjpeg (IJG)", "IJG License", "https://ijg.org"),
        ("JasPer", "JasPer License (MIT-style)", "https://github.com/jasper-software/jasper"),
        ("Little CMS 2", "MIT", "https://www.littlecms.com"),
        (
            "GNU OpenMP runtime (libgomp, Linux only)",
            "GPL-3.0-or-later WITH GCC-exception-3.1",
            "https://gcc.gnu.org",
        ),
    ],
}

# Librerie che PyInstaller copia dal sistema o dall'installazione di Python (non da una wheel).
# (id, titolo, licenza, regex sul nome del file, testi in packaging/licenses, nota)
SYSTEM_COMPONENTS = [
    (
        "openssl",
        "OpenSSL 3 (used by Python's ssl and hashlib modules)",
        "Apache-2.0",
        r"lib(ssl|crypto)(\.so\.3|\.3\.dylib|-3(-x64|-arm64)?\.dll)",
        ["openssl.txt"],
        "",
    ),
    (
        "sqlite",
        "SQLite (used by Python's sqlite3 module)",
        "Public domain",
        r"(libsqlite3\.so\.0|libsqlite3(\.\d+)*\.dylib|sqlite3\.dll)",
        ["sqlite.txt"],
        "",
    ),
    ("zlib", "zlib", "Zlib", r"(libz\.so\.1|libz(\.\d+)*\.dylib|zlib1?\.dll)", ["zlib.txt"], ""),
    (
        "bzip2",
        "bzip2 (libbz2)",
        "bzip2-1.0.6",
        r"(libbz2\.so\.1(\.0)?|libbz2(\.\d+)*\.dylib|libbz2\.dll)",
        ["bzip2.txt"],
        "",
    ),
    (
        "xz",
        "XZ Utils (liblzma)",
        "0BSD",
        r"(liblzma\.so\.5|liblzma(\.\d+)*\.dylib|liblzma\.dll)",
        ["xz.txt", "xz-0bsd.txt"],
        "",
    ),
    (
        "libffi",
        "libffi (used by Python's ctypes)",
        "MIT",
        r"(libffi\.so\.[78]|libffi(\.\d+)*\.dylib|libffi-[78]\.dll)",
        ["libffi.txt"],
        "",
    ),
    ("libuuid", "libuuid (util-linux)", "BSD-3-Clause", r"libuuid\.so\.1", ["libuuid.txt"], ""),
    (
        "zstd",
        "Zstandard (libzstd, used by Python's compression.zstd)",
        "BSD-3-Clause",
        r"(libzstd\.so\.1|libzstd(\.\d+)*\.dylib|libzstd\.dll)",
        ["zstd.txt"],
        "",
    ),
    (
        "gcc",
        "GCC runtime libraries (libstdc++, libgcc_s)",
        "GPL-3.0-or-later WITH GCC-exception-3.1",
        r"(libstdc\+\+\.so\.6|libgcc_s\.so\.1)",
        ["gcc-exception.txt", "gpl-3.0.txt"],
        "The GCC Runtime Library Exception allows these libraries to be distributed together\n"
        "with programs under any license. Source: https://gcc.gnu.org\n",
    ),
    (
        "msvc",
        "Microsoft Visual C++ Redistributable runtime",
        "Microsoft Visual C++ Redistributable license terms",
        r"(vcruntime140(_1)?|msvcp140(_\d+|_atomic_wait|_codecvt_ids)?|concrt140)\.dll",
        [],
        'Copyright (c) Microsoft Corporation. These files are "Distributable Code" that\n'
        "Microsoft allows applications to redistribute under the Microsoft Visual Studio license\n"
        "terms (https://learn.microsoft.com/cpp/windows/redistributing-visual-cpp-files).\n",
    ),
    (
        "ucrt",
        "Microsoft Universal C Runtime (UCRT)",
        "Microsoft Windows SDK license terms",
        r"(api-ms-win-[a-z0-9-]+|ucrtbase)\.dll",
        [],
        "Copyright (c) Microsoft Corporation. Redistributable files of the Windows 10 SDK\n"
        "(app-local deployment of the Universal CRT, https://learn.microsoft.com/cpp/windows/\n"
        "universal-crt-deployment).\n",
    ),
]

_NATIVE = re.compile(r"\.(so(\.\d+)*|dylib|dll|pyd)$", re.I)
_CPYTHON_LIB = re.compile(
    r"(libpython3\.\d+\.so(\.1\.0)?|libpython3\.\d+\.dylib|python3\d*\.dll|Python)"
)
_LICENSE_NAME = re.compile(r"(^|/)(licen[cs]e|copying|notice|authors)[^/]*$", re.I)
_EXECUTABLES = {"selecta", "selecta.exe"}


# ---------- inventario del bundle ----------


def native_files(bundle: Path) -> list[str]:
    """Percorsi (relativi, con /) dei file nativi del bundle, eseguibile compreso."""
    out = []
    for p in sorted(bundle.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(bundle).as_posix()
        if _NATIVE.search(p.name) or p.name in _EXECUTABLES or p.name == "Python":
            out.append(rel)
    return out


def _dist_for_top(top: str, packages: dict[str, list[str]]) -> str | None:
    """`numpy`, `numpy.libs`, `opencv_python_headless.libs`, `cv2` -> nome della distribuzione."""
    if top in packages:
        return packages[top][0]
    base = top[: -len(".libs")] if top.endswith(".libs") else None
    if base:
        norm = base.lower().replace("_", "-")
        for d in md.distributions():
            if d.metadata["Name"].lower().replace("_", "-") == norm:
                return d.metadata["Name"]
        if base in packages:
            return packages[base][0]
    return None


def classify(rel_paths: list[str]) -> tuple[dict[str, str], list[str]]:
    """{file: componente} e l'elenco dei file non attribuiti (che fermano la build).

    Componenti: `dist:<nome>` (pacchetto Python), `cpython`, `pyinstaller`, `system:<id>`.
    """
    packages = md.packages_distributions()
    result: dict[str, str] = {}
    by_name: dict[str, str] = {}  # nome del file nelle cartelle dei pacchetti -> componente
    for rel in rel_paths:
        parts = rel.split("/")
        if parts[0] == "_internal":
            parts = parts[1:]
        if len(parts) > 1 and "lib-dynload" not in parts:
            dist = _dist_for_top(parts[0], packages)
            if dist:
                result[rel] = f"dist:{dist}"
                by_name.setdefault(parts[-1], f"dist:{dist}")
    unknown = []
    for rel in rel_paths:
        if rel in result:
            continue
        name = rel.rsplit("/", 1)[-1]
        inner = rel.split("/", 1)[1] if rel.startswith("_internal/") else rel
        if name in _EXECUTABLES and "/" not in rel:
            result[rel] = "pyinstaller"
        elif "lib-dynload/" in rel or _CPYTHON_LIB.fullmatch(name):
            result[rel] = "cpython"
        elif name in by_name:  # copia nella radice di una libreria di un pacchetto
            result[rel] = by_name[name]
        elif "/" not in inner and name.lower().endswith(".pyd") and not name.startswith("lib"):
            result[rel] = "cpython"  # moduli della libreria standard su Windows
        else:
            for cid, _title, _lic, pattern, _files, _note in SYSTEM_COMPONENTS:
                if re.fullmatch(pattern, name, re.I):
                    result[rel] = f"system:{cid}"
                    break
            else:
                unknown.append(rel)
    return result, unknown


# ---------- testi ----------


def lock_names(lock: Path) -> list[str]:
    names = set()
    for line in lock.read_text("utf-8").splitlines():
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==", line)
        if m:
            names.add(m.group(1).lower().replace("_", "-"))
    return sorted(names)


def _license_files(dist: md.Distribution) -> list[tuple[str, str]]:
    out = []
    for f in dist.files or []:
        name = str(f).replace("\\", "/")
        if name.endswith((".py", ".pyc")) or not _LICENSE_NAME.search(name):
            continue
        if ".dist-info/" not in name and "/licenses/" not in name and not name.startswith("cv2/"):
            continue
        try:
            text = Path(f.locate()).read_text("utf-8", errors="replace")
        except OSError:
            continue
        out.append((name.split(".dist-info/")[-1], text))
    seen, unique = set(), []  # cv2/LICENSE*.txt duplica i file della dist-info
    for name, text in sorted(out):
        base = name.rsplit("/", 1)[-1]
        if base not in seen:
            seen.add(base)
            unique.append((name, text))
    return unique


def _python_license() -> str:
    for p in (
        Path(sysconfig.get_paths()["stdlib"]) / "LICENSE.txt",
        Path(sys.base_prefix) / "LICENSE.txt",
    ):
        if p.is_file():
            return p.read_text("utf-8", errors="replace")
    raise SystemExit("CPython LICENSE.txt not found in the build environment")


def _incorporated_python_licenses() -> str:
    """Licenze del software incorporato in CPython (expat, libmpdec, HACL*...), per la versione."""
    py = ".".join(map(str, sys.version_info[:3]))
    path = LICENSE_TEXTS / f"cpython-{py}-license.rst"
    if not path.is_file():
        raise SystemExit(f"{path.name} missing: add Doc/license.rst of CPython {py} (SOURCES.md)")
    return path.read_text("utf-8")


def _rule(title: str) -> str:
    return f"\n{'=' * 78}\n{title}\n{'=' * 78}\n"


def source_archive_name(src: dict) -> str:
    return f"libraw-{src['libraw']}-source-{src['commit'][:12]}.tar.gz"


def fetch_sources(folder: Path) -> list[Path]:
    """Scarica l'archivio di LibRaw di ogni versione inclusa e ne verifica lo SHA-256."""
    out = []
    for src in LIBRAW_SOURCES.values():
        url = f"https://github.com/LibRaw/LibRaw/archive/{src['commit']}.tar.gz"
        with urllib.request.urlopen(url, timeout=120) as resp:  # noqa: S310 - URL fisso
            data = resp.read()
        digest = hashlib.sha256(data).hexdigest()
        if digest != src["sha256"]:
            raise SystemExit(f"{url}: SHA-256 {digest} != {src['sha256']}")
        target = folder / source_archive_name(src)
        target.write_bytes(data)
        print(f"{target.name}: {len(data) // 1024} KiB, SHA-256 ok", file=sys.stderr)
        out.append(target)
    return out


def libraw_section(rawpy_version: str, flags: dict) -> str:
    if flags.get("DEMOSAIC_PACK_GPL2") or flags.get("DEMOSAIC_PACK_GPL3"):
        raise SystemExit("rawpy was built with GPL demosaic packs: LibRaw would be GPL")
    src = LIBRAW_SOURCES.get(rawpy_version)
    if src is None:
        raise SystemExit(f"rawpy {rawpy_version}: LibRaw source commit unknown (LIBRAW_SOURCES)")
    return (
        _rule(f"LibRaw {src['libraw']} (bundled through rawpy {rawpy_version})")
        + f"""Copyright (C) 2008-2026 LibRaw LLC (https://www.libraw.org, info@libraw.org).
LibRaw is dual-licensed under the GNU Lesser General Public License version 2.1 OR the
Common Development and Distribution License 1.0, at the distributor's choice. Selecta
distributes it under the GNU LGPL version 2.1 (full text in the rawpy section, LICENSE.LibRaw).
LibRaw also contains code from dcraw (Dave Coffin; no restricted code), DCB and FBDD
(BSD-3-Clause, Jacek Gozdz), X3F tools (BSD-style, Roland Karlsson) and the Adobe DNG SDK 1.4
(MIT). This build does NOT include the GPL demosaic packs.

Corresponding source code: LibRaw commit {src["commit"]}
  https://github.com/LibRaw/LibRaw/tree/{src["commit"]}
  also attached to the GitHub Release of this executable as {source_archive_name(src)}
  (SHA-256 {src["sha256"]}).
Replacing the library: LibRaw is a separate shared library inside the `_internal` folder
(libraw_r.so*, libraw_r*.dylib or libraw_r.dll); you may replace it with a compatible build of
your own. Selecta itself is MIT-licensed and may be modified and reverse-engineered.
"""
    )


def _dist_section(dist: md.Distribution, name: str) -> str:
    meta = dist.metadata
    lic = meta.get("License-Expression") or ((meta.get("License") or "").splitlines() or [""])[0]
    classifiers = [c.split(" :: ")[-1] for c in meta.get_all("Classifier") or [] if "License" in c]
    shown = lic or ", ".join(classifiers) or "see below"
    header = f"{meta['Name']} {dist.version}\nLicense: {shown}"
    home = meta.get("Home-page") or next(
        (u.split(", ", 1)[-1] for u in meta.get_all("Project-URL") or []), ""
    )
    if home:
        header += f"\nHomepage: {home}"
    body = [f"\n--- {fname} ---\n{text.rstrip()}\n" for fname, text in _license_files(dist)]
    natives = NATIVE_WITHOUT_LICENSE_FILE.get(name.lower())
    if natives:
        body.append("\n--- native libraries bundled in this wheel ---\n")
        body += [f"{n}: {lic_}, {url}\n" for n, lic_, url in natives]
    return _rule(header) + "".join(body)


def build(bundle: Path, lock: Path) -> str:
    natives = native_files(bundle)
    inventory, unknown = classify(natives)
    if unknown:
        raise SystemExit(
            "Bundled files not covered by any license entry (add them to SYSTEM_COMPONENTS or "
            "exclude them from the bundle):\n  " + "\n  ".join(unknown)
        )
    components = set(inventory.values())
    py = sys.version.split()[0]
    parts = [
        "THIRD-PARTY SOFTWARE LICENSES\n",
        "This executable of Selecta (MIT License, see LICENSE.txt) bundles the software listed\n"
        "below. Every native library in the executable's folder is listed in the inventory at\n"
        "the end with the component it belongs to; the build fails if one is not covered.\n",
    ]
    parts.append(_rule(f"Python {py} (CPython)") + _python_license())
    parts.append(
        _rule(f"Software incorporated in CPython {py} (expat, libmpdec, HACL*, ...)")
        + _incorporated_python_licenses()
    )
    try:
        pyi_version = md.distribution("pyinstaller").version
    except md.PackageNotFoundError:  # solo fuori dall'ambiente di build (test)
        pyi_version = "(version unknown)"
    parts.append(
        _rule(f"PyInstaller {pyi_version} bootloader")
        + "The executable launcher is the PyInstaller bootloader, licensed under the GNU GPL\n"
        "version 2 or later WITH the PyInstaller bootloader exception, which allows it to be\n"
        "combined with and distributed alongside programs under any license.\n"
        "Source: https://github.com/pyinstaller/pyinstaller\n"
    )
    for cid, title, lic, _pattern, files, note in SYSTEM_COMPONENTS:
        if f"system:{cid}" not in components:
            continue
        texts = "".join(
            f"\n--- {f} ---\n{(LICENSE_TEXTS / f).read_text('utf-8').rstrip()}\n" for f in files
        )
        parts.append(_rule(f"{title}\nLicense: {lic}") + note + texts)
    names = set(lock_names(lock)) | {
        c[5:].lower().replace("_", "-") for c in components if c.startswith("dist:")
    }
    for name in sorted(names):
        try:
            dist = md.distribution(name)
        except md.PackageNotFoundError:
            continue  # dipendenza di un altro sistema (marker): non inclusa qui
        if name == "selecta-photo":
            continue  # licenza in LICENSE.txt
        parts.append(_dist_section(dist, name))
        if name == "rawpy":
            import rawpy

            parts.append(libraw_section(dist.version, dict(rawpy.flags)))
    if not any(c == "dist:rawpy" for c in components):
        raise SystemExit("rawpy native libraries not found in the bundle")
    labels = {"cpython": f"CPython {py}", "pyinstaller": "PyInstaller bootloader"}
    labels |= {f"system:{c[0]}": c[1] for c in SYSTEM_COMPONENTS}
    lines = [
        f"{rel}  ->  {labels.get(comp, comp.removeprefix('dist:'))}"
        for rel, comp in sorted(inventory.items())
    ]
    parts.append(_rule("Inventory of the bundled native files") + "\n".join(lines) + "\n")
    return "".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser(description="Write THIRD_PARTY_LICENSES.txt")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--bundle", type=Path, help="folder produced by PyInstaller")
    group.add_argument("--fetch-sources", type=Path, metavar="DIR")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--lock", type=Path, default=ROOT / "requirements" / "runtime.txt")
    args = parser.parse_args()
    if args.fetch_sources is not None:
        fetch_sources(args.fetch_sources)
        return 0
    if args.output is None:
        parser.error("--bundle requires --output")
    text = build(args.bundle, args.lock)
    args.output.write_text(text, "utf-8", newline="\n")
    print(f"{args.output}: {len(text) // 1024} KiB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
