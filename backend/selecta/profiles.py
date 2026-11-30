"""Profili per genere (Fase 9): file dichiarativi TOML, senza codice.

Dove stanno:
- profili inclusi: `selecta/profiles/*.toml` nel pacchetto;
- profili dell'utente (facoltativi): `<cartella dati>/profiles/*.toml`. Un profilo dell'utente
  con lo stesso id sostituisce quello incluso.

L'id di un profilo è il nome del file senza `.toml` (solo minuscole, cifre, `-` e `_`, al
massimo 40 caratteri). Aggiungere un profilo = aggiungere un file: il codice non cambia.

Schema di un file (tutti i campi sono obbligatori tranne `description` dei criteri):

    name = "Aviation / Spotting"            # nome mostrato, max 60 caratteri
    description = "..."                     # una riga, max 200 caratteri
    prompt = "..."                          # indicazioni per l'AI, max 2000 caratteri
    [[criteria]]                            # da 1 a 12 criteri
    name = "Subject sharpness"              # max 60 caratteri
    weight = 3                              # numero da 0 a 10
    description = "..."                     # facoltativo, max 200 caratteri

Campo facoltativo: `order` (intero da 0 a 1000, predefinito 100) per l'ordine nell'elenco.

Sicurezza:
- si legge solo TOML (`tomllib`): nessuna esecuzione di codice;
- schema validato (campi, tipi, lunghezze, numero di criteri, pesi); chiavi sconosciute
  rifiutate; niente caratteri di controllo (tranne a capo e tabulazione nel prompt);
- i marcatori `<<<` e `>>>`, che nel prompt dell'AI delimitano il testo del profilo, sono
  rifiutati in `prompt`, in `name` e in nome e descrizione dei criteri;
- l'id viene solo dall'elenco dei file trovati: una richiesta sceglie un profilo per id tra
  quelli caricati, mai costruendo un percorso dal testo ricevuto;
- collegamenti simbolici e file non regolari si ignorano (anche la cartella `profiles` stessa,
  se è un collegamento); file oltre `MAX_FILE_BYTES` si ignorano;
- un profilo non valido si ignora con un avviso nel log: gli altri profili e l'app funzionano.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, Depends

from .config import data_dir
from .security import require_same_origin

log = logging.getLogger("selecta.profiles")

BUILTIN_DIR = Path(__file__).resolve().parent / "profiles"
USER_DIRNAME = "profiles"
GENERIC_ID = "generic"  # sessioni senza profilo (create prima della Fase 9)
DEFAULT_ID = "aviation"  # primo profilo proposto in New Session

PROFILE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
MAX_FILE_BYTES = 32 * 1024
MAX_FILES = 200
MAX_NAME = 60
MAX_DESCRIPTION = 200
MAX_PROMPT = 2000
MAX_CRITERIA = 12
MAX_CRITERION_NAME = 60
MAX_CRITERION_DESCRIPTION = 200
MIN_WEIGHT, MAX_WEIGHT = 0.0, 10.0
# Delimitatori del testo del profilo nel prompt (`evaluation.build_prompt`).
OPEN_MARK, CLOSE_MARK = "<<<", ">>>"


class ProfileError(ValueError):
    """Profilo non valido (messaggio generico, mai il contenuto del file)."""


@dataclass(frozen=True)
class Criterion:
    name: str
    weight: float
    description: str = ""


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    description: str
    prompt: str
    criteria: tuple[Criterion, ...]
    source: str = "builtin"  # builtin | user | code
    order: int = 100

    @property
    def digest(self) -> str:
        """Impronta del contenuto: entra nella chiave della cache della valutazione AI."""
        body = json.dumps(
            {
                "id": self.id,
                "name": self.name,
                "description": self.description,
                "prompt": self.prompt,
                "criteria": [[c.name, c.weight, c.description] for c in self.criteria],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(body.encode("utf-8")).hexdigest()


# Profilo generico: il prompt della Fase 7, per le sessioni senza profilo. Sta nel codice
# (non in un file) così esiste sempre; l'id è riservato e un file `generic.toml` si ignora.
GENERIC = Profile(
    id=GENERIC_ID,
    name="Generic",
    description="General photo culling, no genre-specific criteria.",
    prompt="",
    criteria=(
        Criterion("Sharpness on the subject", 1.0),
        Criterion("Exposure", 1.0),
        Criterion("Composition", 1.0),
        Criterion("Timing", 1.0),
        Criterion("Expression", 1.0),
    ),
    source="code",
)


def _text(value: object, limit: int, *, multiline: bool = False, required: bool = True) -> str:
    if not isinstance(value, str):
        raise ProfileError("not a string")
    text = value.strip()
    if required and not text:
        raise ProfileError("empty")
    if len(text) > limit:
        raise ProfileError("too long")
    allowed = "\n\t" if multiline else ""
    if any((ord(ch) < 32 and ch not in allowed) or ord(ch) == 127 for ch in text):
        raise ProfileError("control characters")
    return text


def _prompt_text(
    value: object, limit: int, *, multiline: bool = False, required: bool = True
) -> str:
    """Testo che finisce nel prompt dell'AI: non può contenere i delimitatori del profilo."""
    text = _text(value, limit, multiline=multiline, required=required)
    if OPEN_MARK in text or CLOSE_MARK in text:
        raise ProfileError("reserved markers")
    return text


