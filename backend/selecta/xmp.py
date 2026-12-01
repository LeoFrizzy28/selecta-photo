"""File XMP accanto alle foto (Fase 10): stelle ed etichetta colore, senza toccare i JPEG.

Cosa si scrive: un file XMP minimo (xmpmeta/RDF) con `xmp:Rating`, `xmp:Label` e
`xmp:CreatorTool="Selecta"`. Nessun testo dell'AI, nessun percorso, nessun nome di file.
La corrispondenza tra decisione e stelle/etichetta è una sola costante: `XMP_MARKS`.
Il flag «Pick» di Lightroom non passa dall'XMP e non si usa.

Dove: accanto agli originali (nella loro cartella, dentro la cartella della sessione e fuori
da `Selecta_selection`) e accanto alle copie o hard link in `Selecta_selection` (anche nelle
sottocartelle delle scene). Una copia si riconosce dal nome (quello originale, con
l'eventuale suffisso `_1`, `_2`...) e dal contenuto identico all'originale (stesso file per
gli hard link, altrimenti dimensione e SHA-256).

Nome del file: `[xmp] naming` di config.toml. «full» (predefinito, letto da darktable) =
`foto.jpg.xmp`; «adobe» (alternativa) = `foto.xmp`. Con «adobe» due foto con lo stesso nome
ed estensione diversa nella stessa cartella avrebbero lo stesso XMP: si saltano entrambe
(`name_conflict`).

Regole di sicurezza (riusano quelle dell'esportazione, `export.py`):
- i JPEG non si aprono mai in scrittura. Gli originali si controllano con `lstat` e si aprono
  solo in lettura (`O_RDONLY`) per calcolarne l'hash quando una copia in Selecta_selection non
  è un hard link; le copie si aprono solo in lettura per riconoscerle. La data di modifica non
  cambia;
- un XMP esistente si sovrascrive SOLO se l'ha scritto Selecta: `xmp:CreatorTool="Selecta"` e
  nessun altro contenuto (`is_selecta_xmp`). Un XMP di darktable, Lightroom o altri può
  contenere modifiche di sviluppo: la foto si salta e si segnala (`foreign_xmp`);
- la riscrittura è atomica (file temporaneo nella stessa cartella + `os.replace`); un file
  nuovo si pubblica senza mai sovrascrivere (collegamento esclusivo, come l'esportazione);
- un XMP che è un collegamento simbolico, o una cartella collegamento, si rifiuta; le
  cartelle si aprono senza seguire collegamenti e si verifica che stiano dentro la cartella
  della sessione;
- si scrive solo su richiesta esplicita (`POST /api/sessions/{id}/xmp`), mai in automatico.
"""

from __future__ import annotations

import os
import re
import secrets
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple
from xml.sax.saxutils import quoteattr

from fastapi import APIRouter, Depends, Request

from .config import Config
from .db import connect, touch_session
from .decisions import fail, review_state
from .export import (
    EXPORT_DIR_NAME,
    TMP_PREFIX,
    TMP_RE,
    ExportError,
    Source,
    _begin,
    _clean_temps,
    _Dir,
    _end,
    _ident,
    _is_link_or_junction,
    _publish_copy,
    _root_lock,
    _root_real,
    _same_as_existing,
    _session_folder,
    _source_digest,
    check_source,
    open_destination,
    safe_name,
)
from .security import require_same_origin
from .sessions import RowId

CREATOR_TOOL = "Selecta"


class XmpMark(NamedTuple):
    rating: int  # xmp:Rating (0 = nessuna stella)
    label: str  # xmp:Label (nome del colore come lo scrivono Lightroom e darktable)


# Corrispondenza unica tra decisione e XMP (documentata in docs/xmp-and-learning.md):
# - ai_pick_kept: foto consigliata dall'AI e mantenuta nella scelta finale;
# - kept: mantenuta nella scelta finale (scelta dell'utente o proposta dell'analisi locale);
# - rejected: scartata dall'utente, oppure non tenuta in una scena che l'utente ha rivisto;
# - to_review: non tenuta in una scena che l'utente non ha ancora rivisto.
XMP_MARKS: dict[str, XmpMark] = {
    "ai_pick_kept": XmpMark(5, "Green"),
    "kept": XmpMark(4, "Green"),
    "rejected": XmpMark(1, "Red"),
    "to_review": XmpMark(0, "Yellow"),
}


