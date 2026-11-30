#!/usr/bin/env python3
"""Confronto dei modelli per la prova C4 della Fase 9 (sola lettura, fuori dall'app).

Uso:
    python scripts/confronto_modelli.py --db <selecta.db> --choices scelte.csv [--session N]

`scelte.csv` contiene le scelte dell'utente, una riga per foto, con intestazione:
    file,scene,decision
    IMG_0001.jpg,1,keep
    IMG_0002.jpg,1,reject
`file` è il nome del file (senza cartella), `scene` un'etichetta qualsiasi della scena,
`decision` è `keep` oppure `reject`.

Per ogni combinazione (provider, modello, versione del prompt) presente in `ai_results` per la
sessione stampa:
- coincidenza per foto: quota di foto del CSV in cui la decisione dell'AI (tenuta = la foto
  con il punteggio più alto della scena del CSV) coincide con quella dell'utente;
- coincidenza per scena: quota di scene del CSV in cui la foto scelta dall'AI è tra quelle
  tenute dall'utente;
- richieste, token in ingresso e in uscita e costo registrati in `ai_requests` per quel
  provider e modello (il costo è quello calcolato con i prezzi in vigore al momento);
- tempo: somma delle durate delle chiamate al provider (`ai_requests.duration_ms`, registrata
  dalla Fase 9 con un orologio monotonico); con richieste in parallelo è il tempo di API, non
  quello sull'orologio. Le righe precedenti alla Fase 9 non hanno durata e non si contano: se
  la durata c'è solo per alcune richieste il tempo ha un asterisco e, sotto la riga del modello,
  compare «time from N of M requests»;
- errori: foto con esito di errore in `ai_results` e richieste non riuscite in `ai_requests`.

`ai_results` conserva un risultato per (foto, provider, modello, versione del prompt): un
modello nuovo NON sostituisce il precedente, quindi basta valutare la stessa sessione con un
modello alla volta (cambiandolo nelle Impostazioni) e poi lanciare questo script.

Il database si apre in sola lettura: lo script non scrive nulla e non usa la rete.
"""

from __future__ import annotations

import argparse
import csv
import sqlite3
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

DECISIONS = ("keep", "reject")


@dataclass
class ModelReport:
    provider: str
    model: str
    prompt_version: str
    photos_agree: int = 0
    photos_total: int = 0
    scenes_agree: int = 0
    scenes_total: int = 0
    requests: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float = 0.0
    seconds: float | None = None  # somma delle durate (None se nessuna è registrata)
    timed_requests: int = 0  # richieste con la durata registrata
    photo_errors: int = 0
    request_errors: int = 0
    missing: list[str] = field(default_factory=list)  # foto del CSV senza punteggio

    @property
    def photo_rate(self) -> float | None:
        return self.photos_agree / self.photos_total if self.photos_total else None

    @property
    def time_partial(self) -> bool:
        return 0 < self.timed_requests < self.requests

    @property
    def scene_rate(self) -> float | None:
        return self.scenes_agree / self.scenes_total if self.scenes_total else None


def read_choices(path: Path) -> list[tuple[str, str, str]]:
    """Righe (file, scena, decisione) del CSV. Solleva ValueError se il formato è sbagliato."""
    out = []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None or not {"file", "scene", "decision"} <= {
            (n or "").strip().lower() for n in reader.fieldnames
        }:
            raise ValueError("the CSV needs the columns file, scene, decision")
        for n, row in enumerate(reader, start=2):
            row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            decision = row["decision"].lower()
            if not row["file"] or decision not in DECISIONS:
                raise ValueError(f"line {n}: file and decision (keep/reject) are required")
            out.append((Path(row["file"].replace("\\", "/")).name, row["scene"], decision))
    return out


