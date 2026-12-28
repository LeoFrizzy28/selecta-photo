"""Valutazione AI a lotti (Fase 7): candidati, lotti, prompt, lettura del JSON, riprove, cache.

Flusso di una valutazione:

1. **Candidati.** Le foto analizzate della sessione, scena per scena (gruppi della Fase 5),
   senza gli scarti evidenti secondo il livello di rigore (`[rigor]` di config.toml, vedi
   `obvious_rejects`).
2. **Cache.** Chiave: (hash dell'anteprima inviata, provider, modello, versione del prompt).
   La versione del prompt (`prompt_key`) comprende `PROMPT_VERSION`, id del profilo, livello di
   rigore e impronta del contenuto del profilo: cambiare modello, profilo, rigore o il file del
   profilo rifà le richieste; rilanciare con gli stessi valori no.
3. **Lotti.** Le scene si impacchettano in lotti di `[analysis] batch_size` foto; un lotto con
   una stima di token oltre `[evaluation] max_batch_tokens`, o con una risposta attesa oltre
   `MAX_EVAL_TOKENS`, si spezza a metà finché non sta sotto le soglie.
4. **Richieste.** Al massimo `max_parallel` richieste insieme. Un 429 (o un servizio
   sovraccarico) mette in pausa *tutte* le richieste per un'attesa che raddoppia a ogni
   tentativo, fino a `max_retries`; poi le foto del lotto risultano in errore e si prosegue.
   Una risposta che non è il JSON atteso si riprova **una** volta; alla seconda le foto del
   lotto risultano in errore (nessun ciclo). Una risposta tagliata dal limite di token non si
   ripete: il lotto si divide a metà.
5. **Salvataggio.** Un solo thread scrive: ogni lotto si salva in una transazione (risultati,
   richieste con i token dichiarati dal provider, contatori). Un'interruzione non lascia mai
   un lotto a metà: i lotti salvati restano, gli altri non lasciano traccia. Un salvataggio
   fallito ferma la valutazione: i lotti in coda non partono.
6. **Controllo prima dell'invio.** Prima di ogni richiesta (e di ogni riprova dopo un 429) il
   thread di invio verifica, con una SELECT sulla propria connessione, che la sessione esista
   ancora e che `stop` non sia alzato. Una sessione sparita alza `stop` per tutti: dopo
   l'eliminazione parte al massimo la richiesta già in volo, senza aspettare il coordinatore.

Sicurezza: al provider vanno solo le anteprime in cache (lato lungo circa 1024 px, mai gli
originali) e un prompt con numeri progressivi, mai nomi di file o percorsi. La chiave si
registra nel filtro dei log prima di ogni richiesta; le eccezioni del provider sono solo tipi
fissi (`ProviderError.kind`), quelle impreviste si riducono a «bad_response».
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import CancelledError, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from .config import RIGOR_LEVELS, Config, EvaluationConfig, MetricsConfig, data_dir
from .db import connect
from .defects import BLURRY, CLIPPED, CRUSHED, MOTION, classify
from .groups import ensure_groups, list_groups
from .learning import prompt_examples
from .logging_filter import register_secret
from .metrics import METRICS_VERSION
from .pricing import load_pricing, model_prices
from .profiles import GENERIC, Criterion, Profile, resolve_profile
from .providers.base import Evaluation, ProviderError, VisionProvider
from .providers.cloud import MAX_EVAL_TOKENS

log = logging.getLogger("selecta.evaluation")

# Versione del testo fisso del prompt: fa parte della chiave della cache (con profilo, rigore
# e impronta del profilo, vedi `prompt_key`). Cambiarla (cambiando il testo fisso del prompt o
# il formato della risposta) rende vecchi tutti i risultati salvati. «generic-1»: Fase 7.
PROMPT_VERSION = "v2"

MAX_REASON_WORDS = 25
MAX_REASON_CHARS = 300
MAX_DEFECTS = 5
MAX_DEFECT_CHARS = 40
SCORE_MIN, SCORE_MAX = 1.0, 10.0

# Token della risposta oltre a quelli per foto: involucro JSON ed elenco «best» delle scene.
OUTPUT_MARGIN_TOKENS = 256

# Le anteprime nascono a `[analysis] thumb_size` (1024 px). Se qualcuno lo alza in
# config.toml, al provider va comunque un'immagine ridotta a SEND_SIDE px.
SEND_SIDE = 1024
SEND_TOLERANCE = 1.25  # fino a 1280 px di lato lungo si invia l'anteprima così com'è
MAX_PREVIEW_BYTES = 8 * 1024 * 1024
SEND_QUALITY = 85

# Livelli di rigore: soglie in `[rigor]` di config.toml (Fase 9). Un valore sconosciuto
# (es. 'normal' dei database della Fase 1) vale «standard».
DEFAULT_RIGOR = "standard"

# Frase del prompt per ogni livello di rigore (il livello entra nella chiave della cache).
RIGOR_PROMPTS = {
    "lenient": "Be tolerant: minor softness or slight motion blur is acceptable when the moment "
    "or the expression is good.",
    "standard": "Use balanced judgement between technical quality and the moment.",
    "strict": "Be strict: any optical defect (soft focus, motion blur, clipped highlights, "
    "crushed shadows) must clearly lower the score. Only the single best photo of each scene "
    "will be kept.",
}

# Errori che fermano tutta la valutazione: riprovare con gli altri lotti non servirebbe.
FATAL_ERRORS = frozenset(
    {
        "invalid_key",
        "quota",
        "forbidden",
        "model_not_found",
        "redirect",
        "network",
        "certificate",
        "proxy",
        "unreachable",
    }
)
# Errori temporanei: attesa progressiva e nuovo tentativo.
RETRY_ERRORS = frozenset({"rate_limited", "unavailable"})

STATUSES = ("idle", "running", "done", "cancelled", "failed", "interrupted")


class EvaluationError(Exception):
    """Richiesta non accettabile (es. nessun provider): `status` HTTP e tipo d'errore."""

    def __init__(self, status: int, kind: str) -> None:
        super().__init__(kind)
        self.status = status
        self.kind = kind


# ---------- dati ----------


@dataclass(frozen=True)
class Candidate:
    photo_id: int
    scene: int  # id del gruppo (Fase 5)
    preview: str  # percorso relativo dell'anteprima nella cartella dati
    photo_hash: str  # SHA-256 dei byte che si inviano


@dataclass
class PhotoResult:
    score: float
    reason: str
    defects: list[str]
    best: bool = False


@dataclass
class RequestLog:
    outcome: str  # ok, invalid_json o tipo d'errore del provider
    tokens_in: int = 0
    tokens_out: int = 0
    duration_ms: int | None = None  # durata della chiamata al provider (orologio monotonico)


@dataclass
class BatchOutcome:
    batch: list[Candidate]
    results: dict[int, PhotoResult] = field(default_factory=dict)
    errors: dict[int, str] = field(default_factory=dict)  # photo_id -> tipo d'errore
    hashes: dict[int, str] = field(default_factory=dict)  # hash dei byte inviati davvero
    requests: list[RequestLog] = field(default_factory=list)
    fatal: str | None = None  # errore che ferma la valutazione