def render(mark: XmpMark) -> bytes:
    """Contenuto dell'XMP (UTF-8). Valori sempre con escape XML, anche se sono costanti."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '  <rdf:Description rdf:about=""\n'
        '    xmlns:xmp="http://ns.adobe.com/xap/1.0/"\n'
        f"    xmp:CreatorTool={quoteattr(CREATOR_TOOL)}\n"
        f"    xmp:Rating={quoteattr(str(int(mark.rating)))}\n"
        f"    xmp:Label={quoteattr(mark.label)}/>\n"
        " </rdf:RDF>\n"
        "</x:xmpmeta>\n"
    ).encode()


# Un file è «di Selecta» solo se ha esattamente la forma di `render` (con qualsiasi stella da
# -1 a 5 ed etichetta di sole lettere): CreatorTool="Selecta" e nient'altro. Se un altro
# programma ci ha aggiunto qualcosa (o l'ha riscritto) non si tocca più.
_OWN_RE = re.compile(
    re.escape(render(XmpMark(0, "X")))
    .replace(rb'xmp:Rating="0"', rb'xmp:Rating="-?[0-5]"')
    .replace(rb'xmp:Label="X"', rb'xmp:Label="[A-Za-z]{0,16}"')
)


def is_selecta_xmp(data: bytes) -> bool:
    return _OWN_RE.fullmatch(data) is not None


def xmp_name(photo_name: str, naming: str) -> str | None:
    """Nome dell'XMP di una foto («adobe»: foto.xmp, «full»: foto.jpg.xmp); None se anomalo."""
    if naming == "full":
        candidate = photo_name + ".xmp"
    else:
        stem, dot, _ = photo_name.rpartition(".")
        candidate = (stem if dot and stem else photo_name) + ".xmp"
    return safe_name(candidate)


def _clean_own_xmp_temps(d: _Dir, limit: int) -> int:
    """Cartella di originali: toglie un `.selecta-tmp-<16 esadecimali>` solo se è un file
    regolare il cui contenuto è esattamente un XMP scritto da Selecta (`is_selecta_xmp`).
    Qualsiasi altro file con quel nome è dell'utente e resta, senza errori né avvisi."""
    removed = 0
    try:
        names = d.names()
    except OSError:
        return 0
    for name in names:
        if not TMP_RE.fullmatch(name):
            continue
        try:
            st = d.lstat(name)
            if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
                continue
            fd = d.open_read(name)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    continue
                data = os.read(fd, limit + 1)
            finally:
                os.close(fd)
            if is_selecta_xmp(data):
                d.unlink(name)
                removed += 1
        except OSError:
            continue
    return removed


# ---------- piano ----------


@dataclass
class Target:
    photo_id: int
    where: str  # "original" | "copy"
    folder: tuple[str, str]  # ("o", cartella risolta) oppure ("c", sottocartella di Selecta_sel.)
    name: str  # nome del file XMP
    mark: str  # chiave di XMP_MARKS


@dataclass
class Result:
    written: dict = field(default_factory=lambda: {"original": 0, "copy": 0})
    updated: int = 0  # dei `written`, quanti sono nostri XMP riscritti (gli altri sono nuovi)
    unchanged: dict = field(default_factory=lambda: {"original": 0, "copy": 0})
    skipped: list[dict] = field(default_factory=list)

    def skip(self, photo_id: int | None, where: str, reason: str) -> None:
        self.skipped.append({"photo_id": photo_id, "where": where, "reason": reason})


def photo_marks(state: dict) -> dict[int, str]:
    """Chiave di `XMP_MARKS` per ogni foto dei gruppi (`decisions.review_state`)."""
    kept = {k["photo_id"] for k in state["kept"]}
    user = state["user"]
    out: dict[int, str] = {}
    for g in state["groups"]:
        reviewed = any(pid in user for pid in g["photo_ids"])
        for pid in g["photo_ids"]:
            if pid in kept:
                out[pid] = "ai_pick_kept" if pid == g.get("ai_pick") else "kept"
            elif user.get(pid) == "reject" or reviewed:
                out[pid] = "rejected"
            else:
                out[pid] = "to_review"
    return out


def _photo_paths(conn, session_id: int, ids: list[int]) -> dict[int, str]:
    out: dict[int, str] = {}
    for i in range(0, len(ids), 500):
        part = ids[i : i + 500]
        marks = ",".join("?" * len(part))
        for r in conn.execute(
            f"SELECT id, path FROM photos WHERE session_id = ? AND id IN ({marks})",
            (session_id, *part),
        ):
            out[r["id"]] = r["path"]
    return out


