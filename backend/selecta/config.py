"""Configurazione locale: legge e scrive `config.toml` nella cartella dati dell'utente.

Regole di sicurezza:
- il file sta fuori dal repository (cartella dati di `platformdirs`);
- permessi ristretti (0600 sul file, 0700 sulla cartella) dove il sistema li supporta;
- la chiave API non compare mai in `repr`, log o risposte API (solo `key_saved`);
- nessuna lettura o scrittura fuori dalla cartella dati.
"""

from __future__ import annotations

import math
import os
import re
import tempfile
import threading
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from platformdirs import user_data_dir

from .urls import is_valid_custom_origin, is_valid_service_url, validate_custom_origin

APP_NAME = "Selecta"
CONFIG_FILENAME = "config.toml"
DB_FILENAME = "selecta.db"
DATA_DIR_ENV = "SELECTA_DATA_DIR"  # usata dai test e da chi vuole una cartella diversa

DEFAULT_PORT = 8000
MIN_PORT = 1024
MAX_PORT = 65535
PROVIDERS = ("gemini", "openai", "anthropic", "ollama", "custom")
CLOUD_PROVIDERS = ("gemini", "openai", "anthropic")
CUSTOM_TYPES = ("openai", "anthropic", "ollama")
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
MAX_KEY_LENGTH = 512  # le chiavi vere sono molto più corte: oltre è certamente un errore
MAX_CUSTOM_MODEL_ID = 256
# ID del workspace Anthropic: va in un'intestazione HTTP, quindi solo caratteri sicuri (negli
# esempi ufficiali ha la forma `wrkspc_...`; il prefisso non è dichiarato obbligatorio).
WORKSPACE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
MAX_BATCH_SIZE = 50  # limite del campo nelle Impostazioni (i file esistenti non si toccano)
MAX_MOTION_TILES = 16  # zone della griglia del mosso (metrics.MOTION_GRID al quadrato)
# Voce nel menu delle applicazioni su Linux (launcher.py): domanda non ancora fatta, accettata o
# rifiutata. Un valore diverso scritto a mano vale «unasked».
LAUNCHER_STATES = ("unasked", "accepted", "declined")


# Un solo blocco per ogni lettura-modifica-scrittura di config.toml (e per l'aggiornamento di
# `app.state.config` che la segue), in tutti i moduli che lo scrivono (`settings_api`,
# `learning`). Dentro il blocco si rilegge sempre il file: due modifiche in parallelo (per
# esempio la chiave e l'interruttore dell'apprendimento) non si sovrascrivono.
CONFIG_LOCK = threading.Lock()


class ConfigError(ValueError):
    """Valore di configurazione non valido (il messaggio non contiene mai la chiave)."""