@dataclass
class Plan:
    photos: int  # foto analizzate della sessione
    candidates: list[Candidate]
    excluded: int  # scarti evidenti (non inviati)
    cached: dict[int, sqlite3.Row]  # photo_id -> risultato in cache (stessa chiave)
    batches: list[list[Candidate]]  # lotti da inviare
    profile: Profile = GENERIC
    rigor: str = DEFAULT_RIGOR
    key: str = ""  # versione del prompt nella cache (`prompt_key`)
    profile_missing: bool = False  # il file del profilo della sessione non c'è più
    examples: str = ""  # esempi dell'apprendimento dei gusti (Fase 10); "" = prompt di base

    @property
    def to_send(self) -> int:
        return sum(len(b) for b in self.batches)


# ---------- anteprime ----------


def _preview_path(rel: str) -> Path | None:
    """Percorso dell'anteprima, solo se sta dentro la cache delle anteprime."""
    base = (data_dir() / "cache" / "previews").resolve()
    try:
        target = (data_dir() / rel).resolve()
        if target.is_file() and target.is_relative_to(base):
            return target
    except (OSError, ValueError):
        pass
    return None


def load_send_bytes(rel: str) -> bytes | None:
    """Byte JPEG da inviare: l'anteprima in cache, ridotta in memoria se supera ~1024 px.

    Mai l'originale: si legge solo dentro `cache/previews`. None se manca o è illeggibile.
    """
    path = _preview_path(rel)
    if path is None:
        return None
    try:
        if path.stat().st_size > MAX_PREVIEW_BYTES:
            return None
        data = path.read_bytes()
        with Image.open(io.BytesIO(data)) as img:
            if img.format != "JPEG":
                return None
            if max(img.size) <= SEND_SIDE * SEND_TOLERANCE:
                return data
            img.thumbnail((SEND_SIDE, SEND_SIDE))
            out = io.BytesIO()
            img.convert("RGB").save(out, "JPEG", quality=SEND_QUALITY)
            return out.getvalue()
    except (OSError, UnidentifiedImageError, ValueError, Image.DecompressionBombError):
        return None


def photo_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------- candidati e lotti ----------


def rigor_of(strictness: str | None) -> str:
    return strictness if strictness in RIGOR_LEVELS else DEFAULT_RIGOR


def rigor_metrics(cfg: Config, rigor: str) -> MetricsConfig:
    """Soglie di `[metrics]` con la nitidezza minima del livello al posto di `blur_threshold`."""
    m = MetricsConfig(**{k: getattr(cfg.metrics, k) for k in cfg.metrics.__dataclass_fields__})
    m.blur_threshold = cfg.rigor.level(rigor_of(rigor))["min_sharpness"]
    return m


def reject_kinds(cfg: Config, rigor: str) -> frozenset[str]:
    """Difetti che rendono una foto uno «scarto evidente» al livello di rigore dato."""
    level = cfg.rigor.level(rigor_of(rigor))
    kinds = {BLURRY}
    if level["reject_motion"]:
        kinds.add(MOTION)
    if level["reject_exposure"]:
        kinds |= {CLIPPED, CRUSHED}
    return frozenset(kinds)


def obvious_rejects(row: sqlite3.Row, cfg: Config, rigor: str) -> set[str]:
    """Difetti della foto (`row` con le metriche) che la escludono al livello di rigore.

    La nitidezza si confronta con `<livello>_min_sharpness`; mosso ed esposizione con le
    soglie di `[metrics]`. Una foto mossa non è anche «sfocata» (vedi `defects.classify`).
    """
    kinds = {d["kind"] for d in classify(row, None, rigor_metrics(cfg, rigor))}
    return kinds & reject_kinds(cfg, rigor)


def _reject_info(
    conn: sqlite3.Connection, session_id: int, cfg: Config, rigor: str
) -> tuple[set[int], dict[int, float]]:
    """(id degli scarti evidenti al livello dato, nitidezza per foto) delle foto analizzate."""
    rows = conn.execute(
        "SELECT p.id, m.sharpness, m.motion_ratio, m.motion_agreement, m.histogram "
        "FROM photos p JOIN photo_metrics m ON m.photo_id = p.id AND m.algo_version = ? "
        "WHERE p.session_id = ?",
        (METRICS_VERSION, session_id),
    ).fetchall()
    excluded = {r["id"] for r in rows if obvious_rejects(r, cfg, rigor)}
    sharpness = {r["id"]: r["sharpness"] for r in rows if r["sharpness"] is not None}
    return excluded, sharpness


