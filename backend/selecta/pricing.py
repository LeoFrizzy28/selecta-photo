"""Tabella prezzi aggiornabile (Fase 9): `pricing.toml` incluso e sostituzioni dell'utente.

- Il file incluso sta nel pacchetto (`selecta/pricing.toml`), con la data dei prezzi.
- Un file `pricing.toml` nella cartella dati dell'utente (accanto a `config.toml`) sostituisce
  le voci incluse modello per modello (stesso provider e id) e può aggiungerne; le sezioni
  `[calibration.<provider>]` si sostituiscono chiave per chiave; `prices_as_of` vale quello
  dell'utente se c'è.
- Ogni file è validato (campi obbligatori, numeri finiti e non negativi, lunghezze massime).
  Un file dell'utente mancante va bene; uno corrotto o non valido si ignora con un avviso
  e valgono i prezzi inclusi. Nessun errore arriva mai all'utente come 500.
- I file si rileggono quando cambiano (data di modifica e dimensione): aggiornare i prezzi
  non richiede di riavviare.

Solo TOML: nessuna esecuzione di codice. Un modello senza prezzo resta «sconosciuto» (la stima
mostra «Unknown price for this model»).
"""

from __future__ import annotations

import datetime
import logging
import math
import os
import re
import stat
import threading
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .config import CLOUD_PROVIDERS, Config, ConfigError, data_dir, load_config

log = logging.getLogger("selecta.pricing")

PRICING_FILENAME = "pricing.toml"
BUILTIN_PATH = Path(__file__).resolve().parent / PRICING_FILENAME
MAX_FILE_BYTES = 256 * 1024
MAX_MODELS = 200
MAX_ID = 100
MAX_PRICE = 100_000.0  # $ per milione di token: oltre è certamente un errore
MAX_TOKENS = 1_000_000
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}$")

CALIBRATION_KEYS = (
    "tokens_per_photo",
    "request_tokens",
    "output_tokens_per_photo",
    "output_tokens_per_request",
)
# Taratura usata se un provider non ne ha una (valori prudenti, come la Fase 7).
DEFAULT_CALIBRATION = {
    "tokens_per_photo": 1500,
    "request_tokens": 50,
    "output_tokens_per_photo": 110,
    "output_tokens_per_request": 120,
}


class PricingError(ValueError):
    """File dei prezzi non valido (il messaggio è generico)."""


@dataclass(frozen=True)
class ModelPrice:
    input: float  # $ per milione di token in input
    output: float  # $ per milione di token in output
    calibration: dict = field(default_factory=dict)  # sostituzioni per questo modello


@dataclass
class Pricing:
    prices_as_of: str = ""
    models: dict[tuple[str, str], ModelPrice] = field(default_factory=dict)
    calibration: dict[str, dict] = field(default_factory=dict)  # provider -> taratura
    warnings: list[str] = field(default_factory=list)  # tipi fissi, mai contenuti dei file

    def price(self, provider: str, model: str) -> ModelPrice | None:
        return self.models.get((provider, model))

    def calibration_for(self, provider: str, model: str) -> dict:
        out = dict(DEFAULT_CALIBRATION)
        out.update(self.calibration.get(provider, {}))
        p = self.price(provider, model)
        if p is not None:
            out.update(p.calibration)
        return out