_SUFFIX_RE = re.compile(r"^(.*)_\d+(\.[^.]*)?$")


def _base_names(name: str) -> set[str]:
    """Nomi originali possibili di un file di Selecta_selection (con o senza suffisso `_N`)."""
    out = {name}
    m = _SUFFIX_RE.match(name)
    if m and m.group(1):
        out.add(m.group(1) + (m.group(2) or ""))
    return out


class _Session:
    """Stato di un'operazione XMP: cartelle aperte, piano, risultato."""

    def __init__(self, conn, session_id: int, cfg: Config) -> None:
        self.conn = conn
        self.session_id = session_id
        self.cfg = cfg
        self.naming = cfg.xmp.naming
        self.root = _root_real(_session_folder(conn, session_id))
        self.dirs: dict[tuple[str, str], _Dir] = {}
        self.cleaned: set[tuple[str, str]] = set()  # cartelle già ripulite dai temporanei
        self.result = Result()
        self.dest_path = os.path.join(self.root, EXPORT_DIR_NAME)
        self.dest_exists = os.path.lexists(self.dest_path)
        self.dest_real: str | None = None
        self.dest_ok = False
        if self.dest_exists:
            if _is_link_or_junction(self.dest_path) or not os.path.isdir(self.dest_path):
                self.result.skip(None, "copy", "destination_is_symlink")
            else:
                self.dest_real = os.path.realpath(self.dest_path)
                self.dest_ok = True

    def close(self) -> None:
        for d in self.dirs.values():
            d.close()
        self.dirs.clear()

    # --- cartelle ---

    def _open_original_dir(self, parent: str) -> _Dir:
        """Cartella di un originale: senza seguire collegamenti, dentro la cartella della
        sessione e fuori da Selecta_selection, verificata dopo l'apertura."""
        d = _Dir.open(parent)
        try:
            real = os.path.realpath(parent)
            inside = Path(real).is_relative_to(self.root)
            in_dest = self.dest_real is not None and Path(real).is_relative_to(self.dest_real)
            if real != parent or not inside or in_dest:
                raise ExportError(409, "folder_changed")
            if d.fd is not None and _ident(os.fstat(d.fd)) != _ident(os.stat(parent)):
                raise ExportError(409, "folder_changed")
            return d
        except BaseException:
            d.close()
            raise

    def folder(self, key: tuple[str, str]) -> _Dir:
        d = self.dirs.get(key)
        if d is None:
            kind, path = key
            if kind == "o":
                d = self._open_original_dir(path)
            else:
                dest = self.dirs.get(("c", ""))
                if dest is None:
                    raise ExportError(409, "destination_missing")
                d = dest.child(path, create=False)
            self.dirs[key] = d
        return d

    # --- piano ---

    def plan(self) -> list[Target]:
        state = review_state(self.conn, self.session_id, self.cfg)
        marks = photo_marks(state)
        paths = _photo_paths(self.conn, self.session_id, sorted(marks))
        targets: list[Target] = []
        sources: dict[int, Source] = {}
        for pid in sorted(marks):
            path = paths.get(pid)
            if path is None:
                continue
            name = safe_name(path)
            if name is None:
                self.result.skip(pid, "original", "unsafe_name")
                continue
            src = Source(pid, 0, path, name)
            reason = check_source(src, self.root, self.dest_real)
            if reason is not None:
                self.result.skip(pid, "original", reason)
                continue
            try:
                real = os.path.realpath(path)
            except (OSError, ValueError):
                self.result.skip(pid, "original", "source_unreadable")
                continue
            parent, real_name = os.path.split(real)
            xname = xmp_name(real_name, self.naming) if safe_name(real_name) else None
            if xname is None:
                self.result.skip(pid, "original", "unsafe_name")
                continue
            targets.append(Target(pid, "original", ("o", parent), xname, marks[pid]))
            sources[pid] = src
        kept = [k["photo_id"] for k in state["kept"]]
        targets.extend(self._copy_targets([sources[p] for p in kept if p in sources], marks))
        return self._without_conflicts(targets)

    def _copy_targets(self, kept: list[Source], marks: dict[int, str]) -> list[Target]:
        """XMP delle copie: file di Selecta_selection (e delle sottocartelle delle scene) con il
        nome dell'originale (anche con suffisso) e lo stesso contenuto."""
        if not self.dest_ok or not kept:
            return []
        try:
            dest = open_destination(self.root, create=False)
        except ExportError as err:
            self.result.skip(None, "copy", err.kind)
            return []
        if dest is None:
            return []
        self.dirs[("c", "")] = dest
        scene = re.compile(re.escape(self.cfg.export.scene_folder_prefix) + r"-\d{3,}")
        index: dict[str, list[tuple[str, str]]] = {}  # nome originale -> [(cartella, nome)]
        folders = [""]
        try:
            folders += sorted(n for n in dest.names() if scene.fullmatch(n))
        except OSError:
            pass
        for sub in folders:
            try:
                d = self.folder(("c", sub))
                names = d.names()
            except (ExportError, OSError):
                continue  # collegamento o non una cartella: non si tocca
            for n in names:
                if n.startswith(TMP_PREFIX) or n.lower().endswith(".xmp"):
                    continue
                for base in _base_names(n):
                    index.setdefault(base, []).append((sub, n))
        chunk = self.cfg.export.hash_chunk_kb * 1024
        out: list[Target] = []
        for src in kept:
            for sub, n in index.get(src.name, []):
                d = self.dirs.get(("c", sub))
                if d is None or not self._is_copy(d, n, src, chunk):
                    continue
                xname = xmp_name(n, self.naming)
                if xname is None:
                    self.result.skip(src.photo_id, "copy", "unsafe_name")
                    continue
                out.append(Target(src.photo_id, "copy", ("c", sub), xname, marks[src.photo_id]))
        return out

    @staticmethod
    def _is_copy(d: _Dir, name: str, src: Source, chunk: int) -> bool:
        try:
            st = d.lstat(name)
        except OSError:
            return False
        if not stat.S_ISREG(st.st_mode) or st.st_size != src.size:
            return False
        if _ident(st) == (src.dev, src.ino):
            return True  # hard link: è lo stesso file
        try:
            return _same_as_existing(d, name, src.size, lambda: _source_digest(src, chunk), chunk)
        except (ExportError, OSError):
            return False

    def _without_conflicts(self, targets: list[Target]) -> list[Target]:
        """Due foto diverse con lo stesso XMP (es. foto.jpg e foto.png con «adobe»): saltate."""
        owners: dict[tuple, set[int]] = {}
        for t in targets:
            owners.setdefault((t.folder, t.name.casefold()), set()).add(t.photo_id)
        out = []
        for t in targets:
            if len(owners[(t.folder, t.name.casefold())]) > 1:
                self.result.skip(t.photo_id, t.where, "name_conflict")
            else:
                out.append(t)
        return out

    # --- stato del file e scrittura ---

    def existing(self, d: _Dir, name: str) -> tuple[str, bytes | None]:
        """("new", None) | ("own", contenuto) | ("foreign" | "xmp_is_symlink" | ..., None)."""
        try:
            st = d.lstat(name)
        except FileNotFoundError:
            return "new", None
        if stat.S_ISLNK(st.st_mode):
            return "xmp_is_symlink", None
        if not stat.S_ISREG(st.st_mode):
            return "xmp_not_a_file", None
        limit = self.cfg.xmp.max_existing_kb * 1024
        if st.st_size > limit:
            return "foreign_xmp", None
        fd = d.open_read(name)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return "xmp_not_a_file", None
            data = os.read(fd, limit + 1)
        finally:
            os.close(fd)
        if not is_selecta_xmp(data):
            return "foreign_xmp", None
        return "own", data

    def process(self, targets: list[Target], write: bool) -> None:
        for t in targets:
            try:
                d = self.folder(t.folder)
                if write and t.folder not in self.cleaned:
                    # Temporanei di una scrittura interrotta. Accanto agli originali (cartella
                    # dell'utente) solo se il contenuto è un nostro XMP; in Selecta_selection
                    # come l'esportazione.
                    if t.folder[0] == "o":
                        _clean_own_xmp_temps(d, self.cfg.xmp.max_existing_kb * 1024)
                    else:
                        _clean_temps(d)
                    self.cleaned.add(t.folder)
                kind, current = self.existing(d, t.name)
                data = render(XMP_MARKS[t.mark])
                if kind not in ("new", "own"):
                    self.result.skip(t.photo_id, t.where, kind)
                    continue
                if current == data:
                    self.result.unchanged[t.where] += 1
                    continue
                if write:
                    reason = self._write(d, t.name, data, kind)
                    if reason is not None:
                        self.result.skip(t.photo_id, t.where, reason)
                        continue
                self.result.written[t.where] += 1
                if kind == "own":
                    self.result.updated += 1
            except ExportError as err:
                self.result.skip(t.photo_id, t.where, err.kind)
            except (OSError, ValueError):
                self.result.skip(t.photo_id, t.where, "write_failed")

    def _write(self, d: _Dir, name: str, data: bytes, kind: str) -> str | None:
        """Scrive con un temporaneo; None se riuscito, altrimenti il motivo del salto."""
        tmp = f"{TMP_PREFIX}{secrets.token_hex(8)}"
        fd = d.create_exclusive(tmp)
        published = False
        try:
            try:
                view = memoryview(data)
                while view:
                    view = view[os.write(fd, view) :]
                os.fsync(fd)
            finally:
                os.close(fd)
            if kind == "new":
                # Pubblicazione esclusiva: se nel frattempo è comparso un file, non si tocca.
                published = _publish_copy(d, tmp, name)
                return None if published else "xmp_appeared"
            # Riscrittura di un nostro XMP: si ricontrolla subito prima della sostituzione.
            again, _ = self.existing(d, name)
            if again != "own":
                return again if again != "new" else "xmp_changed"
            d.replace(tmp, name)
            published = True
            return None
        finally:
            if not published:
                d.unlink(tmp)