def _weight(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ProfileError("weight")
    w = float(value)
    if not (math.isfinite(w) and MIN_WEIGHT <= w <= MAX_WEIGHT):
        raise ProfileError("weight")
    return w


def parse_profile(profile_id: str, raw: object, source: str = "builtin") -> Profile:
    """Valida un profilo già letto dal TOML. Solleva `ProfileError` se non è valido."""
    if not PROFILE_ID.match(profile_id) or profile_id == GENERIC_ID:
        raise ProfileError("id")
    required = {"name", "description", "prompt", "criteria"}
    if not isinstance(raw, dict) or not required <= set(raw) or set(raw) - required - {"order"}:
        raise ProfileError("fields")
    order = raw.get("order", 100)
    if isinstance(order, bool) or not isinstance(order, int) or not (0 <= order <= 1000):
        raise ProfileError("order")
    criteria_raw = raw["criteria"]
    if not isinstance(criteria_raw, list) or not (1 <= len(criteria_raw) <= MAX_CRITERIA):
        raise ProfileError("criteria")
    criteria = []
    for c in criteria_raw:
        if not isinstance(c, dict) or not ({"name", "weight"} <= set(c)):
            raise ProfileError("criterion")
        if set(c) - {"name", "weight", "description"}:
            raise ProfileError("criterion")
        criteria.append(
            Criterion(
                _prompt_text(c["name"], MAX_CRITERION_NAME),
                _weight(c["weight"]),
                _prompt_text(c.get("description", ""), MAX_CRITERION_DESCRIPTION, required=False),
            )
        )
    if not any(c.weight > 0 for c in criteria):
        raise ProfileError("weights")
    return Profile(
        id=profile_id,
        name=_prompt_text(raw["name"], MAX_NAME),
        description=_text(raw["description"], MAX_DESCRIPTION),
        prompt=_prompt_text(raw["prompt"], MAX_PROMPT, multiline=True),
        criteria=tuple(criteria),
        source=source,
        order=order,
    )


def _files(folder: Path) -> list[tuple[str, Path]]:
    """(id, percorso) dei file `*.toml` regolari della cartella, senza collegamenti simbolici."""
    try:
        if folder.is_symlink() or not folder.is_dir():
            return []
        entries = sorted(os.scandir(folder), key=lambda e: e.name)
    except OSError:
        return []
    out = []
    for entry in entries[: MAX_FILES * 4]:
        name = entry.name
        if not name.endswith(".toml"):
            continue
        stem = name[: -len(".toml")]
        try:
            regular = entry.is_file(follow_symlinks=False) and not entry.is_symlink()
        except OSError:
            regular = False
        if not regular or not PROFILE_ID.match(stem) or stem == GENERIC_ID:
            log.warning("Profile file ignored (name or type not allowed)")
            continue
        out.append((stem, Path(entry.path)))
        if len(out) >= MAX_FILES:
            break
    return out


def _load_file(profile_id: str, path: Path, source: str) -> Profile:
    try:
        # O_NOFOLLOW dove esiste: un collegamento creato dopo il controllo non si segue.
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
    except OSError:
        raise ProfileError("unreadable") from None
    with os.fdopen(fd, "rb") as fh:
        data = fh.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ProfileError("too large")
    try:
        raw = tomllib.loads(data.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        raise ProfileError("not valid TOML") from None
    return parse_profile(profile_id, raw, source)


def user_profiles_dir() -> Path:
    return data_dir() / USER_DIRNAME


def load_profiles(
    builtin_dir: Path | None = None, user_dir: Path | None = None
) -> dict[str, Profile]:
    """Profili validi per id, in ordine di `order` e poi di id.

    Mai un'eccezione: un file non valido si salta con un avviso (solo il nome del file).
    """
    folders = [(builtin_dir or BUILTIN_DIR, "builtin")]
    try:
        folders.append((user_dir or user_profiles_dir(), "user"))
    except OSError:
        pass
    out: dict[str, Profile] = {}
    for folder, source in folders:
        for pid, path in _files(folder):
            try:
                out[pid] = _load_file(pid, path, source)
            except ProfileError as err:
                log.warning("Profile %s.toml ignored: %s", pid, err)
            except OSError:
                log.warning("Profile %s.toml ignored: unreadable", pid)
    return dict(sorted(out.items(), key=lambda kv: (kv[1].order, kv[0])))


def resolve_profile(genre: str | None, profiles: dict[str, Profile] | None = None) -> Profile:
    """Profilo di una sessione: quello con l'id salvato, altrimenti il generico.

    Sessioni vecchie (genere vuoto) o con un profilo il cui file non c'è più (o non è più
    valido) usano il profilo generico.
    """
    if not genre or genre == GENERIC_ID:
        return GENERIC
    found = (profiles if profiles is not None else load_profiles()).get(genre)
    return found if found is not None else GENERIC


def profile_summary(p: Profile) -> dict:
    return {"id": p.id, "name": p.name, "description": p.description}


router = APIRouter(dependencies=[Depends(require_same_origin)])


@router.get("/api/profiles")
def list_profiles() -> list[dict]:
    """Profili disponibili (id, nome, descrizione). Mai il testo del prompt né i percorsi."""
    return [profile_summary(p) for p in load_profiles().values()]
