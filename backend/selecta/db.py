"""SQLite: creazione automatica delle tabelle dello schema di partenza.

Le tabelle usano `IF NOT EXISTS`: un secondo avvio non cancella né altera i dati esistenti.
Le fasi successive aggiungono colonne e migrazioni incrementando `SCHEMA_VERSION`.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from .config import db_path

SCHEMA_VERSION = 12

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL DEFAULT '',
    folder      TEXT NOT NULL,
    genre       TEXT NOT NULL DEFAULT '',
    strictness  TEXT NOT NULL DEFAULT 'normal',
    status      TEXT NOT NULL DEFAULT 'new',
    recursive   INTEGER NOT NULL DEFAULT 1,
    total       INTEGER NOT NULL DEFAULT 0,
    processed   INTEGER NOT NULL DEFAULT 0,
    skipped     INTEGER NOT NULL DEFAULT 0,
    analysis_status TEXT NOT NULL DEFAULT 'pending',
    analyzed    INTEGER NOT NULL DEFAULT 0,
    groups_key    TEXT NOT NULL DEFAULT '',   -- impronta di dati e soglie dei gruppi calcolati
    groups_manual INTEGER NOT NULL DEFAULT 0, -- 1 = l'utente ha modificato i gruppi a mano
    eval_status   TEXT NOT NULL DEFAULT 'idle',  -- valutazione AI (Fase 7)
    eval_error    TEXT NOT NULL DEFAULT '',      -- tipo d'errore che l'ha fermata
    eval_total    INTEGER NOT NULL DEFAULT 0,    -- candidati dell'ultima valutazione
    eval_done     INTEGER NOT NULL DEFAULT 0,    -- candidati con un risultato (anche da cache)
    eval_cached   INTEGER NOT NULL DEFAULT 0,    -- di cui presi dalla cache
    eval_errors   INTEGER NOT NULL DEFAULT 0,    -- candidati non valutati (risposta non valida…)
    eval_provider TEXT NOT NULL DEFAULT '',      -- chiave dei risultati mostrati: provider,
    eval_local    INTEGER NOT NULL DEFAULT 0,    -- endpoint loopback dell'ultima valutazione
    eval_model    TEXT NOT NULL DEFAULT '',      -- modello e versione del prompt dell'ultima
    eval_prompt   TEXT NOT NULL DEFAULT '',      -- valutazione avviata
    eval_req_from INTEGER NOT NULL DEFAULT 0,    -- ultimo ai_requests.id prima di questa
                                                 -- valutazione: i contatori la isolano
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- File saltati durante l'importazione (corrotti o illeggibili), per segnalarli all'utente.
CREATE TABLE IF NOT EXISTS import_errors (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    path        TEXT NOT NULL,
    reason      TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'error'  -- (Fase 11) 'error' = saltato, 'notice' = avviso
);

CREATE TABLE IF NOT EXISTS photos (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    path          TEXT NOT NULL,
    file_hash     TEXT NOT NULL DEFAULT '',
    taken_at      TEXT,
    camera        TEXT,
    lens          TEXT,
    shutter       TEXT,
    aperture      TEXT,
    iso           INTEGER,
    preview_path  TEXT,
    -- Fase 11: 'jpeg' | 'raw'. Per un RAW `path` è il RAW (file principale) e
    -- `companion_path` il JPEG con lo stesso nome nella stessa cartella (NULL se non c'è).
    kind           TEXT NOT NULL DEFAULT 'jpeg',
    companion_path TEXT,
    -- origine della data di scatto: 'exif' | 'raw_header' | 'file_date' (ripiego)
    meta_source    TEXT NOT NULL DEFAULT 'exif',
    -- origine dell'anteprima: 'jpeg' | 'companion' | 'embedded' | 'developed' (half_size)
    preview_source TEXT NOT NULL DEFAULT 'jpeg',
    UNIQUE (session_id, path)
);

-- Metriche grezze dell'analisi locale (Fase 4). Le soglie stanno in config.toml e si applicano
-- alla lettura, quindi qui non si salvano i giudizi. `blurred` è rimasta dalla Fase 1 e non si usa.
CREATE TABLE IF NOT EXISTS photo_metrics (
    photo_id          INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE,
    sharpness         REAL,
    blurred           INTEGER,
    exposure          REAL,   -- luminosità media 0-1
    phash             TEXT,   -- hash percettivo a 64 bit, 16 cifre esadecimali
    motion_ratio      REAL,   -- NULL = non valutabile (poco dettaglio)
    motion_agreement  REAL,
    histogram         BLOB,   -- 256 contatori uint32 little-endian
    signature         BLOB,   -- miniatura 64x64 in grigi
    algo_version      INTEGER NOT NULL DEFAULT 1  -- versione dell'algoritmo (metrics.py)
);

CREATE TABLE IF NOT EXISTS groups (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id        INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    label             TEXT NOT NULL DEFAULT '',
    recommended_photo INTEGER REFERENCES photos(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS group_photos (
    group_id  INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    photo_id  INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, photo_id)
);

-- Risultati della valutazione AI (Fase 7), che fanno anche da cache: la chiave è
-- (photo_hash, provider, model, prompt_version). `photo_hash` è lo SHA-256 dell'anteprima
-- inviata. `status` = 'error' per le foto non valutate (mai usate come cache).
CREATE TABLE IF NOT EXISTS ai_results (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    photo_id        INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    provider        TEXT NOT NULL,
    model           TEXT NOT NULL,
    prompt_version  TEXT NOT NULL,
    score           REAL,
    reason          TEXT,
    tokens_in       INTEGER,
    tokens_out      INTEGER,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    photo_hash      TEXT NOT NULL DEFAULT '',
    defects         TEXT NOT NULL DEFAULT '[]',  -- JSON: elenco di stringhe brevi
    ai_best         INTEGER NOT NULL DEFAULT 0,  -- 1 = indicata dall'AI come migliore del gruppo
    status          TEXT NOT NULL DEFAULT 'ok',
    error           TEXT NOT NULL DEFAULT '',
    cached          INTEGER NOT NULL DEFAULT 0   -- 1 = copiato dalla cache (nessuna richiesta)
);

-- Una riga per ogni richiesta inviata davvero al provider (anche la riprova di un JSON non
-- valido): token dichiarati dal provider e costo stimato con i prezzi del catalogo.
CREATE TABLE IF NOT EXISTS ai_requests (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    provider    TEXT NOT NULL,
    model       TEXT NOT NULL,
    photos      INTEGER NOT NULL,
    tokens_in   INTEGER NOT NULL DEFAULT 0,
    tokens_out  INTEGER NOT NULL DEFAULT 0,
    cost        REAL NOT NULL DEFAULT 0,
    outcome     TEXT NOT NULL,  -- ok, invalid_json, oppure il tipo d'errore del provider
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    duration_ms INTEGER, -- (Fase 9) durata della chiamata al provider; NULL per le righe vecchie
    local       INTEGER NOT NULL DEFAULT 0  -- endpoint loopback; 1 per Ollama/custom locale
);

CREATE TABLE IF NOT EXISTS decisions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    photo_id    INTEGER REFERENCES photos(id) ON DELETE CASCADE,
    group_id    INTEGER REFERENCES groups(id) ON DELETE CASCADE,
    choice      TEXT NOT NULL,
    source      TEXT NOT NULL CHECK (source IN ('ai', 'user')),
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Fase 10: registro delle correzioni (apprendimento dei gusti). Una riga per ogni decisione
-- dell'utente diversa dalla proposta dell'AI. La scelta dell'utente NON si copia: si legge da
-- `decisions` (chiave esterna, una riga al massimo per decisione); qui sta solo l'istantanea
-- di ciò che l'AI aveva detto della foto in quel momento. Mai percorsi né nomi di file.
-- Eliminare la decisione (scelta annullata, sessione eliminata) elimina la correzione.
CREATE TABLE IF NOT EXISTS corrections (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id  INTEGER NOT NULL UNIQUE REFERENCES decisions(id) ON DELETE CASCADE,
    provider     TEXT NOT NULL,
    model        TEXT NOT NULL,
    score        REAL,
    defects      TEXT NOT NULL DEFAULT '[]',  -- JSON: elenco di stringhe brevi
    reason       TEXT NOT NULL DEFAULT '',    -- motivazione breve dell'AI
    local        INTEGER NOT NULL DEFAULT 0,  -- note scritte da un endpoint loopback
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_import_errors_session ON import_errors(session_id);
CREATE INDEX IF NOT EXISTS idx_photos_session ON photos(session_id);
CREATE INDEX IF NOT EXISTS idx_groups_session ON groups(session_id);
CREATE INDEX IF NOT EXISTS idx_group_photos_photo ON group_photos(photo_id);
CREATE INDEX IF NOT EXISTS idx_decisions_session ON decisions(session_id);
-- Fase 8: una riga per foto e origine (scelta dell'AI e correzione dell'utente restano distinte).
CREATE UNIQUE INDEX IF NOT EXISTS idx_decisions_photo_source
    ON decisions(session_id, photo_id, source);
CREATE INDEX IF NOT EXISTS idx_ai_requests_session ON ai_requests(session_id);
"""

