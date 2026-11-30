"""pip-audit su un lock file per TUTTE le piattaforme (Fase 12).

pip-audit valuta i marker di ambiente del sistema su cui gira: da Linux non controllerebbe le
versioni usate solo altrove (per esempio `rawpy==0.25.1` solo su macOS Intel, `pefile` solo su
Windows). Qui si tolgono i marker e, se un pacchetto compare con più versioni, si divide il lock
in più file senza duplicati; ognuno passa per `pip-audit --disable-pip --require-hashes`.

    python scripts/audit_lock.py requirements/runtime.txt requirements/build.txt

Esce con codice diverso da 0 se pip-audit trova una vulnerabilità nota (o un errore).
Va eseguito nell'ambiente in cui è installato pip-audit (requirements/audit.txt).
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

_NAME = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==")


def blocks(text: str) -> list[tuple[str, str]]:
    """(nome normalizzato, blocco senza marker) per ogni requisito del lock."""
    out: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0].isspace():
            if out:
                out[-1][1].append(line)
            continue
        m = _NAME.match(line)
        if m is None:
            raise SystemExit(f"unexpected line in lock file: {line!r}")
        head = line.split(" ;", 1)[0].rstrip(" \\") + " \\"
        out.append((m.group(1).lower().replace("_", "-"), [head]))
    result = []
    for name, lines in out:
        body = "\n".join(lines).rstrip(" \\\n")
        result.append((name, body))
    return result


def split(text: str) -> list[str]:
    """Più file senza nomi ripetuti: il k-esimo contiene la k-esima versione di ogni pacchetto."""
    files: list[dict[str, str]] = []
    for name, body in blocks(text):
        for f in files:
            if name not in f:
                f[name] = body
                break
        else:
            files.append({name: body})
    return ["\n".join(f.values()) + "\n" for f in files]


def main(paths: list[str]) -> int:
    status = 0
    with tempfile.TemporaryDirectory() as tmp:
        for path in paths:
            for i, content in enumerate(split(Path(path).read_text("utf-8"))):
                part = Path(tmp) / f"{Path(path).stem}-{i}.txt"
                part.write_text(content, "utf-8")
                print(f"== {path} (part {i + 1})", flush=True)
                cmd = [sys.executable, "-m", "pip_audit", "--disable-pip", "--require-hashes"]
                cmd += ["--progress-spinner", "off", "-r", str(part)]
                status |= subprocess.run(cmd).returncode
    return status


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