# Motivi di salto che sono errori di scrittura (da ritentare), non scelte di sicurezza.
ERROR_REASONS = frozenset({"write_failed", "folder_changed", "destination_missing"})


def _payload(op: _Session, *, preview: bool) -> dict:
    """Conteggi per l'interfaccia. `total` = da scrivere (anteprima) o scritti; `created` e
    `updated` lo dividono tra file nuovi e nostri XMP riscritti; `unchanged` = nostri XMP già
    aggiornati; i salti sono divisi in `skipped_foreign` (XMP di un altro programma),
    `skipped_other` (collegamenti, nomi in conflitto, file mancanti) ed `errors`."""
    r = op.result
    total = r.written["original"] + r.written["copy"]
    foreign = sum(1 for s in r.skipped if s["reason"] == "foreign_xmp")
    errors = sum(1 for s in r.skipped if s["reason"] in ERROR_REASONS)
    out = {
        "naming": op.naming,
        "originals": r.written["original"],
        "copies": r.written["copy"],
        "total": total,
        "created": total - r.updated,
        "updated": r.updated,
        "unchanged": r.unchanged["original"] + r.unchanged["copy"],
        "skipped": len(r.skipped),
        "skipped_foreign": foreign,
        "skipped_other": len(r.skipped) - foreign - errors,
        "errors": errors,
        "destination_exists": op.dest_exists,
    }
    if not preview:
        out["ok"] = errors == 0
        out["skipped_items"] = r.skipped
    return out