def open_readonly(db: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def pick_session(conn: sqlite3.Connection, session: int | None) -> int:
    ids = [r[0] for r in conn.execute("SELECT id FROM sessions ORDER BY id")]
    if session is not None:
        if session not in ids:
            raise ValueError(f"session {session} not found")
        return session
    if len(ids) != 1:
        raise ValueError(f"the database has {len(ids)} sessions: choose one with --session")
    return ids[0]


def compare(conn: sqlite3.Connection, session_id: int, choices) -> list[ModelReport]:
    by_name: dict[str, list[int]] = defaultdict(list)
    for r in conn.execute("SELECT id, path FROM photos WHERE session_id = ?", (session_id,)):
        by_name[Path(r["path"].replace("\\", "/")).name].append(r["id"])

    # Scene e decisioni dell'utente, solo per le foto trovate (un nome ripetuto è ambiguo).
    user: dict[int, str] = {}
    scenes: dict[str, list[int]] = defaultdict(list)
    for name, scene, decision in choices:
        ids = by_name.get(name, [])
        if len(ids) != 1:
            continue
        user[ids[0]] = decision
        scenes[scene].append(ids[0])

    reports: list[ModelReport] = []
    keys = conn.execute(
        "SELECT DISTINCT a.provider, a.model, a.prompt_version FROM ai_results a "
        "JOIN photos p ON p.id = a.photo_id WHERE p.session_id = ? "
        "ORDER BY a.provider, a.model, a.prompt_version",
        (session_id,),
    ).fetchall()
    for k in keys:
        rep = ModelReport(k["provider"], k["model"], k["prompt_version"])
        results = {
            r["photo_id"]: r
            for r in conn.execute(
                "SELECT a.photo_id, a.score, a.ai_best, a.status FROM ai_results a "
                "JOIN photos p ON p.id = a.photo_id WHERE p.session_id = ? "
                "AND a.provider = ? AND a.model = ? AND a.prompt_version = ?",
                (session_id, rep.provider, rep.model, rep.prompt_version),
            )
        }
        rep.photo_errors = sum(1 for r in results.values() if r["status"] != "ok")
        for members in scenes.values():
            scored = [
                (results[pid]["score"], results[pid]["ai_best"], -pos, pid)
                for pos, pid in enumerate(members)
                if pid in results and results[pid]["status"] == "ok"
            ]
            pick = max(scored)[3] if scored else None
            for pid in members:
                ai = "keep" if pid == pick else "reject"
                if pid not in results or results[pid]["status"] != "ok":
                    rep.missing.append(str(pid))
                rep.photos_total += 1
                rep.photos_agree += ai == user[pid]
            if any(user[pid] == "keep" for pid in members):
                rep.scenes_total += 1
                rep.scenes_agree += pick is not None and user[pick] == "keep"
        req = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(tokens_in), 0) AS tin, "
            "COALESCE(SUM(tokens_out), 0) AS tout, COALESCE(SUM(cost), 0) AS cost, "
            "SUM(outcome != 'ok') AS errors, SUM(duration_ms) AS ms, "
            "COUNT(duration_ms) AS timed "
            "FROM ai_requests WHERE session_id = ? AND provider = ? AND model = ?",
            (session_id, rep.provider, rep.model),
        ).fetchone()
        rep.requests, rep.tokens_in, rep.tokens_out = req["n"], req["tin"], req["tout"]
        rep.cost, rep.request_errors = req["cost"], req["errors"] or 0
        rep.timed_requests = req["timed"]
        if req["ms"] is not None:  # SUM ignora i NULL delle righe vecchie
            rep.seconds = req["ms"] / 1000
        reports.append(rep)
    return reports


def _pct(v: float | None) -> str:
    return "-" if v is None else f"{v * 100:.1f}%"


def format_reports(reports: list[ModelReport], matched: int, total: int) -> str:
    lines = [f"Photos in the CSV found in the session: {matched} of {total}", ""]
    header = (
        f"{'provider/model':<34} {'photos':>7} {'scenes':>7} {'req':>5} {'tok in':>9} "
        f"{'tok out':>8} {'cost $':>9} {'time s':>7} {'errors':>7}"
    )
    lines += [header, "-" * len(header)]
    for r in reports:
        time = "-" if r.seconds is None else f"{r.seconds:.1f}" + ("*" if r.time_partial else "")
        lines.append(
            f"{(r.provider + '/' + r.model)[:34]:<34} {_pct(r.photo_rate):>7} "
            f"{_pct(r.scene_rate):>7} {r.requests:>5} {r.tokens_in:>9} {r.tokens_out:>8} "
            f"{r.cost:>9.4f} {time:>7} "
            f"{r.photo_errors + r.request_errors:>7}"
        )
        if r.time_partial:
            lines.append(f"    * time from {r.timed_requests} of {r.requests} requests")
        lines.append(f"    prompt: {r.prompt_version}")
        if r.missing:
            lines.append(f"    {len(r.missing)} photos of the CSV without a score from this model")
    versions = defaultdict(set)
    for r in reports:
        versions[(r.provider, r.model)].add(r.prompt_version)
    if any(len(v) > 1 for v in versions.values()):
        lines.append("")
        lines.append(
            "Note: a model with more prompt versions (profile or rigor changed) shares "
            "requests, tokens, cost and time across those rows."
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", required=True, type=Path, help="selecta.db (read only)")
    parser.add_argument("--choices", required=True, type=Path, help="CSV: file,scene,decision")
    parser.add_argument("--session", type=int, default=None, help="session id")
    args = parser.parse_args(argv)
    try:
        choices = read_choices(args.choices)
        conn = open_readonly(args.db)
    except (OSError, ValueError, sqlite3.Error) as err:
        print(f"Error: {err}", file=sys.stderr)
        return 2
    try:
        sid = pick_session(conn, args.session)
        reports = compare(conn, sid, choices)
        names = {
            Path(r[0].replace("\\", "/")).name
            for r in conn.execute("SELECT path FROM photos WHERE session_id = ?", (sid,))
        }
    except (ValueError, sqlite3.Error) as err:
        print(f"Error: {err}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    matched = sum(1 for name, _, _ in choices if name in names)
    print(f"Session {sid}")
    print(format_reports(reports, matched, len(choices)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