def data_dir() -> Path:
    """Cartella dati dell'utente (creata se manca, con permessi ristretti)."""
    override = os.environ.get(DATA_DIR_ENV)
    path = Path(override) if override else Path(user_data_dir(APP_NAME, appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    _restrict(path, 0o700)
    return path


def config_path() -> Path:
    return data_dir() / CONFIG_FILENAME


def db_path() -> Path:
    return data_dir() / DB_FILENAME


def _restrict(path: Path, mode: int) -> None:
    """Restringe i permessi dove il sistema li supporta (su Windows è un no-op innocuo)."""
    try:
        os.chmod(path, mode)
    except OSError:
        pass


@dataclass
class AppConfig:
    port: int = DEFAULT_PORT
    language: str = "en"  # interfaccia solo in inglese
    # Fase 12: il comando `selecta` si chiude da solo quando l'ultima pagina si scollega
    # (lifecycle.py). Non vale per Docker, che la attiva solo con SELECTA_AUTO_QUIT=1.
    auto_quit: bool = True
    # Voce nel menu delle applicazioni (solo Linux, launcher.py): uno di LAUNCHER_STATES.
    launcher: str = "unasked"


@dataclass
class ProviderConfig:
    """Provider attivo e chiave del provider cloud (Fase 6).

    `name` è il provider attivo (anche `ollama`); `key_provider` dice a quale provider cloud
    appartiene `api_key`, così la chiave resta valida anche quando si passa a Ollama.
    `model` è il modello cloud (vuoto = predefinito del catalogo).
    """

    name: str = "gemini"
    api_key: str = field(default="", repr=False)  # mai in repr
    model: str = ""
    key_provider: str = ""
    # Fase 12: ID del workspace Anthropic (intestazione `anthropic-workspace-id`), facoltativo.
    # Serve solo alle chiavi non legate a un workspace. Mai nei log (filtro dei segreti).
    anthropic_workspace_id: str = field(default="", repr=False)


@dataclass
class OllamaConfig:
    """Modello locale (Fase 6). Sezione `[ollama]`: indirizzo e nome del modello con visione.

    `model` vuoto = Ollama non ancora configurato (si salva solo dopo un «Ping» riuscito).
    """

    url: str = DEFAULT_OLLAMA_URL
    model: str = ""


@dataclass
class CustomAPIConfig:
    """Provider custom (`[custom]`): base URL, formato API, modello e prezzi.

    La chiave è facoltativa e non compare in `repr`. I prezzi sono in USD per milione di token
    e valgono per tutto il provider, non per il singolo modello.
    """

    endpoint: str = ""
    type: str = "ollama"
    api_key: str = field(default="", repr=False)
    model: str = ""
    input_price: float = 0.0
    output_price: float = 0.0

    def validate(self) -> None:
        if self.type not in CUSTOM_TYPES:
            raise ConfigError("unknown custom provider type")
        if (
            _has_control_chars(self.endpoint)
            or _has_control_chars(self.model)
            or _has_control_chars(self.api_key)
        ):
            raise ConfigError("invalid custom settings")
        if len(self.endpoint) > 2048 or len(self.model) > MAX_CUSTOM_MODEL_ID:
            raise ConfigError("invalid custom settings")
        if self.model != self.model.strip():
            raise ConfigError("invalid custom model")
        if len(self.api_key) > MAX_KEY_LENGTH:
            raise ConfigError("custom API key is too long")
        if self.api_key and any(not (0x21 <= ord(ch) <= 0x7E) for ch in self.api_key):
            raise ConfigError("custom API key contains invalid characters")
        if any(not (math.isfinite(v) and v >= 0) for v in (self.input_price, self.output_price)):
            raise ConfigError("invalid custom prices")


# Alias breve per i chiamanti che non devono conoscere il nome storico dell'API.
CustomConfig = CustomAPIConfig
CustomProviderConfig = CustomAPIConfig


@dataclass
class AnalysisConfig:
    thumb_size: int = 1024
    batch_size: int = 10


@dataclass
class MetricsConfig:
    """Soglie dell'analisi locale (Fase 4). Modificabili in `config.toml`, sezione `[metrics]`.

    Significato di ogni chiave e valori consigliati: `docs/local-analysis-thresholds.md`.

    Le metriche sono calcolate su un'immagine ridotta a `analysis_size` px (lato lungo), quindi
    non dipendono dalla dimensione dell'anteprima. Le soglie di classificazione si applicano al
    momento della lettura: cambiarle (e riavviare) riclassifica le foto senza rifare l'analisi.
    Valgono invece all'analisi (servono nuove misure) `analysis_size`, `sharpness_center_*`,
    `sharpness_top_fraction`, `motion_min_detail`, `motion_min_tiles` e `contrast_max_gain`.
    """

    analysis_size: int = 512  # lato lungo su cui si calcolano le metriche
    # Nitidezza: varianza del Laplaciano; sotto `blur_threshold` la foto è «sfocata».
    blur_threshold: float = 50.0
    sharpness_center_only: bool = False  # misura solo la zona centrale
    sharpness_center_fraction: float = 0.5  # quota del lato usata se sopra è true
    sharpness_top_fraction: float = 0.15  # quota delle zone più nitide su cui si fa la media
    # Mosso: rapporto tra l'energia dei bordi nella direzione più debole e in quella più forte.
    motion_ratio_threshold: float = 0.25  # rapporto min/max mediano sotto cui la foto è «mossa»
    motion_direction_agreement: float = 0.8  # accordo minimo sulla direzione (media circolare)
    motion_min_detail: float = 4.0  # energia minima dei bordi perché una zona conti (all'analisi)
    motion_min_tiles: int = 4  # zone valide minime (su 16) per giudicare il mosso (all'analisi)
    contrast_max_gain: float = 10.0  # guadagno massimo della normalizzazione del contrasto
    # Esposizione: quote di pixel nei livelli estremi dell'istogramma.
    highlight_level: int = 250  # luminosità (0-255) da cui un pixel è «bruciato»
    shadow_level: int = 25  # luminosità (0-255) fino a cui un'ombra è «chiusa» (vedi docs)
    clipped_fraction: float = 0.08  # oltre questa quota di pixel bruciati: «clipped»
    crushed_fraction: float = 0.35  # oltre questa quota di ombre chiuse: «crushed»
    # Duplicati: distanza di Hamming tra hash percettivi (su 64 bit) + verifica sui pixel.
    duplicate_max_distance: int = 4
    duplicate_max_pixel_diff: int = 12  # differenza massima (0-255) sulla miniatura 64x64

    def validate(self) -> None:
        if self.analysis_size < 64 or self.analysis_size > 4096:
            raise ConfigError("invalid metrics settings")
        if not (math.isfinite(self.blur_threshold) and self.blur_threshold >= 0):
            raise ConfigError("invalid metrics settings")
        unit = (
            self.sharpness_center_fraction,
            self.sharpness_top_fraction,
            self.motion_ratio_threshold,
            self.motion_direction_agreement,
            self.clipped_fraction,
            self.crushed_fraction,
        )
        if any(not (0 < v <= 1) for v in unit):
            raise ConfigError("invalid metrics settings")
        if not (math.isfinite(self.motion_min_detail) and self.motion_min_detail >= 0):
            raise ConfigError("invalid metrics settings")
        if not (1 <= self.motion_min_tiles <= MAX_MOTION_TILES):
            raise ConfigError("invalid metrics settings")
        if not (math.isfinite(self.contrast_max_gain) and 1 <= self.contrast_max_gain <= 100):
            raise ConfigError("invalid metrics settings")
        if not (0 <= self.shadow_level < self.highlight_level <= 255):
            raise ConfigError("invalid metrics settings")
        if not (0 <= self.duplicate_max_distance <= 64):
            raise ConfigError("invalid metrics settings")
        if not (0 <= self.duplicate_max_pixel_diff <= 255):
            raise ConfigError("invalid metrics settings")


@dataclass
class GroupingConfig:
    """Soglie del raggruppamento per scene (Fase 5). Sezione `[grouping]` di `config.toml`.

    Due scatti consecutivi (in ordine di orario) stanno nella stessa scena se sono vicini nel
    tempo **e** simili all'aspetto: l'hash percettivo dista poco **oppure** gli istogrammi di
    luminosità si somigliano. Foto senza orario EXIF: conta solo l'aspetto. Foto senza
    metriche (analisi non ancora fatta): conta solo l'orario. Il raggruppamento usa solo i
    dati già calcolati: non rilegge mai gli originali.
    """

    time_gap_seconds: float = 10.0  # distanza massima nel tempo tra due scatti consecutivi
    phash_max_distance: int = 20  # distanza di Hamming massima tra hash percettivi (su 64 bit)
    histogram_min_similarity: float = 0.85  # intersezione minima tra istogrammi (0-1)

    def validate(self) -> None:
        # Minimo 1 s: l'orario EXIF si legge al secondo (SubSecTimeOriginal non si usa), quindi
        # sotto 1 s una raffica si spezzerebbe secondo per secondo (decisione della Fase 9).
        if not (math.isfinite(self.time_gap_seconds) and 1 <= self.time_gap_seconds <= 86400):
            raise ConfigError("invalid grouping settings")
        if not (0 <= self.phash_max_distance <= 64):
            raise ConfigError("invalid grouping settings")
        if not (
            math.isfinite(self.histogram_min_similarity) and 0 < self.histogram_min_similarity <= 1
        ):
            raise ConfigError("invalid grouping settings")


@dataclass
class EvaluationConfig:
    """Parametri della valutazione AI a lotti (Fase 7). Sezione `[evaluation]` di `config.toml`.

    La dimensione dei lotti resta `[analysis] batch_size` (consigliata 8-15, modificabile anche
    nelle Impostazioni). Qui: soglia di token per lotto, parallelismo, riprove per i 429 e
    stime usate prima di partire. Significato di ogni chiave: `docs/ai-evaluation.md`.
    """

    # Soglia di token stimati in input per lotto: sopra, il lotto si spezza. Sotto i 100.000
    # token di prompt oltre i quali Haiku 5.5 moltiplica il prezzo per cinque.
    max_batch_tokens: int = 80_000
    max_parallel: int = 2  # richieste contemporanee al provider
    max_retries: int = 4  # nuovi tentativi dopo un 429 (o servizio sovraccarico)
    retry_base_seconds: float = 2.0  # attesa del primo tentativo; poi raddoppia
    retry_max_seconds: float = 60.0  # attesa massima tra due tentativi
    # Stime (solo per spezzare i lotti e per la stima dei costi; il conteggio reale è quello
    # dichiarato dal provider).
    tokens_per_photo: int = 1_500  # token in input per un'anteprima da 1024 px
    prompt_tokens: int = 600  # token del testo del prompt
    output_tokens_per_photo: int = 100  # token di risposta per foto

    def validate(self) -> None:
        if not (1_000 <= self.max_batch_tokens <= 2_000_000):
            raise ConfigError("invalid evaluation settings")
        if not (1 <= self.max_parallel <= 16):
            raise ConfigError("invalid evaluation settings")
        if not (0 <= self.max_retries <= 10):
            raise ConfigError("invalid evaluation settings")
        for v in (self.retry_base_seconds, self.retry_max_seconds):
            if not (math.isfinite(v) and 0 <= v <= 3600):
                raise ConfigError("invalid evaluation settings")
        if self.retry_base_seconds > self.retry_max_seconds:
            raise ConfigError("invalid evaluation settings")
        if not (1 <= self.tokens_per_photo <= 100_000):
            raise ConfigError("invalid evaluation settings")
        if not (0 <= self.prompt_tokens <= 100_000):
            raise ConfigError("invalid evaluation settings")
        if not (1 <= self.output_tokens_per_photo <= 10_000):
            raise ConfigError("invalid evaluation settings")


@dataclass
class ExportConfig:
    """Esportazione dei preferiti (Fase 8). Sezione `[export]` di `config.toml`.

    `mode` e `structure` sono i valori predefiniti proposti dalla schermata Export (la
    richiesta può scegliere altro). I nomi delle sottocartelle per scena li genera l'app:
    `scene_folder_prefix` + numero a tre cifre (es. «scene-003»), mai testo dell'utente o dell'AI.
    """

    mode: str = "copy"  # copy | hardlink
    structure: str = "single"  # single | scenes
    scene_folder_prefix: str = "scene"  # solo lettere, cifre, «-» e «_»
    max_name_suffix: int = 1000  # tentativi di suffisso (nome_1.jpg, nome_2.jpg, ...)
    hash_chunk_kb: int = 1024  # blocchi di lettura per il confronto dei file (SHA-256)
    max_decisions_per_request: int = 5000

    def validate(self) -> None:
        if self.mode not in ("copy", "hardlink") or self.structure not in ("single", "scenes"):
            raise ConfigError("invalid export settings")
        prefix = self.scene_folder_prefix
        if not (1 <= len(prefix) <= 32) or not all(
            ch.isascii() and (ch.isalnum() or ch in "-_") for ch in prefix
        ):
            raise ConfigError("invalid export settings")
        if not (1 <= self.max_name_suffix <= 100_000):
            raise ConfigError("invalid export settings")
        if not (4 <= self.hash_chunk_kb <= 65_536):
            raise ConfigError("invalid export settings")
        if not (1 <= self.max_decisions_per_request <= 100_000):
            raise ConfigError("invalid export settings")


XMP_NAMINGS = ("adobe", "full")


@dataclass
class XmpConfig:
    """File XMP accanto alle foto (Fase 10). Sezione `[xmp]` di `config.toml`.

    `naming`: «full» (predefinito) = `foto.jpg.xmp`, il nome che darktable usa e legge (provato
    con darktable 5.6.1); «adobe» = `foto.xmp` (alternativa, come Adobe: darktable lo legge
    male, vedi la documentazione). `max_existing_kb`: un XMP già
    presente più grande di così non si legge (e quindi non si sovrascrive mai).
    Vedi `docs/xmp-and-learning.md`.
    """

    naming: str = "full"
    max_existing_kb: int = 64

    def validate(self) -> None:
        if self.naming not in XMP_NAMINGS or not (1 <= self.max_existing_kb <= 10_240):
            raise ConfigError("invalid xmp settings")


@dataclass
class RawConfig:
    """File RAW (Fase 11). Sezione `[raw]` di `config.toml`. Vedi `docs/raw.md`.

    - `max_file_mb`: un RAW più grande non si apre (segnalato come non leggibile);
    - `max_preview_mb`: limite dell'anteprima incorporata estratta e dell'immagine sviluppata
      a metà risoluzione (ripiego), in MB;
    - `min_preview_px`: un'anteprima incorporata con il lato lungo più corto di così è troppo
      piccola e si sviluppa il RAW a metà risoluzione (`half_size`);
    - `timeout_seconds`: tempo massimo per file del processo figlio che legge il RAW; oltre,
      il figlio si ferma e la foto risulta «preview unavailable». Il figlio ha anche un limite
      di tempo CPU proprio (doppio di questo), che vale anche se il server muore;
    - `max_child_mb`: memoria massima del processo figlio (spazio di indirizzi, `RLIMIT_AS`
      su Linux) e limite della memoria stimata di LibRaw per lo sviluppo half_size. Da 1536 a
      16384: lo spazio di indirizzi del figlio è già di centinaia di MB (Python, numpy, Pillow,
      LibRaw) e su alcuni PC il controllore ne ha misurati 780–1260 prima di leggere un file.
    """

    max_file_mb: int = 1024
    max_preview_mb: int = 64
    min_preview_px: int = 800
    timeout_seconds: int = 30
    max_child_mb: int = 2048

    def validate(self) -> None:
        if not (1 <= self.max_file_mb <= 16_384) or not (1 <= self.max_preview_mb <= 1024):
            raise ConfigError("invalid raw settings")
        if not (64 <= self.min_preview_px <= 8192) or not (1 <= self.timeout_seconds <= 600):
            raise ConfigError("invalid raw settings")
        if not (1536 <= self.max_child_mb <= 16_384):
            raise ConfigError("invalid raw settings")


@dataclass
class LearningConfig:
    """Apprendimento dei gusti (Fase 10). Sezione `[learning]` di `config.toml`.

    Con `enabled` le ultime `max_examples` correzioni dell'utente entrano nel prompt come
    esempi, entro `max_chars` caratteri in tutto. Disattivato: il prompt è quello di base.
    """

    enabled: bool = True
    max_examples: int = 8
    max_chars: int = 1500

    def validate(self) -> None:
        if not (0 <= self.max_examples <= 50) or not (0 <= self.max_chars <= 20_000):
            raise ConfigError("invalid learning settings")


RIGOR_LEVELS = ("lenient", "standard", "strict")
MAX_MODEL_ID = 100


@dataclass
class RigorConfig:
    """Livelli di rigore (Fase 9). Sezione `[rigor]` di `config.toml`.

    Per ogni livello (`lenient`, `standard`, `strict`):
    - `<livello>_min_sharpness`: nitidezza normalizzata minima (la stessa misura del badge
      «Blurry», vedi `docs/local-analysis-thresholds.md`); sotto, la foto è uno scarto evidente;
    - `<livello>_reject_motion`: una foto mossa (soglie del mosso di `[metrics]`) è uno scarto;
    - `<livello>_reject_exposure`: una foto bruciata o con ombre chiuse (soglie di `[metrics]`)
      è uno scarto;
    - `<livello>_clean_pick`: la foto proposta di una scena è sempre la migliore foto pulita,
      mai uno scarto evidente; una scena fatta solo di scarti non ha nessuna foto proposta.

    Gli scarti evidenti non si inviano all'AI. Significato completo: `docs/rigor-and-profiles.md`.
    """

    lenient_min_sharpness: float = 30.0
    lenient_reject_motion: bool = False
    lenient_reject_exposure: bool = False
    lenient_clean_pick: bool = False
    standard_min_sharpness: float = 50.0
    standard_reject_motion: bool = True
    standard_reject_exposure: bool = False
    standard_clean_pick: bool = False
    strict_min_sharpness: float = 80.0
    strict_reject_motion: bool = True
    strict_reject_exposure: bool = True
    strict_clean_pick: bool = True

    def level(self, name: str) -> dict:
        """Soglie di un livello (`name` deve essere in `RIGOR_LEVELS`)."""
        return {
            "min_sharpness": getattr(self, f"{name}_min_sharpness"),
            "reject_motion": getattr(self, f"{name}_reject_motion"),
            "reject_exposure": getattr(self, f"{name}_reject_exposure"),
            "clean_pick": getattr(self, f"{name}_clean_pick"),
        }

    def validate(self) -> None:
        for name in RIGOR_LEVELS:
            v = getattr(self, f"{name}_min_sharpness")
            if not (math.isfinite(v) and 0 <= v <= 100_000):
                raise ConfigError("invalid rigor settings")


@dataclass
class ModelsConfig:
    """Modello predefinito per provider cloud (Fase 9). Sezione `[models]` di `config.toml`.

    Si usa quando `[provider] model` è vuoto o non è nel catalogo. Un valore vuoto o non
    presente nel catalogo vale il primo modello del catalogo. I valori si fisseranno dopo il
    test comparativo (C4 della Fase 9): per ora sono i predefiniti di prima.
    """

    gemini: str = "gemini-2.5-flash-lite"
    openai: str = "gpt-6-luna"
    anthropic: str = "claude-haiku-5-5"

    def as_dict(self) -> dict[str, str]:
        return {"gemini": self.gemini, "openai": self.openai, "anthropic": self.anthropic}

    def validate(self) -> None:
        for v in self.as_dict().values():
            if len(v) > MAX_MODEL_ID or _has_control_chars(v):
                raise ConfigError("invalid models settings")


@dataclass
class Config:
    app: AppConfig = field(default_factory=AppConfig)
    provider: ProviderConfig = field(default_factory=ProviderConfig)
    analysis: AnalysisConfig = field(default_factory=AnalysisConfig)
    metrics: MetricsConfig = field(default_factory=MetricsConfig)
    grouping: GroupingConfig = field(default_factory=GroupingConfig)
    ollama: OllamaConfig = field(default_factory=OllamaConfig)
    evaluation: EvaluationConfig = field(default_factory=EvaluationConfig)
    export: ExportConfig = field(default_factory=ExportConfig)
    rigor: RigorConfig = field(default_factory=RigorConfig)
    models: ModelsConfig = field(default_factory=ModelsConfig)
    xmp: XmpConfig = field(default_factory=XmpConfig)
    learning: LearningConfig = field(default_factory=LearningConfig)
    raw: RawConfig = field(default_factory=RawConfig)
    custom: CustomAPIConfig = field(default_factory=CustomAPIConfig)
    # Distingue l'assenza della sezione da una sezione `[custom]` vuota. Non è serializzata:
    # serve soltanto per la migrazione non distruttiva della configurazione Ollama legacy.
    custom_present: bool = field(default=False, compare=False, repr=False)

    @property
    def key_saved(self) -> bool:
        return bool(self.provider.api_key)

    @property
    def key_owner(self) -> str:
        """Provider cloud della chiave salvata ("" se non c'è chiave).

        Per i file scritti a mano senza `key_provider` vale il provider attivo, se è cloud.
        """
        if not self.provider.api_key:
            return ""
        if self.provider.key_provider:
            return self.provider.key_provider
        return self.provider.name if self.provider.name in CLOUD_PROVIDERS else ""

    @property
    def custom_section_present(self) -> bool:
        """Sezione presente sul disco oppure valori custom già popolati in memoria."""
        return self.custom_present or self.custom != CustomAPIConfig()

    @property
    def custom_configured(self) -> bool:
        """La sezione custom è completa e il suo base URL è utilizzabile."""
        if (
            not self.custom_section_present
            or not self.custom.model
            or self.custom.type not in CUSTOM_TYPES
        ):
            return False
        return is_valid_custom_origin(self.custom.endpoint, allow_legacy_path=True)

    @property
    def custom_local(self) -> bool:
        """Località del provider custom; un indirizzo non valido non viene considerato remoto."""
        try:
            _, local = validate_custom_origin(self.custom.endpoint, allow_legacy_path=True)
        except ValueError:
            return True
        return local

    @property
    def configured(self) -> bool:
        """C'è un provider attivo utilizzabile (decide se mostrare la finestra di benvenuto)."""
        if self.provider.name == "custom":
            return self.custom_configured
        if self.provider.name == "ollama":
            return bool(self.ollama.model) and is_valid_service_url(self.ollama.url)
        return self.key_saved and self.key_owner == self.provider.name

    def validate(self) -> None:
        if not (MIN_PORT <= self.app.port <= MAX_PORT):
            raise ConfigError(f"port must be between {MIN_PORT} and {MAX_PORT}")
        if self.app.launcher not in LAUNCHER_STATES:
            raise ConfigError("unknown launcher state")
        if self.provider.name not in PROVIDERS:
            raise ConfigError("unknown provider")
        if self.provider.key_provider not in ("", *CLOUD_PROVIDERS):
            raise ConfigError("unknown key provider")
        if self.analysis.thumb_size < 64 or self.analysis.batch_size < 1:
            raise ConfigError("invalid analysis settings")
        if _has_control_chars(self.provider.api_key):
            # Una chiave vera non contiene caratteri di controllo; il messaggio non la cita.
            raise ConfigError("API key contains invalid characters")
        if len(self.provider.api_key) > MAX_KEY_LENGTH:
            raise ConfigError("API key is too long")
        self.custom.validate()
        wid = self.provider.anthropic_workspace_id
        if wid and not WORKSPACE_ID.fullmatch(wid):
            raise ConfigError("invalid Anthropic workspace ID")
        if _has_control_chars(self.ollama.url) or _has_control_chars(self.ollama.model):
            raise ConfigError("invalid ollama settings")
        self.metrics.validate()
        self.grouping.validate()
        self.evaluation.validate()
        self.export.validate()
        self.rigor.validate()
        self.models.validate()
        self.xmp.validate()
        self.learning.validate()
        self.raw.validate()


def _is_control(ch: str) -> bool:
    return ord(ch) < 0x20 or ord(ch) == 0x7F


def _has_control_chars(value: str) -> bool:
    return any(_is_control(ch) for ch in value)


def _section(raw: dict, name: str) -> dict:
    value = raw.get(name, {})
    return value if isinstance(value, dict) else {}


def _typed(section: dict, key: str, default, kind: type):
    value = section.get(key, default)
    # bool è sottoclasse di int: non lo accettiamo come numero.
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        return default
    return value


def _number(section: dict, key: str, default: float) -> float:
    """Numero (int o float, non bool); un valore di altro tipo torna al predefinito."""
    value = section.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return default
    return float(value)


def _numeric_section(raw: dict, cls):
    """Dataclass da una sezione TOML: tipo sbagliato o chiave mancante = predefinito."""
    d = cls()
    out = cls()
    for f in fields(cls):
        default = getattr(d, f.name)
        if isinstance(default, bool):
            value = _typed(raw, f.name, default, bool)
        elif isinstance(default, int):
            value = _typed(raw, f.name, default, int)
        elif isinstance(default, str):
            value = _typed(raw, f.name, default, str)
        else:
            value = _number(raw, f.name, default)
        setattr(out, f.name, value)
    return out


def _launcher_state(app: dict) -> str:
    value = _typed(app, "launcher", "unasked", str)
    return value if value in LAUNCHER_STATES else "unasked"


def _from_dict(raw: dict) -> Config:
    app, prov, ana = _section(raw, "app"), _section(raw, "provider"), _section(raw, "analysis")
    d = Config()
    cfg = Config(
        app=AppConfig(
            port=_typed(app, "port", d.app.port, int),
            language=_typed(app, "language", d.app.language, str),
            auto_quit=_typed(app, "auto_quit", d.app.auto_quit, bool),
            launcher=_launcher_state(app),
        ),
        provider=ProviderConfig(
            name=_typed(prov, "name", d.provider.name, str),
            api_key=_typed(prov, "api_key", "", str),
            model=_typed(prov, "model", "", str),
            key_provider=_typed(prov, "key_provider", "", str),
            anthropic_workspace_id=_typed(prov, "anthropic_workspace_id", "", str),
        ),
        analysis=AnalysisConfig(
            thumb_size=_typed(ana, "thumb_size", d.analysis.thumb_size, int),
            batch_size=_typed(ana, "batch_size", d.analysis.batch_size, int),
        ),
        metrics=_numeric_section(_section(raw, "metrics"), MetricsConfig),
        grouping=_numeric_section(_section(raw, "grouping"), GroupingConfig),
        ollama=_numeric_section(_section(raw, "ollama"), OllamaConfig),
        custom=_numeric_section(_section(raw, "custom"), CustomAPIConfig),
        custom_present="custom" in raw,
        evaluation=_numeric_section(_section(raw, "evaluation"), EvaluationConfig),
        export=_numeric_section(_section(raw, "export"), ExportConfig),
        rigor=_numeric_section(_section(raw, "rigor"), RigorConfig),
        models=_numeric_section(_section(raw, "models"), ModelsConfig),
        xmp=_numeric_section(_section(raw, "xmp"), XmpConfig),
        learning=_numeric_section(_section(raw, "learning"), LearningConfig),
        raw=_numeric_section(_section(raw, "raw"), RawConfig),
    )
    cfg.validate()
    return cfg


_SHORT_ESCAPES = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r", "\t": "\\t"}


def _toml_str(value: str) -> str:
    """Stringa TOML base: ogni carattere di controllo è in escape, il file resta sempre valido."""
    out = []
    for ch in value:
        if ch in _SHORT_ESCAPES:
            out.append(_SHORT_ESCAPES[ch])
        elif _is_control(ch):
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return _toml_str(value)
    return repr(value)  # int e float: repr è già un literal TOML valido


def _dumps(cfg: Config) -> str:
    metrics = "".join(
        f"{f.name} = {_toml_value(getattr(cfg.metrics, f.name))}\n" for f in fields(MetricsConfig)
    )
    grouping = "".join(
        f"{f.name} = {_toml_value(getattr(cfg.grouping, f.name))}\n" for f in fields(GroupingConfig)
    )
    evaluation = "".join(
        f"{f.name} = {_toml_value(getattr(cfg.evaluation, f.name))}\n"
        for f in fields(EvaluationConfig)
    )
    export = "".join(
        f"{f.name} = {_toml_value(getattr(cfg.export, f.name))}\n" for f in fields(ExportConfig)
    )
    rigor = "".join(
        f"{f.name} = {_toml_value(getattr(cfg.rigor, f.name))}\n" for f in fields(RigorConfig)
    )
    models = "".join(
        f"{f.name} = {_toml_value(getattr(cfg.models, f.name))}\n" for f in fields(ModelsConfig)
    )
    xmp = "".join(
        f"{f.name} = {_toml_value(getattr(cfg.xmp, f.name))}\n" for f in fields(XmpConfig)
    )
    learning = "".join(
        f"{f.name} = {_toml_value(getattr(cfg.learning, f.name))}\n" for f in fields(LearningConfig)
    )
    raw_section = "".join(
        f"{f.name} = {_toml_value(getattr(cfg.raw, f.name))}\n" for f in fields(RawConfig)
    )
    custom_section = ""
    if cfg.custom_present or cfg.custom != CustomAPIConfig():
        custom_section = (
            "[custom]\n"
            f"endpoint = {_toml_str(cfg.custom.endpoint)}\n"
            f"type = {_toml_str(cfg.custom.type)}\n"
            f"api_key = {_toml_str(cfg.custom.api_key)}\n"
            f"model = {_toml_str(cfg.custom.model)}\n"
            f"input_price = {_toml_value(cfg.custom.input_price)}\n"
            f"output_price = {_toml_value(cfg.custom.output_price)}\n\n"
        )
    return (
        "[app]\n"
        f"port = {cfg.app.port}\n"
        f"language = {_toml_str(cfg.app.language)}\n"
        f"auto_quit = {_toml_value(cfg.app.auto_quit)}\n"
        f"launcher = {_toml_str(cfg.app.launcher)}\n\n"
        "[provider]\n"
        f"name = {_toml_str(cfg.provider.name)}\n"
        f"api_key = {_toml_str(cfg.provider.api_key)}\n"
        f"model = {_toml_str(cfg.provider.model)}\n"
        f"key_provider = {_toml_str(cfg.provider.key_provider)}\n"
        f"anthropic_workspace_id = {_toml_str(cfg.provider.anthropic_workspace_id)}\n\n"
        "[ollama]\n"
        f"url = {_toml_str(cfg.ollama.url)}\n"
        f"model = {_toml_str(cfg.ollama.model)}\n\n"
        + custom_section
        + "[analysis]\n"
        f"thumb_size = {cfg.analysis.thumb_size}\n"
        f"batch_size = {cfg.analysis.batch_size}\n\n"
        "[models]\n" + models + "\n"
        "[rigor]\n" + rigor + "\n"
        "[evaluation]\n" + evaluation + "\n"
        "[export]\n" + export + "\n"
        "[xmp]\n" + xmp + "\n"
        "[learning]\n" + learning + "\n"
        "[raw]\n" + raw_section + "\n"
        "[grouping]\n" + grouping + "\n[metrics]\n" + metrics
    )


def save_config(cfg: Config, path: Path | None = None) -> Path:
    """Scrive il file in modo atomico, con permessi 0600 fin dalla creazione.

    Se il file esiste si cambiano solo le righe dei valori diversi (commenti, ordine e chiavi
    sconosciute restano). Se la forma del file non è riconosciuta (tabelle inline, chiavi
    puntate, stringhe su più righe) si riscrive il file completo.
    """
    cfg.validate()
    target = path or config_path()
    text = None
    try:
        current = target.read_text(encoding="utf-8")
        text = _updated_text(current, cfg)
        if text == current:
            return target  # nulla da cambiare
    except (OSError, UnicodeDecodeError):
        pass
    _write_atomic(target, text if text is not None else _dumps(cfg))
    return target


def _desired(cfg: Config) -> dict[str, dict]:
    """Valori da scrivere, sezione per sezione (stesse chiavi di `_dumps`)."""
    return {
        "app": {
            "port": cfg.app.port,
            "language": cfg.app.language,
            "auto_quit": cfg.app.auto_quit,
            "launcher": cfg.app.launcher,
        },
        "provider": {
            "name": cfg.provider.name,
            "api_key": cfg.provider.api_key,
            "model": cfg.provider.model,
            "key_provider": cfg.provider.key_provider,
            "anthropic_workspace_id": cfg.provider.anthropic_workspace_id,
        },
        "ollama": {"url": cfg.ollama.url, "model": cfg.ollama.model},
        "custom": {
            "endpoint": cfg.custom.endpoint,
            "type": cfg.custom.type,
            "api_key": cfg.custom.api_key,
            "model": cfg.custom.model,
            "input_price": cfg.custom.input_price,
            "output_price": cfg.custom.output_price,
        },
        "analysis": {
            "thumb_size": cfg.analysis.thumb_size,
            "batch_size": cfg.analysis.batch_size,
        },
        "evaluation": {f.name: getattr(cfg.evaluation, f.name) for f in fields(EvaluationConfig)},
        "export": {f.name: getattr(cfg.export, f.name) for f in fields(ExportConfig)},
        "grouping": {f.name: getattr(cfg.grouping, f.name) for f in fields(GroupingConfig)},
        "metrics": {f.name: getattr(cfg.metrics, f.name) for f in fields(MetricsConfig)},
        "rigor": {f.name: getattr(cfg.rigor, f.name) for f in fields(RigorConfig)},
        "models": {f.name: getattr(cfg.models, f.name) for f in fields(ModelsConfig)},
        "xmp": {f.name: getattr(cfg.xmp, f.name) for f in fields(XmpConfig)},
        "learning": {f.name: getattr(cfg.learning, f.name) for f in fields(LearningConfig)},
        "raw": {f.name: getattr(cfg.raw, f.name) for f in fields(RawConfig)},
    }


_DEFAULTS = _desired(Config())
_HEADER = re.compile(r"^[ \t]*\[[ \t]*([A-Za-z0-9_-]+)[ \t]*\][ \t]*(#.*)?$")
_ANY_HEADER = re.compile(r"^[ \t]*\[")


def _split_value(rest: str) -> tuple[str, str] | None:
    """Divide «valore  # commento» in (valore, resto). None per forme su più righe."""
    body = rest.lstrip(" \t")
    lead = rest[: len(rest) - len(body)]
    if body.startswith(('"""', "'''", "[", "{")):
        return None
    if body.startswith('"'):
        i = 1
        while i < len(body):
            if body[i] == "\\":
                i += 2
                continue
            if body[i] == '"':
                return lead + body[: i + 1], body[i + 1 :]
            i += 1
        return None
    if body.startswith("'"):
        end = body.find("'", 1)
        return None if end < 0 else (lead + body[: end + 1], body[end + 1 :])
    cut = body.find("#")
    value = body if cut < 0 else body[:cut]
    stripped = value.rstrip(" \t")
    return lead + stripped, body[len(stripped) :]


def _same(current, wanted) -> bool:
    """Il valore nel file equivale a quello voluto (10 e 10.0 sì; true e 1 no)."""
    if isinstance(current, bool) or isinstance(wanted, bool):
        return type(current) is type(wanted) and current == wanted
    if isinstance(wanted, float):
        return isinstance(current, int | float) and current == wanted
    return type(current) is type(wanted) and current == wanted


def _updated_text(text: str, cfg: Config) -> str | None:
    """`text` con i soli valori cambiati, oppure None se la forma non è riconosciuta."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += "\n"
    appended: list[str] = []
    for section, values in _desired(cfg).items():
        current = raw.get(section)
        if current is None:
            # Non aggiungiamo `[custom]` ai file legacy durante salvataggi non correlati:
            # la migrazione avviene solo al primo salvataggio custom valido.
            if section == "custom" and not cfg.custom_present and cfg.custom == CustomAPIConfig():
                continue
            appended.append(f"\n[{section}]\n")
            appended += [f"{k} = {_toml_value(v)}\n" for k, v in values.items()]
            continue
        if not isinstance(current, dict):
            return None
        headers = [i for i, ln in enumerate(lines) if (m := _HEADER.match(ln)) and m[1] == section]
        if len(headers) != 1:
            return None
        start = headers[0] + 1
        end = next((i for i in range(start, len(lines)) if _ANY_HEADER.match(lines[i])), len(lines))
        missing: list[str] = []
        for key, wanted in values.items():
            if key not in current:
                if wanted != _DEFAULTS[section][key]:
                    missing.append(f"{key} = {_toml_value(wanted)}\n")
                continue
            if _same(current[key], wanted):
                continue
            pattern = re.compile(rf"^([ \t]*{re.escape(key)}[ \t]*=)(.*?)(\r?\n)$")
            found = [i for i in range(start, end) if pattern.match(lines[i])]
            if len(found) != 1:
                return None
            m = pattern.match(lines[found[0]])
            split = _split_value(m[2])
            if split is None:
                return None
            lead = split[0][: len(split[0]) - len(split[0].lstrip(" \t"))] or " "
            lines[found[0]] = f"{m[1]}{lead}{_toml_value(wanted)}{split[1]}{m[3]}"
        if missing:
            lines[start:start] = missing
    new = "".join(lines) + "".join(appended)
    try:
        if _from_dict(tomllib.loads(new)) != cfg:
            return None
    except (tomllib.TOMLDecodeError, ConfigError):
        return None
    return new


def _write_atomic(target: Path, text: str) -> None:
    """File temporaneo 0600 nella stessa cartella, poi `os.replace`: mai un file a metà."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".config-", suffix=".tmp")  # 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        _restrict(Path(tmp), 0o600)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# Sezioni che si completano nei file creati da una versione precedente. `[provider]` non
# si completa: `key_provider` è facoltativo (se manca vale il provider attivo, vedi
# `Config.key_owner`) e così le sezioni già scritte dall'utente restano identiche.
_SECTIONS = (
    (
        "metrics",
        MetricsConfig,
        "# Local analysis thresholds added by Selecta: see docs/local-analysis-thresholds.md\n",
    ),
    (
        "grouping",
        GroupingConfig,
        "# Scene grouping thresholds added by Selecta: see docs/scene-grouping.md\n",
    ),
    (
        "ollama",
        OllamaConfig,
        "# Local model added by Selecta: Ollama address and vision model\n",
    ),
    (
        "evaluation",
        EvaluationConfig,
        "# AI evaluation in batches added by Selecta: see docs/ai-evaluation.md\n",
    ),
    (
        "export",
        ExportConfig,
        "# Export of the kept photos added by Selecta: see docs/export.md\n",
    ),
    (
        "rigor",
        RigorConfig,
        "# Rigor levels added by Selecta: see docs/rigor-and-profiles.md\n",
    ),
    (
        "models",
        ModelsConfig,
        "# Default model per provider added by Selecta: see docs/rigor-and-profiles.md\n",
    ),
    (
        "xmp",
        XmpConfig,
        "# XMP files next to the photos added by Selecta: see docs/xmp-and-learning.md\n",
    ),
    (
        "learning",
        LearningConfig,
        "# Taste learning added by Selecta: see docs/xmp-and-learning.md\n",
    ),
    (
        "raw",
        RawConfig,
        "# RAW files added by Selecta: preview and child process limits, see docs/raw.md\n",
    ),
)


def _with_missing_section(text: str, raw: dict, name: str, cls, note: str) -> str | None:
    """Testo di config.toml con le chiavi di `[name]` mancanti, o None se non serve/si può.

    Non riscrive il file da capo: aggiunge righe e lascia identico tutto il resto (valori,
    commenti, ordine). Le chiavi nuove hanno il valore predefinito.
    """
    defaults = cls()
    names = [f.name for f in fields(cls)]

    def lines(keys: list[str]) -> str:
        return "".join(f"{k} = {_toml_value(getattr(defaults, k))}\n" for k in keys)

    if name not in raw:
        sep = "" if text.endswith("\n") or not text else "\n"
        return text + sep + f"\n[{name}]\n" + note + lines(names)
    section = raw[name]
    missing = [k for k in names if k not in section] if isinstance(section, dict) else []
    header = re.compile(rf"^[ \t]*\[[ \t]*{name}[ \t]*\][ \t]*(#.*)?$", re.MULTILINE)
    headers = list(header.finditer(text))
    if not missing or len(headers) != 1:
        return (
            None  # niente da fare, oppure forma non riconosciuta (tabella inline, chiavi puntate)
        )
    end = headers[0].end()
    if end < len(text) and text[end] == "\n":
        end += 1
    elif end == len(text):
        text += "\n"
        end += 1
    return text[:end] + note + lines(missing) + text[end:]


def _add_missing_sections(target: Path, text: str, raw: dict) -> None:
    """Completa `[ollama]`, `[metrics]`, `[grouping]` e `[evaluation]` nei file creati prima
    che esistessero.

    Si scrive solo se il risultato si rilegge e i valori già presenti restano identici; in
    caso di dubbio o di errore il file non si tocca e valgono i predefiniti in memoria.
    """
    new, current = text, raw
    for name, cls, note in _SECTIONS:
        step = _with_missing_section(new, current, name, cls, note)
        if step is None:
            continue
        try:
            current = tomllib.loads(step)
        except tomllib.TOMLDecodeError:
            continue  # questa sezione non si tocca; le altre sì
        new = step
    if new == text:
        return
    try:
        parsed = tomllib.loads(new)
    except tomllib.TOMLDecodeError:
        return
    # Nessun valore già presente deve cambiare (le sezioni complete restano identiche).
    for name, value in raw.items():
        got = parsed.get(name)
        if isinstance(value, dict) and isinstance(got, dict):
            if any(got.get(k) != v for k, v in value.items()):
                return
        elif got != value:
            return
    try:
        _write_atomic(target, new)
    except OSError:
        pass  # cartella non scrivibile: si continua con i valori in memoria


def load_config(path: Path | None = None) -> Config:
    """Legge la configurazione; al primo avvio crea il file con i valori predefiniti."""
    target = path or config_path()
    if not target.exists():
        cfg = Config()
        save_config(cfg, target)
        return cfg
    _restrict(target, 0o600)  # ripristina i permessi se qualcuno li ha allargati
    try:
        text = target.read_text(encoding="utf-8")
        raw = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        # Il messaggio di tomllib può citare il contenuto: non lo propaghiamo.
        raise ConfigError("config.toml is not valid TOML") from None
    cfg = _from_dict(raw)  # valida prima di toccare il file
    _add_missing_sections(target, text, raw)
    return cfg