def run_xmp(conn, session_id: int, cfg: Config, *, write: bool) -> dict:
    op = _Session(conn, session_id, cfg)
    try:
        if write:
            with _root_lock(op.root, session_id):
                op.process(op.plan(), write=True)
        else:
            op.process(op.plan(), write=False)
    finally:
        op.close()
    return _payload(op, preview=not write)


# ---------- endpoint ----------

router = APIRouter(prefix="/api/sessions", dependencies=[Depends(require_same_origin)])


def _session_or_404(conn, session_id: int) -> None:
    if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
        raise fail(404, "session_not_found")


@router.get("/{session_id}/xmp/preview")
def xmp_preview(session_id: RowId, request: Request) -> dict:
    """Quanti XMP verrebbero scritti (originali / copie), senza scrivere nulla."""
    conn = connect()
    try:
        _session_or_404(conn, session_id)
        try:
            return run_xmp(conn, session_id, request.app.state.config, write=False)
        except ExportError as err:
            raise fail(err.status, err.kind) from None
        except OSError:
            raise fail(409, "xmp_failed") from None
    finally:
        conn.close()


@router.post("/{session_id}/xmp")
def xmp_write(session_id: RowId, request: Request) -> dict:
    """Scrive gli XMP: solo su richiesta esplicita dell'utente (pulsante nell'interfaccia)."""
    conn = connect()
    try:
        _session_or_404(conn, session_id)
        try:
            _begin(session_id)  # niente XMP durante un'esportazione o un'eliminazione
        except ExportError as err:
            raise fail(err.status, err.kind) from None
        try:
            out = run_xmp(conn, session_id, request.app.state.config, write=True)
            touch_session(conn, session_id)
            conn.commit()
            return out
        except ExportError as err:
            raise fail(err.status, err.kind) from None
        except OSError:
            raise fail(409, "xmp_failed") from None
        finally:
            _end(session_id)
    finally:
        conn.close()
