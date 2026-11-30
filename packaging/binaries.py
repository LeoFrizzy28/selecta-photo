"""Requisiti reali dei binari inclusi in un eseguibile (Fase 12): glibc e macOS minimi.

    python packaging/binaries.py glibc dist/selecta
    python packaging/binaries.py macos dist/selecta --arch arm64

- glibc: la versione più alta tra i riferimenti `GLIBC_x.y` dei file ELF (simboli con
  versione). È la glibc minima per avviare l'eseguibile.
- macOS: il «minos» più alto tra i file Mach-O (`LC_BUILD_VERSION`, oppure
  `LC_VERSION_MIN_MACOSX` nei binari vecchi), considerando nei binari «fat» solo la parte
  dell'architettura richiesta. È la versione minima di macOS: sotto, il loader rifiuta la libreria.

Solo libreria standard, nessuno strumento esterno (niente otool o objdump): gira su ogni sistema
e si prova anche su Linux con file Mach-O sintetici (tests/test_fase12.py).
"""

from __future__ import annotations

import argparse
import re
import struct
from pathlib import Path

_GLIBC_REF = re.compile(rb"GLIBC_(2\.\d+(?:\.\d+)?)\x00")

_MH_MAGIC_64 = 0xFEEDFACF
_MH_MAGIC = 0xFEEDFACE
_FAT_MAGIC = 0xCAFEBABE
_FAT_MAGIC_64 = 0xCAFEBABF
_LC_VERSION_MIN_MACOSX = 0x24
_LC_BUILD_VERSION = 0x32
_PLATFORM_MACOS = 1
CPU_TYPES = {"arm64": 0x0100000C, "x86_64": 0x01000007}


def version_key(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


def _files(folder: Path):
    for p in sorted(folder.rglob("*")):
        if p.is_file() and not p.is_symlink():
            yield p


def max_glibc(folder: Path) -> tuple[str, str]:
    """(versione più alta, file che la richiede); ("0.0", "") senza riferimenti."""
    worst, where = "0.0", ""
    for p in _files(folder):
        data = p.read_bytes()
        if data[:4] != b"\x7fELF":
            continue
        for m in _GLIBC_REF.finditer(data):
            v = m.group(1).decode()
            if version_key(v) > version_key(worst):
                worst, where = v, p.relative_to(folder).as_posix()
    return worst, where


def _decode_version(n: int) -> str:
    """Formato Mach-O xxxx.yy.zz in nibble: 0x000E0000 -> "14.0"."""
    major, minor, patch = n >> 16, (n >> 8) & 0xFF, n & 0xFF
    return f"{major}.{minor}.{patch}" if patch else f"{major}.{minor}"


def _thin_minos(data: bytes, offset: int) -> tuple[int, str | None]:
    """(tipo di CPU, minos) di un Mach-O «thin» che inizia a `offset`."""
    magic = struct.unpack_from("<I", data, offset)[0]
    if magic == _MH_MAGIC_64:
        header = 32
    elif magic == _MH_MAGIC:
        header = 28
    else:
        return 0, None
    cputype, _sub, _ftype, ncmds, _size = struct.unpack_from("<iiIII", data, offset + 4)
    pos = offset + header
    found = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, pos)
        if cmd == _LC_BUILD_VERSION:
            platform, minos = struct.unpack_from("<II", data, pos + 8)
            if platform == _PLATFORM_MACOS:
                found = _decode_version(minos)
        elif cmd == _LC_VERSION_MIN_MACOSX:
            found = _decode_version(struct.unpack_from("<I", data, pos + 8)[0])
        if cmdsize < 8:
            break
        pos += cmdsize
    return cputype & 0xFFFFFFFF, found


def macho_minos(data: bytes, arch: str) -> str | None:
    """minos della parte `arch` di un file Mach-O (thin o fat); None se non è Mach-O."""
    if len(data) < 32:
        return None
    want = CPU_TYPES[arch]
    be = struct.unpack_from(">I", data, 0)[0]
    if be in (_FAT_MAGIC, _FAT_MAGIC_64):
        nfat = struct.unpack_from(">I", data, 4)[0]
        if nfat > 64:  # un file Java .class ha la stessa firma: non è un fat Mach-O
            return None
        pos = 8
        for _ in range(nfat):
            if be == _FAT_MAGIC:
                cputype, _sub, off, _size, _align = struct.unpack_from(">iiIII", data, pos)
                pos += 20
            else:
                cputype, _sub, off, _size, _align, _res = struct.unpack_from(">iiQQII", data, pos)
                pos += 32
            if cputype & 0xFFFFFFFF == want:
                return _thin_minos(data, off)[1]
        return None
    cputype, minos = _thin_minos(data, 0)
    return minos if cputype == want else None


def max_macos(folder: Path, arch: str) -> tuple[str, str]:
    """(macOS minimo più alto, file che lo richiede) tra i Mach-O della cartella."""
    worst, where = "0.0", ""
    for p in _files(folder):
        with open(p, "rb") as f:
            head = f.read(4)
        if (
            len(head) < 4
            or struct.unpack("<I", head)[0] not in (_MH_MAGIC_64, _MH_MAGIC)
            and (struct.unpack(">I", head)[0] not in (_FAT_MAGIC, _FAT_MAGIC_64))
        ):
            continue
        minos = macho_minos(p.read_bytes(), arch)
        if minos and version_key(minos) > version_key(worst):
            worst, where = minos, p.relative_to(folder).as_posix()
    return worst, where


# Librerie con licenza GPL (non LGPL) che non devono MAI entrare in un eseguibile di Selecta:
# renderebbero GPL l'intera distribuzione binaria. Le portava la wheel macOS arm64 di
# opencv-python-headless 5.0.0.93 (FFmpeg di Homebrew) e PyInstaller il modulo readline.
GPL_LIBRARIES = re.compile(
    r"(^|/)(lib)?(x264|x265|postproc|rubberband|vidstab|xvidcore|fdk-aac|fftw3[a-z]*|"
    r"readline|history|gsl|gslcblas|bluray|dvdcss|dvdread|dvdnav|avisynth|frei0r|zimg-gpl)"
    r"[-_.0-9]",
    re.I,
)


_NATIVE = re.compile(r"\.(so(\.\d+)*|dylib|dll|pyd)$", re.I)


def gpl_libraries(folder: Path) -> list[str]:
    """Librerie native del bundle con il nome di una libreria GPL nota (vedi GPL_LIBRARIES)."""
    out = []
    for p in _files(folder):
        rel = p.relative_to(folder).as_posix()
        if _NATIVE.search(p.name) and GPL_LIBRARIES.search(rel):
            out.append(rel)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=["glibc", "macos"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--arch", choices=sorted(CPU_TYPES), default="arm64")
    args = parser.parse_args()
    if args.kind == "glibc":
        v, where = max_glibc(args.folder)
    else:
        v, where = max_macos(args.folder, args.arch)
    print(f"{args.kind} minimum: {v} ({where})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