# Indici sulle colonne aggiunte nella versione 7: si creano dopo la migrazione (nei database
# vecchi le colonne non esistono ancora quando gira `_SCHEMA`).
_INDEXES_V7 = """
CREATE INDEX IF NOT EXISTS idx_ai_results_photo ON ai_results(photo_id);
CREATE INDEX IF NOT EXISTS idx_ai_results_key
    ON ai_results(photo_hash, provider, model, prompt_version, status);
"""

# Fase 11: metadati di un RAW già in cache (stessa chiave dell'anteprima, `importer.py`).
_INDEXES_V11 = """
CREATE INDEX IF NOT EXISTS idx_photos_file_hash ON photos(file_hash);
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    # timeout: il job in background e le richieste API usano connessioni diverse.
    conn = sqlite3.connect(path or db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# Colonne aggiunte alla tabella `sessions` dopo la versione 1 dello schema.
_SESSIONS_V2_COLUMNS = {
    "recursive": "INTEGER NOT NULL DEFAULT 1",
    "total": "INTEGER NOT NULL DEFAULT 0",
    "processed": "INTEGER NOT NULL DEFAULT 0",
    "skipped": "INTEGER NOT NULL DEFAULT 0",
}
# Versione 3 (Fase 3): nome della sessione scelto dall'utente.
_SESSIONS_V3_COLUMNS = {"name": "TEXT NOT NULL DEFAULT ''"}
# Versione 4 (Fase 4): avanzamento dell'analisi locale e colonne delle metriche.
_SESSIONS_V4_COLUMNS = {
    "analysis_status": "TEXT NOT NULL DEFAULT 'pending'",
    "analyzed": "INTEGER NOT NULL DEFAULT 0",
}
_METRICS_V4_COLUMNS = {
    "motion_ratio": "REAL",
    "motion_agreement": "REAL",
    "histogram": "BLOB",
    "signature": "BLOB",
}
# Versione 5 (correzioni della Fase 4): versione dell'algoritmo con cui sono state calcolate.
_METRICS_V5_COLUMNS = {"algo_version": "INTEGER NOT NULL DEFAULT 1"}


# Versione 6 (Fase 5): cache dei gruppi (impronta) e protezione delle modifiche manuali.
_SESSIONS_V6_COLUMNS = {
    "groups_key": "TEXT NOT NULL DEFAULT ''",
    "groups_manual": "INTEGER NOT NULL DEFAULT 0",
}


# Versione 7 (Fase 7): valutazione AI (stato nella sessione, chiave della cache nei risultati).
_SESSIONS_V7_COLUMNS = {
    "eval_status": "TEXT NOT NULL DEFAULT 'idle'",
    "eval_error": "TEXT NOT NULL DEFAULT ''",
    "eval_total": "INTEGER NOT NULL DEFAULT 0",
    "eval_done": "INTEGER NOT NULL DEFAULT 0",
    "eval_cached": "INTEGER NOT NULL DEFAULT 0",
    "eval_errors": "INTEGER NOT NULL DEFAULT 0",
    "eval_provider": "TEXT NOT NULL DEFAULT ''",
    "eval_model": "TEXT NOT NULL DEFAULT ''",
    "eval_prompt": "TEXT NOT NULL DEFAULT ''",
    "eval_req_from": "INTEGER NOT NULL DEFAULT 0",
}
_AI_RESULTS_V7_COLUMNS = {
    "photo_hash": "TEXT NOT NULL DEFAULT ''",
    "defects": "TEXT NOT NULL DEFAULT '[]'",
    "ai_best": "INTEGER NOT NULL DEFAULT 0",
    "status": "TEXT NOT NULL DEFAULT 'ok'",
    "error": "TEXT NOT NULL DEFAULT ''",
    "cached": "INTEGER NOT NULL DEFAULT 0",
}


# Fase 9: durata di ogni richiesta al provider (le righe precedenti restano NULL).
_AI_REQUESTS_V9_COLUMNS = {"duration_ms": "INTEGER"}


# Fase 11: RAW, coppie RAW+JPEG e avvisi dell'importazione. Le righe vecchie sono JPEG.
_PHOTOS_V11_COLUMNS = {
    "kind": "TEXT NOT NULL DEFAULT 'jpeg'",
    "companion_path": "TEXT",
    "meta_source": "TEXT NOT NULL DEFAULT 'exif'",
    "preview_source": "TEXT NOT NULL DEFAULT 'jpeg'",
}
_IMPORT_ERRORS_V11_COLUMNS = {"kind": "TEXT NOT NULL DEFAULT 'error'"}

# Fase 12: località dell'endpoint effettivo per custom, necessaria a privacy e statistiche.
_SESSIONS_V12_COLUMNS = {"eval_local": "INTEGER NOT NULL DEFAULT 0"}
_AI_REQUESTS_V12_COLUMNS = {"local": "INTEGER NOT NULL DEFAULT 0"}
_CORRECTIONS_V12_COLUMNS = {"local": "INTEGER NOT NULL DEFAULT 0"}


def _migrate(conn: sqlite3.Connection) -> None:
    """Porta un database creato con una versione precedente allo schema attuale."""
    _add_missing(
        conn,
        "sessions",
        {
            **_SESSIONS_V2_COLUMNS,
            **_SESSIONS_V3_COLUMNS,
            **_SESSIONS_V4_COLUMNS,
            **_SESSIONS_V6_COLUMNS,
            **_SESSIONS_V7_COLUMNS,
            **_SESSIONS_V12_COLUMNS,
        },
    )
    _add_missing(conn, "photo_metrics", {**_METRICS_V4_COLUMNS, **_METRICS_V5_COLUMNS})
    _add_missing(conn, "ai_results", _AI_RESULTS_V7_COLUMNS)
    _add_missing(conn, "ai_requests", {**_AI_REQUESTS_V9_COLUMNS, **_AI_REQUESTS_V12_COLUMNS})
    _add_missing(conn, "corrections", _CORRECTIONS_V12_COLUMNS)
    _add_missing(conn, "photos", _PHOTOS_V11_COLUMNS)
    _add_missing(conn, "import_errors", _IMPORT_ERRORS_V11_COLUMNS)
    # Le righe legacy di Ollama sono locali; i provider custom hanno il flag salvato al momento
    # della valutazione, quindi non vengono classificati dal nome del provider. La guardia sul
    # flag rende il backfill una no-op dopo il primo passaggio: `init_db` richiama `_migrate` a
    # ogni avvio e non deve riscrivere tutte le righe Ollama ogni volta.
    conn.execute(
        "UPDATE sessions SET eval_local = 1 WHERE eval_provider = 'ollama' AND eval_local = 0"
    )
    conn.execute("UPDATE ai_requests SET local = 1 WHERE provider = 'ollama' AND local = 0")
    conn.execute("UPDATE corrections SET local = 1 WHERE provider = 'ollama' AND local = 0")
    conn.executescript(_INDEXES_V7)
    conn.executescript(_INDEXES_V11)
    _discard_outdated_metrics(conn)


def _discard_outdated_metrics(conn: sqlite3.Connection) -> None:
    """Toglie le metriche calcolate con un algoritmo precedente (valori non confrontabili).

    Sono dati derivati dalle anteprime in cache, non dati dell'utente: si ricalcolano con
    `POST /api/sessions/{id}/analyze`. Le sessioni coinvolte tornano ad analisi «pending»
    (all'avvio `mark_interrupted` le mostra come interrotte, con il pulsante per riprendere).
    """
    from .metrics import METRICS_VERSION  # import locale: db non dipende da OpenCV all'import

    stale = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT p.session_id FROM photo_metrics m JOIN photos p ON p.id = m.photo_id "
            "WHERE m.algo_version IS NOT ?",
            (METRICS_VERSION,),
        )
    ]
    conn.execute("DELETE FROM photo_metrics WHERE algo_version IS NOT ?", (METRICS_VERSION,))
    for sid in stale:
        conn.execute(
            "UPDATE sessions SET analysis_status = 'pending', analyzed = "
            "(SELECT COUNT(*) FROM photo_metrics m JOIN photos p ON p.id = m.photo_id "
            "WHERE p.session_id = ?) WHERE id = ? AND status = 'done'",
            (sid, sid),
        )


def _add_missing(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    have = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, decl in columns.items():
        if name not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def init_db(path: Path | None = None) -> Path:
    """Crea il database e le tabelle se mancano; non tocca i dati esistenti."""
    target = path or db_path()
    conn = connect(target)
    try:
        conn.executescript(_SCHEMA)
        _migrate(conn)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version < SCHEMA_VERSION:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
    finally:
        conn.close()
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target


def touch_session(conn: sqlite3.Connection, session_id: int) -> None:
    """Segna l'ultima attività della sessione (serve al tempo trascorso delle statistiche).

    Non fa commit: lo fa chi chiama, insieme al resto delle modifiche."""
    conn.execute("UPDATE sessions SET updated_at = datetime('now') WHERE id = ?", (session_id,))