def _valid_date(text: str) -> bool:
    """Data vera nel formato AAAA-MM-GG (2027-13-45 no)."""
    if not _DATE.match(text):
        return False
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _number(value: object, *, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise PricingError("not a number")
    v = float(value)
    if not (math.isfinite(v) and low <= v <= high):
        raise PricingError("out of range")
    return v


def _tokens(value: object, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PricingError("not an integer")
    if not (minimum <= value <= MAX_TOKENS):
        raise PricingError("out of range")
    return value


def _calibration(raw: object) -> dict:
    if not isinstance(raw, dict):
        raise PricingError("calibration")
    out = {}
    for key, value in raw.items():
        if key not in CALIBRATION_KEYS:
            raise PricingError("unknown key")
        out[key] = _tokens(value, minimum=1 if key == "tokens_per_photo" else 0)
    return out


def parse_pricing(raw: dict) -> Pricing:
    """Valida un `pricing.toml` già letto. Solleva `PricingError` se qualcosa non va."""
    allowed = {"prices_as_of", "calibration", "models"}
    if not isinstance(raw, dict) or set(raw) - allowed:
        raise PricingError("unknown key")
    out = Pricing()
    as_of = raw.get("prices_as_of", "")
    if not isinstance(as_of, str) or (as_of and not _valid_date(as_of)):
        raise PricingError("prices_as_of")
    out.prices_as_of = as_of
    cal = raw.get("calibration", {})
    if not isinstance(cal, dict):
        raise PricingError("calibration")
    for provider, values in cal.items():
        if provider not in CLOUD_PROVIDERS:
            raise PricingError("provider")
        out.calibration[provider] = _calibration(values)
    models = raw.get("models", [])
    if not isinstance(models, list) or len(models) > MAX_MODELS:
        raise PricingError("models")
    for m in models:
        if not isinstance(m, dict):
            raise PricingError("model")
        extra = set(m) - {"provider", "id", "input", "output", *CALIBRATION_KEYS}
        if extra:
            raise PricingError("unknown key")
        provider, mid = m.get("provider"), m.get("id")
        if provider not in CLOUD_PROVIDERS:
            raise PricingError("provider")
        if not isinstance(mid, str) or not _ID.match(mid):
            raise PricingError("id")
        if "input" not in m or "output" not in m:
            raise PricingError("missing price")
        price = ModelPrice(
            _number(m["input"], low=0.0, high=MAX_PRICE),
            _number(m["output"], low=0.0, high=MAX_PRICE),
            _calibration({k: m[k] for k in CALIBRATION_KEYS if k in m}),
        )
        out.models[(provider, mid)] = price
    return out


def _read(path: Path) -> dict:
    """Legge un TOML piccolo, senza seguire collegamenti simbolici (come `profiles.py`).

    Si apre con `O_NOFOLLOW` dove esiste e si controlla il file già aperto (`fstat`): nessun
    controllo separato dalla lettura. Con `O_NONBLOCK` una FIFO al posto del file non blocca
    l'apertura in attesa di chi scrive: si apre subito e il controllo la rifiuta.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        raise PricingError("unreadable") from None
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            raise PricingError("not a regular file")
        data = fh.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise PricingError("too large")
    try:
        return tomllib.loads(data.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        raise PricingError("not valid TOML") from None


def user_pricing_path() -> Path:
    return data_dir() / PRICING_FILENAME


def _merge(base: Pricing, user: Pricing) -> Pricing:
    out = Pricing(
        prices_as_of=user.prices_as_of or base.prices_as_of,
        models=dict(base.models),
        calibration={k: dict(v) for k, v in base.calibration.items()},
        warnings=list(base.warnings),
    )
    out.models.update(user.models)
    for provider, values in user.calibration.items():
        out.calibration.setdefault(provider, {}).update(values)
    return out


def _stamp(path: Path) -> tuple | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


_cache: dict[tuple, Pricing] = {}
_lock = threading.Lock()


def load_pricing(builtin: Path | None = None, user: Path | None = None) -> Pricing:
    """Prezzi in vigore: inclusi + sostituzioni dell'utente. Mai un'eccezione."""
    builtin = builtin or BUILTIN_PATH
    try:
        user = user or user_pricing_path()
    except OSError:
        user = None
    key = (str(builtin), _stamp(builtin), str(user), _stamp(user) if user else None)
    with _lock:
        hit = _cache.get(key)
    if hit is not None:
        return hit
    warnings: list[str] = []
    try:
        base = parse_pricing(_read(builtin))
    except (PricingError, OSError):
        log.warning("The included pricing.toml is not valid: prices unknown")
        base = Pricing()
        warnings.append("builtin_invalid")
    result = base
    if user is not None and (user.exists() or user.is_symlink()):
        try:
            result = _merge(base, parse_pricing(_read(user)))
        except (PricingError, OSError):
            log.warning("The user pricing.toml is not valid: using the included prices")
            warnings.append("user_invalid")
    result.warnings = warnings
    with _lock:
        _cache.clear()  # un solo stato alla volta: i file cambiano raramente
        _cache[key] = result
    return result


def model_prices(
    provider: str, model: str, cfg: Config | None = None
) -> tuple[float, float] | None:
    """Prezzi in $ per milione di token (input, output), oppure `None` se ignoti.

    Per `custom` e per Ollama i valori vengono dalle impostazioni provider-level: assenza o zero
    valgono `(0, 0)`, quindi non ereditano mai i prezzi dei provider cloud. Per gli altri provider
    si legge `pricing.toml`. `cfg` evita una rilettura del file durante una valutazione in corso;
    senza `cfg` la funzione conserva un'API autonoma anche per i test e gli strumenti esterni.
    """
    if provider in ("custom", "ollama"):
        if cfg is None:
            try:
                cfg = load_config()
            except (ConfigError, OSError):
                cfg = None
        # Ollama legacy senza una sezione custom non ha prezzi inseriti: vale zero. Dopo la
        # migrazione custom usa gli stessi valori provider-level, senza un caso speciale
        # nel calcolo.
        section = (
            cfg.custom
            if cfg is not None and (provider == "custom" or cfg.custom_section_present)
            else None
        )
        if section is not None:
            return section.input_price, section.output_price
        return 0.0, 0.0
    p = load_pricing().price(provider, model)
    return None if p is None else (p.input, p.output)
