"""Versione da rilasciare e tipo di rilascio (Fase 12), unica fonte per il workflow.

    python packaging/version_check.py [--tag v1.0.0-rc1] [--github-output FILE]

- legge `version` da pyproject.toml e la normalizza (PEP 440: `1.0.0-rc1` -> `1.0.0rc1`);
- con `--tag` controlla che il tag `v<versione>` coincida (dopo la normalizzazione);
- `prerelease` è vero per a/b/rc/dev: la GitHub Release diventa «pre-release» e il pacchetto va
  su **TestPyPI**; solo le versioni definitive (`1.0.0`) vanno su PyPI.
Accetta solo il formato X.Y.Z con un eventuale aN/bN/rcN/devN: qualunque altra forma ferma il
workflow (meglio fermarsi che pubblicare su PyPI una versione interpretata male).
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_VERSION = re.compile(
    r"(?P<release>\d+\.\d+\.\d+)(?:[-_.]?(?P<pre>a|b|rc|dev|alpha|beta|c|pre|preview)[-_.]?(?P<n>\d+))?",
    re.I,
)
_PRE_CANON = {"alpha": "a", "beta": "b", "c": "rc", "pre": "rc", "preview": "rc"}


def normalize(text: str) -> tuple[str, bool]:
    """(versione normalizzata, è una pre-release?). SystemExit se il formato non è ammesso."""
    m = _VERSION.fullmatch(text.strip())
    if m is None:
        raise SystemExit(f"unsupported version {text!r}: use X.Y.Z or X.Y.ZrcN (aN, bN, devN)")
    if m.group("pre") is None:
        return m.group("release"), False
    pre = m.group("pre").lower()
    pre = _PRE_CANON.get(pre, pre)
    sep = "." if pre == "dev" else ""
    return f"{m.group('release')}{sep}{pre}{int(m.group('n'))}", True


def project_version(pyproject: Path = ROOT / "pyproject.toml") -> str:
    return tomllib.loads(pyproject.read_text("utf-8"))["project"]["version"]


def check(tag: str | None, pyproject: Path = ROOT / "pyproject.toml") -> tuple[str, bool]:
    version, prerelease = normalize(project_version(pyproject))
    if tag is not None:
        if not tag.startswith("v"):
            raise SystemExit(f"tag {tag!r} must start with 'v'")
        tag_version, _ = normalize(tag[1:])
        if tag_version != version:
            raise SystemExit(f"tag {tag} != version {version} in pyproject.toml")
    return version, prerelease


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag")
    parser.add_argument("--github-output", type=Path)
    parser.add_argument(
        "--require-final",
        action="store_true",
        help="fail if the version is a pre-release (guard of the PyPI job)",
    )
    args = parser.parse_args()
    version, prerelease = check(args.tag)
    if args.require_final and prerelease:
        print(f"::error::{version} is a pre-release: it must not be published to PyPI")
        return 1
    print(f"version={version} prerelease={str(prerelease).lower()}")
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as f:
            f.write(f"version={version}\nprerelease={str(prerelease).lower()}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