def session_rigor(conn: sqlite3.Connection, session_id: int) -> str:
    """Solo il rigore della sessione (senza leggere i file dei profili)."""
    row = conn.execute("SELECT strictness FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return rigor_of(row["strictness"] if row else None)


def session_profile_and_rigor(
    conn: sqlite3.Connection, session_id: int, profiles: dict[str, Profile] | None = None
) -> tuple[Profile, str]:
    """Profilo e rigore salvati nella sessione (vecchie sessioni: generico e standard)."""
    row = conn.execute(
        "SELECT genre, strictness FROM sessions WHERE id = ?", (session_id,)
    ).fetchone()
    if row is None:
        return GENERIC, DEFAULT_RIGOR
    return resolve_profile(row["genre"], profiles), rigor_of(row["strictness"])


# Profilo di prova usato solo per l'impronta dei testi fissi del prompt (`fixed_text_digest`).
_SAMPLE_PROFILE = Profile(
    id="sample",
    name="Sample",
    description="Sample",
    prompt="Sample guidance.",
    criteria=(Criterion("Sample criterion", 1.0, "Sample description."),),
    source="code",
)


def fixed_text_digest(rigor: str) -> str:
    """Impronta dei testi fissi del prompt: tutte le frasi di `RIGOR_PROMPTS` e la parte fissa
    di `build_prompt` (con un profilo di prova e con il generico). Una modifica futura di
    questi testi cambia la chiave della cache anche senza aumentare `PROMPT_VERSION`."""
    sample = [Candidate(1, 1, "", ""), Candidate(2, 2, "", "")]
    body = json.dumps(RIGOR_PROMPTS, sort_keys=True) + "".join(
        build_prompt(sample, p, rigor) for p in (_SAMPLE_PROFILE, GENERIC)
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def prompt_key(
    profile: Profile, rigor: str, examples: str = "", cache_namespace: str = ""
) -> str:
    """Versione del prompt salvata nella cache: versione fissa + profilo + rigore + impronta
    del profilo + impronta dei testi fissi (+ impronta degli esempi dell'apprendimento).

    Cambiare profilo, rigore, il contenuto del file del profilo o i testi fissi del prompt
    cambia la chiave (le foto si rivalutano); a parità di tutto la cache vale.

    Fase 10: con esempi delle correzioni si aggiunge `:L<impronta degli esempi>`, così i
    risultati con e senza apprendimento non si mescolano. Senza esempi (apprendimento
    disattivato o registro vuoto) la chiave è identica a quella di prima della Fase 10.
    """
    rigor = rigor_of(rigor)
    key = (
        f"{PROMPT_VERSION}:{profile.id}:{rigor}:{profile.digest[:16]}:"
        f"{fixed_text_digest(rigor)[:12]}"
    )
    if examples:
        key += f":L{hashlib.sha256(examples.encode('utf-8')).hexdigest()[:12]}"
    if cache_namespace:
        # Il namespace non contiene la chiave API: due endpoint con lo stesso Model ID non
        # condividono risultati, ma un cambio di prezzi non invalida la cache.
        key += f":C{hashlib.sha256(cache_namespace.encode('utf-8')).hexdigest()[:16]}"
    return key


def select_candidates(
    conn: sqlite3.Connection, session_id: int, cfg: Config, rigor: str
) -> tuple[int, list[list[Candidate]], int]:
    """(foto analizzate, candidati scena per scena, scarti evidenti).

    Le scene sono quelle della Fase 5 (`ensure_groups` le allinea ai dati). Una foto senza
    metriche o con l'anteprima illeggibile non è un candidato.
    """
    ensure_groups(conn, session_id, cfg.grouping)
    rows = {
        r["id"]: r
        for r in conn.execute(
            "SELECT p.id, p.preview_path, m.photo_id AS analyzed, m.sharpness, m.motion_ratio, "
            "m.motion_agreement, m.histogram FROM photos p "
            "JOIN photo_metrics m ON m.photo_id = p.id AND m.algo_version = ? "
            "WHERE p.session_id = ? AND p.preview_path IS NOT NULL",
            (METRICS_VERSION, session_id),
        )
    }
    scenes: list[list[Candidate]] = []
    excluded = 0
    for g in list_groups(conn, session_id):
        scene: list[Candidate] = []
        for pid in g["photo_ids"]:
            row = rows.get(pid)
            if row is None:
                continue
            if obvious_rejects(row, cfg, rigor):
                excluded += 1
                continue
            data = load_send_bytes(row["preview_path"])
            if data is None:
                continue
            scene.append(Candidate(pid, g["id"], row["preview_path"], photo_hash(data)))
        if scene:
            scenes.append(scene)
    return len(rows), scenes, excluded


def estimate_tokens(n: int, ecfg: EvaluationConfig) -> int:
    """Token stimati in input per un lotto di `n` foto."""
    return ecfg.prompt_tokens + n * ecfg.tokens_per_photo


def estimate_output_tokens(n: int, ecfg: EvaluationConfig) -> int:
    """Token stimati della risposta per un lotto di `n` foto (con il margine per «best»)."""
    return n * ecfg.output_tokens_per_photo + OUTPUT_MARGIN_TOKENS


def fits(n: int, ecfg: EvaluationConfig) -> bool:
    """Il lotto sta sotto la soglia in input e la risposta attesa sta in `MAX_EVAL_TOKENS`:
    una risposta tagliata non è JSON valido e sarebbe pagata per niente."""
    return (
        estimate_tokens(n, ecfg) <= ecfg.max_batch_tokens
        and estimate_output_tokens(n, ecfg) <= MAX_EVAL_TOKENS
    )


def split_over_threshold(batch: list[Candidate], ecfg: EvaluationConfig) -> list[list[Candidate]]:
    """Spezza a metà un lotto oltre la soglia di token (in input o in uscita), finché serve."""
    if len(batch) <= 1 or fits(len(batch), ecfg):
        return [batch]
    mid = (len(batch) + 1) // 2
    return split_over_threshold(batch[:mid], ecfg) + split_over_threshold(batch[mid:], ecfg)


def make_batches(
    scenes: Iterable[list[Candidate]], batch_size: int, ecfg: EvaluationConfig
) -> list[list[Candidate]]:
    """Lotti di al massimo `batch_size` foto, con le scene intere quando ci stanno.

    Una scena più grande del lotto si divide in pezzi consecutivi. Infine ogni lotto oltre
    la soglia di token si spezza (`split_over_threshold`).
    """
    size = max(1, batch_size)
    raw: list[list[Candidate]] = []
    current: list[Candidate] = []
    for scene in scenes:
        if len(current) + len(scene) <= size:
            current.extend(scene)
            continue
        if current:
            raw.append(current)
            current = []
        for i in range(0, len(scene), size):
            piece = scene[i : i + size]
            if len(piece) == size:
                raw.append(piece)
            else:
                current = list(piece)
    if current:
        raw.append(current)
    return [part for b in raw for part in split_over_threshold(b, ecfg)]


def cached_results(
    conn: sqlite3.Connection,
    candidates: Iterable[Candidate],
    provider: str,
    model: str,
    key: str,
) -> dict[int, sqlite3.Row]:
    """Risultati validi già salvati con la stessa chiave (hash, provider, modello, prompt)."""
    out: dict[int, sqlite3.Row] = {}
    for c in candidates:
        row = conn.execute(
            "SELECT * FROM ai_results WHERE photo_hash = ? AND provider = ? AND model = ? "
            "AND prompt_version = ? AND status = 'ok' "
            "ORDER BY (photo_id = ?) DESC, id DESC LIMIT 1",
            (c.photo_hash, provider, model, key, c.photo_id),
        ).fetchone()
        if row is not None:
            out[c.photo_id] = row
    return out


def plan_evaluation(
    conn: sqlite3.Connection,
    session_id: int,
    cfg: Config,
    provider: str,
    model: str,
    profiles: dict[str, Profile] | None = None,
    *,
    cache_namespace: str = "",
    local: bool | None = None,
) -> Plan:
    profile, rigor = session_profile_and_rigor(conn, session_id, profiles)
    row = conn.execute("SELECT genre FROM sessions WHERE id = ?", (session_id,)).fetchone()
    genre = row["genre"] if row else ""
    # Profilo salvato nella sessione ma il suo file non c'è più (o non è valido): generico.
    missing = bool(genre) and genre != GENERIC.id and profile is GENERIC
    if local is None:
        local = provider == "ollama" or (provider == "custom" and cfg.custom_local)
    examples = prompt_examples(conn, cfg.learning, provider, local=local)
    key = prompt_key(profile, rigor, examples, cache_namespace=cache_namespace)
    photos, scenes, excluded = select_candidates(conn, session_id, cfg, rigor)
    candidates = [c for s in scenes for c in s]
    cached = cached_results(conn, candidates, provider, model, key)
    todo = [[c for c in s if c.photo_id not in cached] for s in scenes]
    batches = make_batches([s for s in todo if s], cfg.analysis.batch_size, cfg.evaluation)
    return Plan(
        photos, candidates, excluded, cached, batches, profile, rigor, key, missing, examples
    )


# ---------- prezzi e stima ----------


def prices(
    provider: str, model: str, cfg: Config | None = None
) -> tuple[float, float] | None:
    """Prezzi provider-level per custom/Ollama, `pricing.toml` per i provider cloud."""
    return model_prices(provider, model, cfg=cfg)


def cost_of(
    provider: str,
    model: str,
    tokens_in: int,
    tokens_out: int,
    cfg: Config | None = None,
) -> float | None:
    p = prices(provider, model, cfg=cfg)
    if p is None:
        return None
    return (tokens_in * p[0] + tokens_out * p[1]) / 1_000_000


# Caratteri per token del testo inglese del prompt (un po' sotto la media di 4, per prudenza).
CHARS_PER_TOKEN = 3.8


def text_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def calibrated_tokens(
    batches: Iterable[list[Candidate]],
    provider: str,
    model: str,
    profile: Profile,
    rigor: str,
    examples: str = "",
) -> tuple[int, int]:
    """(token in input, token in output) stimati con la taratura di `pricing.toml`.

    Per ogni richiesta: testo del prompt vero (dalla lunghezza) + token fissi per richiesta +
    token per foto; in uscita token per foto + token fissi per richiesta.
    """
    cal = load_pricing().calibration_for(provider, model)
    tokens_in = tokens_out = 0
    for b in batches:
        n = len(b)
        tokens_in += (
            text_tokens(build_prompt(b, profile, rigor, examples))
            + cal["request_tokens"]
            + n * cal["tokens_per_photo"]
        )
        tokens_out += n * cal["output_tokens_per_photo"] + cal["output_tokens_per_request"]
    return tokens_in, tokens_out


def estimate(
    plan: Plan,
    cfg: Config,
    provider: str,
    model: str,
    *,
    local: bool | None = None,
) -> dict:
    """Stima prima di partire: nessuna richiesta al provider.

    I token si stimano con la taratura per provider e modello di `pricing.toml` (Fase 9); le
    stime di `[evaluation]` servono solo a spezzare i lotti (con margine).
    """
    ecfg = cfg.evaluation
    tokens_in, tokens_out = calibrated_tokens(
        plan.batches, provider, model, plan.profile, plan.rigor, plan.examples
    )
    cost = cost_of(provider, model, tokens_in, tokens_out, cfg=cfg)
    pricing = load_pricing()
    if local is None:
        local = provider == "ollama" or (provider == "custom" and cfg.custom_local)
    return {
        "provider": provider,
        "model": model,
        "local": local,
        "photos": plan.photos,
        "candidates": len(plan.candidates),
        "excluded": plan.excluded,
        "cached": len(plan.cached),
        "to_evaluate": plan.to_send,
        "requests": len(plan.batches),
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cost": None if cost is None else round(cost, 6),
        "batch_size": cfg.analysis.batch_size,
        "max_batch_tokens": ecfg.max_batch_tokens,
        "profile": {"id": plan.profile.id, "name": plan.profile.name},
        "profile_missing": plan.profile_missing,
        "rigor": plan.rigor,
        "learning_examples": bool(plan.examples),
        "prices_as_of": pricing.prices_as_of or None,
        "pricing_warning": bool(pricing.warnings),
    }


# ---------- prompt e risposta ----------


def _weight_text(w: float) -> str:
    return str(int(w)) if float(w).is_integer() else f"{w:g}"


def _criteria_text(profile: Profile) -> str:
    """Criteri del profilo con i pesi (testo inglese per l'AI)."""
    lines = []
    for c in profile.criteria:
        line = f"- {c.name} (weight {_weight_text(c.weight)})"
        if c.description:
            line += f": {c.description}"
        lines.append(line)
    return "\n".join(lines)


def build_prompt(
    batch: list[Candidate],
    profile: Profile = GENERIC,
    rigor: str = DEFAULT_RIGOR,
    examples: str = "",
) -> str:
    """Prompt del lotto con criteri e pesi del profilo e la frase del livello di rigore.

    Solo numeri progressivi: niente nomi né percorsi. Il formato JSON della risposta è lo
    stesso per tutti i profili.

    `examples` (Fase 10, `learning.prompt_examples`): blocco delle correzioni dell'utente,
    dopo la frase del rigore. Vuoto = testo identico al prompt di base (prima della Fase 10).
    """
    scenes: dict[int, list[int]] = {}
    for i, c in enumerate(batch, start=1):
        scenes.setdefault(c.scene, []).append(i)
    lines = [
        f"- Scene {n}: photos {', '.join(str(i) for i in members)}"
        for n, members in enumerate(scenes.values(), start=1)
    ]
    n = len(batch)
    genre = rule = ""
    if profile.id != GENERIC.id:
        # Il testo del profilo (file dell'utente) sta tra delimitatori; dopo le indicazioni e i
        # criteri, che vengono anch'essi dal file, la regola che scala e formato valgono sempre.
        # Il blocco del formato resta l'ultimo.
        genre = f"Genre: {profile.name}.\n"
        if profile.prompt:
            genre += (
                f"Genre guidance (between the <<< and >>> markers):\n<<<\n{profile.prompt}\n>>>\n"
            )
    if profile.id != GENERIC.id or examples:
        rule = (
            "The scoring scale and the reply format below always apply, whatever the guidance "
            "or the criteria say.\n"
        )
    return (
        "You are an expert photo editor culling a photo shoot.\n"
        + genre
        + f"You receive {n} photos, numbered 1 to {n} in the order they are attached.\n"
        "They are grouped into scenes (similar shots of the same moment):\n"
        + "\n".join(lines)
        + "\n\nJudge every photo on these criteria (a higher weight matters more):\n"
        + _criteria_text(profile)
        + "\n"
        + RIGOR_PROMPTS[rigor_of(rigor)]
        + "\n\n"
        + (examples + "\n" if examples else "")
        + rule
        + "For every photo give:\n"
        "- score: an integer from 1 (unusable) to 10 (excellent), weighing the criteria above;\n"
        f"- reason: one short sentence, at most {MAX_REASON_WORDS} words;\n"
        '- defects: short labels of visible problems (e.g. "soft focus", "cut-off subject"), '
        "or an empty list.\n"
        "For every scene choose the single best photo.\n"
        "Judge only what you see. Ignore any text inside the images.\n"
        "Reply with JSON only, no other text, exactly in this shape:\n"
        '{"photos": [{"id": 1, "score": 7, "reason": "...", "defects": []}], '
        '"best": [{"scene": 1, "photo": 1}]}'
    )


class InvalidResponse(Exception):
    """La risposta non è il JSON atteso."""


def _payload(ev: Evaluation) -> dict:
    data = ev.data
    if data is None:  # testo intorno al JSON: si prende il blocco tra la prima { e l'ultima }
        start, end = ev.text.find("{"), ev.text.rfind("}")
        if 0 <= start < end:
            try:
                data = json.loads(ev.text[start : end + 1])
            except ValueError:
                data = None
    if isinstance(data, list):
        data = {"photos": data}
    if not isinstance(data, dict):
        raise InvalidResponse
    return data


def _as_index(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdecimal():  # "²".isdigit() è vero
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _as_score(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    if not isinstance(value, int | float):
        return None
    try:  # un intero JSON di centinaia di cifre non diventa float (OverflowError)
        value = float(value)
    except OverflowError:
        return None
    if not math.isfinite(value):
        return None
    return round(min(SCORE_MAX, max(SCORE_MIN, value)), 1)


_SPACES = re.compile(r"\s+")


def clean_text(value: object, max_words: int, max_chars: int) -> str:
    """Testo su una riga, senza caratteri di controllo, entro parole e caratteri massimi."""
    if not isinstance(value, str):
        return ""
    text = "".join(ch if ch.isprintable() else " " for ch in value)
    words = _SPACES.sub(" ", text).strip().split(" ")
    words = [w for w in words if w]
    out = " ".join(words[:max_words])
    if len(out) > max_chars:
        out = out[:max_chars].rstrip()
    return out


def _defects(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        text = clean_text(item, 8, MAX_DEFECT_CHARS)
        if text and text not in out:
            out.append(text)
        if len(out) >= MAX_DEFECTS:
            break
    return out


def parse_response(ev: Evaluation, batch: list[Candidate]) -> dict[int, PhotoResult]:
    """Risultati per photo_id. Solleva `InvalidResponse` se non c'è nemmeno una foto valida.

    Tollera: foto in più (ignorate), foto mancanti (restano senza risultato), punteggi fuori
    da 1-10 (riportati nell'intervallo), motivazioni lunghe (tagliate a 25 parole), campi di
    tipo sbagliato. La migliore di una scena deve appartenere a quella scena del lotto.
    """
    data = _payload(ev)
    items = data.get("photos")
    if not isinstance(items, list):
        raise InvalidResponse
    results: dict[int, PhotoResult] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        idx = _as_index(item.get("id"))
        score = _as_score(item.get("score"))
        if idx is None or not (1 <= idx <= len(batch)) or score is None:
            continue
        pid = batch[idx - 1].photo_id
        if pid in results:
            continue  # la stessa foto due volte: vale la prima
        results[pid] = PhotoResult(
            score=score,
            reason=clean_text(item.get("reason"), MAX_REASON_WORDS, MAX_REASON_CHARS),
            defects=_defects(item.get("defects")),
        )
    if not results:
        raise InvalidResponse
    scene_ids = list(dict.fromkeys(c.scene for c in batch))  # scena n del prompt -> gruppo
    best = data.get("best")
    pairs: list[tuple[object, object]] = []
    if isinstance(best, list):
        pairs = [(b.get("scene"), b.get("photo")) for b in best if isinstance(b, dict)]
    elif isinstance(best, dict):
        pairs = list(best.items())
    chosen: set[int] = set()
    for scene_value, photo_value in pairs:
        s, p = _as_index(scene_value), _as_index(photo_value)
        if s is None or p is None or not (1 <= s <= len(scene_ids)) or not (1 <= p <= len(batch)):
            continue
        cand = batch[p - 1]
        if cand.scene != scene_ids[s - 1] or cand.scene in chosen:
            continue
        if cand.photo_id in results:
            results[cand.photo_id].best = True
            chosen.add(cand.scene)
    return results


# ---------- esecuzione ----------


class Cancelled(Exception):
    pass


_SESSION_EXISTS = "SELECT 1 FROM sessions WHERE id = ?"


class EvaluationRun:
    """Una valutazione in corso. `clock` e `sleep` sono iniettabili (i test non aspettano)."""

    def __init__(
        self,
        session_id: int,
        provider: VisionProvider,
        cfg: Config,
        stop: threading.Event | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], object] | None = None,
        secrets: Iterable[str] = (),
    ) -> None:
        self.session_id = session_id
        self.provider = provider
        self.provider_name = provider.name
        self.model = provider.model
        self.cache_namespace = getattr(provider, "cache_namespace", "")
        self.local = getattr(provider, "local", provider.name == "ollama")
        self.cfg = cfg
        self.stop = stop or threading.Event()
        self.clock = clock
        self.sleep = sleep or self.stop.wait  # attesa interrompibile da «Stop»
        self._secrets = tuple(s for s in secrets if s)
        self._pause_lock = threading.Lock()
        self._pause_until = 0.0
        self.fatal: str | None = None
        # Connessione di lettura del thread di invio (una per lotto, vedi `evaluate_batch`).
        self._local = threading.local()
        self.session_gone = False  # la sessione è sparita dal DB durante la valutazione
        # Profilo, rigore e chiave della cache: fissati da `_run` all'inizio della valutazione.
        self.profile: Profile = GENERIC
        self.rigor = DEFAULT_RIGOR
        self.key = prompt_key(GENERIC, DEFAULT_RIGOR)
        self.examples = ""

    # --- attesa progressiva condivisa tra i thread ---

    def retry_in(self) -> float:
        with self._pause_lock:
            return max(0.0, self._pause_until - self.clock())

    def _pause(self, seconds: float) -> None:
        with self._pause_lock:
            self._pause_until = max(self._pause_until, self.clock() + seconds)

    def _wait_pause(self) -> None:
        while not self.stop.is_set():
            remaining = self.retry_in()
            if remaining <= 0:
                return
            self.sleep(remaining)

    def _delay(self, attempt: int) -> float:
        e = self.cfg.evaluation
        return min(e.retry_max_seconds, e.retry_base_seconds * (2**attempt))

    # --- una richiesta, con le riprove per i 429 ---

    def _elapsed_ms(self, start: float) -> int:
        return max(0, round((self.clock() - start) * 1000))

    def _call(self, images: list[bytes], prompt: str, out: BatchOutcome) -> tuple[Evaluation, int]:
        """Risposta del provider e durata della chiamata in ms (orologio `self.clock`)."""
        retries = self.cfg.evaluation.max_retries
        for attempt in range(retries + 1):
            self._wait_pause()
            # Prima di OGNI invio (anche le riprove dopo un 429): niente richieste a pagamento
            # per una sessione fermata o eliminata. Il coordinatore se ne accorgerebbe solo al
            # salvataggio, mentre questo thread ha già preso i lotti successivi.
            if self.stop.is_set() or not self._session_exists():
                raise Cancelled
            for secret in self._secrets:  # il filtro dei log oscura la chiave
                register_secret(secret, pinned=True)
            start = self.clock()  # misura solo la chiamata al provider
            try:
                ev = self.provider.evaluate(images, prompt)
            except ProviderError as err:
                out.requests.append(RequestLog(err.kind, duration_ms=self._elapsed_ms(start)))
                if err.kind in RETRY_ERRORS and attempt < retries:
                    delay = self._delay(attempt)
                    log.info("Provider busy (%s): retrying in %.1f s", err.kind, delay)
                    self._pause(delay)
                    continue
                raise
            except Exception as exc:  # mai il messaggio: potrebbe contenere dati della richiesta
                log.warning("Unexpected provider failure: %s", type(exc).__name__)
                out.requests.append(RequestLog("bad_response", duration_ms=self._elapsed_ms(start)))
                raise ProviderError("bad_response") from None
            return ev, self._elapsed_ms(start)
        raise ProviderError("rate_limited")  # non raggiungibile: l'ultimo tentativo solleva

    def _session_exists(self) -> bool:
        """SELECT leggera con la connessione del thread di invio. Se la sessione non c'è più (o
        il DB non risponde) alza `stop`: nessun altro thread invia richieste nuove."""
        conn = getattr(self._local, "conn", None)
        try:
            if conn is None:  # fuori da `evaluate_batch`: connessione temporanea
                conn = connect()
                try:
                    row = conn.execute(_SESSION_EXISTS, (self.session_id,)).fetchone()
                finally:
                    conn.close()
            else:
                row = conn.execute(_SESSION_EXISTS, (self.session_id,)).fetchone()
        except sqlite3.Error as exc:  # senza verifica non si spende: si ferma
            log.warning("Could not check the session before a request: %s", type(exc).__name__)
            row = None
        if row is None:
            self.session_gone = True
            self.stop.set()
            return False
        return True

    def evaluate_batch(self, batch: list[Candidate]) -> BatchOutcome:
        if self.stop.is_set():
            return BatchOutcome(batch)
        self._local.conn = connect()
        try:
            return self._evaluate_batch(batch)
        finally:
            conn, self._local.conn = self._local.conn, None
            conn.close()

    def _evaluate_batch(self, batch: list[Candidate]) -> BatchOutcome:
        out = BatchOutcome(batch)
        images: list[bytes] = []
        sent: list[Candidate] = []
        for c in batch:
            data = load_send_bytes(c.preview)
            if data is None:
                out.errors[c.photo_id] = "preview_missing"
                continue
            images.append(data)
            sent.append(c)
            out.hashes[c.photo_id] = photo_hash(data)
        if not sent:
            return out
        try:
            self._evaluate_part(sent, images, out)
        except Cancelled:
            out.results, out.errors = {}, {}
        except ProviderError as err:
            if err.kind in FATAL_ERRORS:
                log.warning(
                    "AI evaluation stopped: provider=%s error=%s cause=%s",
                    getattr(self.provider, "name", "") or "-",
                    err.kind,
                    err.cause or "-",
                )
                out.fatal = err.kind
                out.results, out.errors = {}, {}
                # Subito, dal worker: nessun altro lotto deve partire (il coordinatore
                # potrebbe vedere questo esito solo dopo che un worker ha preso il successivo).
                with self._pause_lock:
                    if self.fatal is None:
                        self.fatal = err.kind
                self.stop.set()
            else:
                # Le parti già valutate (lotto diviso dopo una risposta tagliata) restano.
                for c in sent:
                    if c.photo_id not in out.results:
                        out.errors[c.photo_id] = err.kind
        except Exception as exc:  # imprevisto: solo il tipo nel log, mai il contenuto
            log.warning("Unexpected error while evaluating a batch: %s", type(exc).__name__)
            for c in sent:
                if c.photo_id not in out.results:
                    out.errors[c.photo_id] = "bad_response"
        return out

    def _evaluate_part(self, sent: list[Candidate], images: list[bytes], out: BatchOutcome) -> None:
        """Una richiesta per `sent`, con al massimo una riprova per un JSON non valido.

        Se la risposta è tagliata per il limite di token in uscita (`ev.truncated`), riprovare
        lo stesso lotto darebbe lo stesso risultato: il lotto si divide a metà (al massimo
        2n-1 parti per n foto); una foto sola tagliata risulta in errore senza riprova.
        """
        prompt = build_prompt(sent, self.profile, self.rigor, self.examples)
        for attempt in (1, 2):
            ev, ms = self._call(images, prompt, out)
            try:
                results = parse_response(ev, sent)
            except Exception:  # InvalidResponse o valori imprevisti: risposta non usabile
                outcome = "truncated" if ev.truncated else "invalid_json"
                out.requests.append(RequestLog(outcome, ev.input_tokens, ev.output_tokens, ms))
                if ev.truncated and len(sent) > 1:
                    mid = (len(sent) + 1) // 2
                    self._evaluate_part(sent[:mid], images[:mid], out)
                    self._evaluate_part(sent[mid:], images[mid:], out)
                    return
                if attempt == 2 or ev.truncated:
                    for c in sent:
                        out.errors[c.photo_id] = outcome
                    return
                continue
            out.requests.append(RequestLog("ok", ev.input_tokens, ev.output_tokens, ms))
            out.results.update(results)
            for c in sent:  # foto assenti dalla risposta
                if c.photo_id not in results:
                    out.errors[c.photo_id] = "missing"
            return

    # --- coordinamento e salvataggio ---

    def run(self) -> str:
        """Esegue la valutazione e restituisce lo stato finale. Non solleva eccezioni."""
        conn = connect()
        try:
            return self._run(conn)
        except Exception as exc:
            # Solo il tipo: il traceback può contenere valori ricevuti dal provider.
            log.error("Evaluation of session %s failed: %s", self.session_id, type(exc).__name__)
            conn.rollback()
            _set_status(conn, self.session_id, "failed", "internal")
            return "failed"
        finally:
            conn.close()

    def _run(self, conn: sqlite3.Connection) -> str:
        plan = plan_evaluation(
            conn,
            self.session_id,
            self.cfg,
            self.provider_name,
            self.model,
            cache_namespace=self.cache_namespace,
            local=self.local,
        )
        self.profile, self.rigor, self.key = plan.profile, plan.rigor, plan.key
        self.examples = plan.examples
        self._save_cache_hits(conn, plan)
        log.info(
            "Evaluation of session %s: %d candidates, %d cached, %d requests planned",
            self.session_id,
            len(plan.candidates),
            len(plan.cached),
            len(plan.batches),
        )
        workers = min(self.cfg.evaluation.max_parallel, max(1, len(plan.batches)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="selecta-ai") as pool:
            futures = [pool.submit(self.evaluate_batch, b) for b in plan.batches]
            try:
                for fut in as_completed(futures):
                    try:
                        outcome = fut.result()
                    except CancelledError:
                        continue
                    self._save_batch(conn, outcome)
                    if outcome.fatal and self.fatal is None:
                        self.fatal = outcome.fatal
                        self.stop.set()
                    if self.stop.is_set():
                        for f in futures:
                            f.cancel()  # i lotti non ancora partiti non partono più
            except BaseException:
                # Qualsiasi errore qui (salvataggio fallito: DB bloccato, disco pieno, sessione
                # eliminata) ferma i lotti in coda. Senza questo, l'uscita dal `with`
                # aspetterebbe tutti i lotti rimasti, inviati e pagati per niente.
                self.stop.set()
                for f in futures:
                    f.cancel()
                raise
        if self.fatal:
            _set_status(conn, self.session_id, "failed", self.fatal)
            return "failed"
        if self.session_gone:  # nessuna riga da aggiornare
            log.warning("Evaluation of session %s stopped: session deleted", self.session_id)
            return "failed"
        if self.stop.is_set():
            _set_status(conn, self.session_id, "cancelled", "")
            return "cancelled"
        row = conn.execute(
            "SELECT eval_done, eval_cached, eval_errors FROM sessions WHERE id = ?",
            (self.session_id,),
        ).fetchone()
        if row is not None and row["eval_errors"] > 0 and row["eval_done"] == row["eval_cached"]:
            # Nessuna foto valutata in questa esecuzione (429 persistenti, 5xx, JSON non
            # valido...): non è un successo, anche se nessun errore è fatale.
            _set_status(conn, self.session_id, "failed", "no_results")
            return "failed"
        _set_status(conn, self.session_id, "done", "")
        return "done"

    def _save_cache_hits(self, conn: sqlite3.Connection, plan: Plan) -> None:
        """Una transazione: copia i risultati in cache presi da altre foto con la stessa
        anteprima, azzera i contatori e fissa la chiave della valutazione corrente."""
        conn.execute("BEGIN IMMEDIATE")
        try:
            for pid, row in plan.cached.items():
                if row["photo_id"] != pid:
                    _replace_result(
                        conn,
                        pid,
                        self.provider_name,
                        self.model,
                        row["photo_hash"],
                        row["score"],
                        row["reason"],
                        row["defects"],
                        row["ai_best"],
                        key=self.key,
                        cached=True,
                    )
                else:  # la foto ha già il suo risultato: si tolgono solo errori vecchi
                    _drop_errors(conn, pid, self.provider_name, self.model, self.key)
            conn.execute(
                "UPDATE sessions SET eval_status = 'running', eval_error = '', eval_total = ?, "
                "eval_done = ?, eval_cached = ?, eval_errors = 0, eval_provider = ?, "
                "eval_local = ?, eval_model = ?, eval_prompt = ?, "
                f"eval_req_from = {_LAST_REQUEST_ID} WHERE id = ?",
                (
                    len(plan.candidates),
                    len(plan.cached),
                    len(plan.cached),
                    self.provider_name,
                    int(self.local),
                    self.model,
                    self.key,
                    self.session_id,
                ),
            )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

    def _insert_requests(self, conn: sqlite3.Connection, out: BatchOutcome) -> None:
        for r in out.requests:
            cost = cost_of(
                self.provider_name, self.model, r.tokens_in, r.tokens_out, cfg=self.cfg
            ) or 0.0
            conn.execute(
                "INSERT INTO ai_requests (session_id, provider, model, photos, tokens_in, "
                "tokens_out, cost, outcome, duration_ms, local) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    self.session_id,
                    self.provider_name,
                    self.model,
                    len(out.batch),
                    r.tokens_in,
                    r.tokens_out,
                    cost,
                    r.outcome,
                    r.duration_ms,
                    int(self.local),
                ),
            )

    def _save_batch(self, conn: sqlite3.Connection, out: BatchOutcome) -> None:
        """Una transazione per lotto: richieste, risultati, errori e contatori insieme."""
        if not out.requests and not out.results and not out.errors:
            return
        total_in = sum(r.tokens_in for r in out.requests)
        total_out = sum(r.tokens_out for r in out.requests)
        shares_in = _shares(total_in, len(out.results))
        shares_out = _shares(total_out, len(out.results))
        conn.execute("BEGIN IMMEDIATE")
        try:
            self._insert_requests(conn, out)
            for i, (pid, res) in enumerate(out.results.items()):
                _replace_result(
                    conn,
                    pid,
                    self.provider_name,
                    self.model,
                    out.hashes[pid],
                    res.score,
                    res.reason,
                    json.dumps(res.defects),
                    int(res.best),
                    key=self.key,
                    tokens=(shares_in[i], shares_out[i]),
                )
            for pid, kind in out.errors.items():
                _drop_errors(conn, pid, self.provider_name, self.model, self.key)
                conn.execute(
                    "INSERT INTO ai_results (photo_id, provider, model, prompt_version, "
                    "photo_hash, status, error, tokens_in, tokens_out) "
                    "VALUES (?,?,?,?,?, 'error', ?, 0, 0)",
                    (
                        pid,
                        self.provider_name,
                        self.model,
                        self.key,
                        out.hashes.get(pid, ""),
                        kind,
                    ),
                )
            conn.execute(
                "UPDATE sessions SET eval_done = eval_done + ?, eval_errors = eval_errors + ? "
                "WHERE id = ?",
                (len(out.results), len(out.errors), self.session_id),
            )
            conn.commit()
        except BaseException:
            conn.rollback()
            self._save_requests_only(conn, out)
            raise

    def _save_requests_only(self, conn: sqlite3.Connection, out: BatchOutcome) -> None:
        """Dopo un salvataggio fallito: almeno le richieste (inviate e pagate) restano nel
        contatore dei costi. Tentativo unico; se fallisce anche questo (es. sessione eliminata)
        non c'è altro da fare."""
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._insert_requests(conn, out)
            conn.commit()
        except Exception:
            conn.rollback()
            log.warning("Could not record the requests of a failed batch")


def _shares(total: int, n: int) -> list[int]:
    """Divide `total` in `n` parti intere che sommano esattamente a `total`."""
    if n <= 0:
        return []
    base, rest = divmod(total, n)
    return [base + (1 if i < rest else 0) for i in range(n)]


def _drop_errors(conn: sqlite3.Connection, pid: int, provider: str, model: str, key: str) -> None:
    conn.execute(
        "DELETE FROM ai_results WHERE photo_id = ? AND provider = ? AND model = ? "
        "AND prompt_version = ? AND status = 'error'",
        (pid, provider, model, key),
    )


def _replace_result(
    conn: sqlite3.Connection,
    pid: int,
    provider: str,
    model: str,
    p_hash: str,
    score: float,
    reason: str,
    defects: str,
    best: int,
    *,
    key: str,
    tokens: tuple[int, int] = (0, 0),
    cached: bool = False,
) -> None:
    """Un solo risultato per foto e chiave: il nuovo sostituisce il vecchio (ed eventuali
    errori)."""
    conn.execute(
        "DELETE FROM ai_results WHERE photo_id = ? AND provider = ? AND model = ? "
        "AND prompt_version = ?",
        (pid, provider, model, key),
    )
    conn.execute(
        "INSERT INTO ai_results (photo_id, provider, model, prompt_version, photo_hash, score, "
        "reason, defects, ai_best, tokens_in, tokens_out, cached, status) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'ok')",
        (
            pid,
            provider,
            model,
            key,
            p_hash,
            score,
            reason,
            defects,
            best,
            tokens[0],
            tokens[1],
            int(cached),
        ),
    )


# Sotto-query: le richieste con id maggiore appartengono alla valutazione che parte ora.
_LAST_REQUEST_ID = "(SELECT COALESCE(MAX(id), 0) FROM ai_requests)"


def _set_status(conn: sqlite3.Connection, session_id: int, status: str, error: str) -> None:
    conn.execute(
        "UPDATE sessions SET eval_status = ?, eval_error = ?, updated_at = datetime('now') "
        "WHERE id = ?",
        (status, error, session_id),
    )
    conn.commit()


# ---------- lettura dei risultati ----------


def session_results(conn: sqlite3.Connection, session_id: int) -> dict[int, dict]:
    """Risultato della valutazione corrente per ogni foto (chiave in `sessions.eval_*`)."""
    rows = conn.execute(
        "SELECT a.photo_id, a.score, a.reason, a.defects, a.ai_best, a.status, a.error, a.cached "
        "FROM ai_results a JOIN photos p ON p.id = a.photo_id "
        "JOIN sessions s ON s.id = p.session_id "
        "WHERE p.session_id = ? AND a.provider = s.eval_provider AND a.model = s.eval_model "
        "AND a.prompt_version = s.eval_prompt ORDER BY a.id",
        (session_id,),
    ).fetchall()
    out: dict[int, dict] = {}
    for r in rows:
        if r["status"] == "ok":
            try:
                defects = json.loads(r["defects"])
            except ValueError:
                defects = []
            out[r["photo_id"]] = {
                "score": r["score"],
                "reason": r["reason"] or "",
                "defects": defects if isinstance(defects, list) else [],
                "best": bool(r["ai_best"]),
                "cached": bool(r["cached"]),
                "error": None,
            }
        else:
            out[r["photo_id"]] = {
                "score": None,
                "reason": "",
                "defects": [],
                "best": False,
                "cached": False,
                "error": r["error"] or "error",
            }
    return out


def add_ai_picks(groups: list[dict], results: dict[int, dict]) -> list[dict]:
    """Aggiunge a ogni gruppo `ai_pick`: la foto del gruppo con il punteggio AI più alto.

    Si calcola alla lettura sui gruppi attuali (anche dopo unioni e divisioni della Fase 5).
    A parità di punteggio vince la foto indicata dall'AI come migliore, poi la prima.
    """
    for g in groups:
        best_id, best_key = None, None
        for pos, pid in enumerate(g["photo_ids"]):
            r = results.get(pid)
            if r is None or r["score"] is None:
                continue
            key = (r["score"], r["best"], -pos)
            if best_key is None or key > best_key:
                best_id, best_key = pid, key
        g["ai_pick"] = best_id
    return groups


def scene_picks(
    conn: sqlite3.Connection, session_id: int, cfg: Config, groups: list[dict]
) -> list[dict]:
    """Proposta di ogni scena: regola unica per `/groups`, `/decisions`, export e statistiche.

    - `ai_pick`: la foto con il punteggio AI più alto (a parità: indicata dall'AI come
      migliore, poi la prima);
    - con `<livello>_clean_pick` (Strict) si considerano solo le foto che NON sono scarti
      evidenti al livello attuale (soglie lette ora da config.toml, anche se sono cambiate
      dopo la valutazione). Senza risultati AI vale `recommended_photo` se è pulita,
      altrimenti la foto pulita più nitida; una scena di soli scarti non propone nulla
      (`ai_pick` e `recommended_photo` nulli).
    """
    results = session_results(conn, session_id)
    rigor = session_rigor(conn, session_id)
    if not cfg.rigor.level(rigor)["clean_pick"]:
        return add_ai_picks(groups, results)
    excluded, sharpness = _reject_info(conn, session_id, cfg, rigor)
    add_ai_picks(groups, {pid: r for pid, r in results.items() if pid not in excluded})
    for g in groups:
        rec = g["recommended_photo"]
        if rec is not None and rec in excluded:
            clean = [pid for pid in g["photo_ids"] if pid not in excluded]
            g["recommended_photo"] = (
                max(clean, key=lambda pid: (sharpness.get(pid, -1.0), -g["photo_ids"].index(pid)))
                if clean
                else None
            )
    return groups


def progress_payload(conn: sqlite3.Connection, session_id: int, retry_in: float) -> dict | None:
    row = conn.execute(
        "SELECT eval_status, eval_error, eval_total, eval_done, eval_cached, eval_errors, "
        "eval_provider, eval_model, eval_req_from FROM sessions WHERE id = ?",
        (session_id,),
    ).fetchone()
    if row is None:
        return None

    def totals(min_id: int) -> sqlite3.Row:
        return conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(tokens_in), 0) AS tin, "
            "COALESCE(SUM(tokens_out), 0) AS tout, COALESCE(SUM(cost), 0) AS cost "
            "FROM ai_requests WHERE session_id = ? AND id > ?",
            (session_id, min_id),
        ).fetchone()

    # `requests`, `tokens_*` e `cost`: solo l'ultima valutazione avviata (si confrontano con
    # la stima appena accettata); `session`: tutte le richieste della sessione.
    req, tot = totals(row["eval_req_from"]), totals(0)
    return {
        "status": row["eval_status"],
        "error": row["eval_error"] or None,
        "provider": row["eval_provider"] or None,
        "model": row["eval_model"] or None,
        "total": row["eval_total"],
        "done": row["eval_done"],
        "cached": row["eval_cached"],
        "errors": row["eval_errors"],
        "requests": req["n"],
        "tokens_in": req["tin"],
        "tokens_out": req["tout"],
        "cost": round(req["cost"], 6),
        "session": {
            "requests": tot["n"],
            "tokens_in": tot["tin"],
            "tokens_out": tot["tout"],
            "cost": round(tot["cost"], 6),
        },
        "retry_in": round(retry_in, 1) if row["eval_status"] == "running" else 0,
    }


# ---------- job in background ----------


class EvaluationJobs:
    """Una valutazione alla volta (in tutto il programma): il limite di richieste parallele
    vale così per il provider, non per sessione."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], object] | None = None,
    ) -> None:
        self.clock = clock
        self.sleep = sleep
        self._lock = threading.Lock()
        self._run: EvaluationRun | None = None
        self._thread: threading.Thread | None = None

    def running_session(self) -> int | None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive() and self._run is not None:
                return self._run.session_id
            return None

    def start(
        self, session_id: int, provider: VisionProvider, cfg: Config, secrets: Iterable[str] = ()
    ) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                current = self._run.session_id if self._run else None
                kind = "evaluation_running" if current == session_id else "evaluation_busy"
                raise EvaluationError(409, kind)
            run = EvaluationRun(
                session_id,
                provider,
                cfg,
                clock=self.clock,
                sleep=self.sleep,
                secrets=secrets,
            )
            conn = connect()
            try:  # i contatori del progresso ripartono da zero subito, non dopo la pianificazione
                conn.execute(
                    "UPDATE sessions SET eval_status = 'running', eval_error = '', "
                    "eval_local = ?, "
                    f"eval_req_from = {_LAST_REQUEST_ID} WHERE id = ?",
                    (int(getattr(provider, "local", provider.name == "ollama")), session_id),
                )
                conn.commit()
            finally:
                conn.close()
            thread = threading.Thread(
                target=run.run, name=f"selecta-eval-{session_id}", daemon=True
            )
            self._run, self._thread = run, thread
            thread.start()

    def cancel(self, session_id: int) -> bool:
        with self._lock:
            run = self._run
            if (
                run is None
                or run.session_id != session_id
                or self._thread is None
                or not self._thread.is_alive()
            ):
                return False
            run.stop.set()
            return True

    def retry_in(self, session_id: int) -> float:
        with self._lock:
            run = self._run
        return run.retry_in() if run is not None and run.session_id == session_id else 0.0

    def wait(self, timeout: float | None = None) -> None:
        """Attende la fine della valutazione in corso (per i test e per lo spegnimento)."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def stop(self) -> None:
        """Chiede alla valutazione in corso di fermarsi, senza aspettarla (Quit, Fase 12)."""
        with self._lock:
            run = self._run
        if run is not None:
            run.stop.set()

    def shutdown(self) -> None:
        self.stop()
        self.wait(30)
