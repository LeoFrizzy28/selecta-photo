"""Provider locale Ollama: nessuna chiave, solo indirizzo e nome del modello.

L'indirizzo lo sceglie l'utente, quindi si valida con cura: solo http/https, niente
credenziali, query o frammenti nell'URL; nessun reindirizzamento seguito; proxy di sistema
ignorati (il servizio è locale); timeout brevi. Il corpo delle risposte del servizio non si
restituisce mai all'interfaccia: si leggono solo i nomi dei modelli e le capacità.
"""

from __future__ import annotations

from ..urls import ServiceUrlError, validate_custom_url, validate_service_url
from .base import (
    EVALUATE_TIMEOUT,
    Evaluation,
    ProviderError,
    VisionProvider,
    as_int,
    b64,
    parse_json_text,
)
from .http import Transport, UrllibTransport

PING_TIMEOUT = 5.0  # secondi: il servizio locale risponde subito, se c'è
OLLAMA_EVALUATE_TIMEOUT = max(EVALUATE_TIMEOUT, 300.0)  # i modelli locali possono essere lenti


# La validazione sta in `selecta.urls` (serve anche a config.py); qui i nomi storici.
OllamaUrlError = ServiceUrlError
validate_ollama_url = validate_service_url


def _names_match(installed: str, wanted: str) -> bool:
    if installed == wanted:
        return True
    # "llava" equivale a "llava:latest"
    if ":" not in wanted and installed == f"{wanted}:latest":
        return True
    return ":" not in installed and wanted == f"{installed}:latest"


class OllamaProvider(VisionProvider):
    name = "ollama"

    def __init__(
        self,
        url: str,
        model: str,
        transport: Transport | None = None,
        *,
        allow_path: bool = False,
        api_key: str = "",
    ) -> None:
        base, _ = (validate_custom_url(url) if allow_path else validate_ollama_url(url))
        super().__init__(model, transport or UrllibTransport(use_proxy=False))
        self.base = base
        self._api_key = api_key

    def __repr__(self) -> str:
        return f"OllamaProvider(model={self.model!r})"

    def _call(self, method: str, path: str, body: dict | None, timeout: float):
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        try:
            return self._send(method, self.base + path, headers, body, timeout)
        except ProviderError as err:
            # Per un servizio locale «rete» significa «non raggiungibile».
            if err.kind in ("network", "timeout"):
                raise ProviderError("unreachable", err.cause) from None
            raise

    def test_connection(self) -> dict:
        """Il servizio risponde e il modello è installato. Restituisce `{"vision": bool|None}`."""
        resp = self._call("GET", "/api/tags", None, PING_TIMEOUT)
        if resp.status != 200 or not isinstance(resp.data, dict):
            raise ProviderError("unreachable" if resp.status >= 500 else "bad_response")
        models = resp.data.get("models")
        if not isinstance(models, list):
            raise ProviderError("bad_response")
        names = [
            m.get(k)
            for m in models
            if isinstance(m, dict)
            for k in ("name", "model")
            if isinstance(m.get(k), str)
        ]
        if not any(_names_match(n, self.model) for n in names):
            raise ProviderError("model_not_found")
        return {"vision": self._has_vision()}

    def _has_vision(self) -> bool | None:
        """Capacità «vision» del modello, se il servizio la dichiara (versioni recenti)."""
        try:
            resp = self._call("POST", "/api/show", {"model": self.model}, PING_TIMEOUT)
        except ProviderError:
            return None
        if resp.status != 200 or not isinstance(resp.data, dict):
            return None
        caps = resp.data.get("capabilities")
        if not isinstance(caps, list):
            return None
        return "vision" in caps

    def evaluate(self, images: list[bytes], prompt: str) -> Evaluation:
        body = {
            "model": self.model,
            "messages": [
                {"role": "user", "content": prompt, "images": [b64(img) for img in images]}
            ],
            "stream": False,
            "format": "json",
        }
        timeout = getattr(self, "evaluate_timeout", OLLAMA_EVALUATE_TIMEOUT)
        resp = self._call("POST", "/api/chat", body, timeout)
        if resp.status == 404:
            raise ProviderError("model_not_found")
        if resp.status != 200 or not isinstance(resp.data, dict):
            raise ProviderError("unavailable" if resp.status >= 500 else "bad_response")
        try:
            text = resp.data["message"]["content"]
            if not isinstance(text, str):
                raise TypeError
        except (KeyError, TypeError):
            raise ProviderError("bad_response") from None
        return Evaluation(
            text=text,
            data=parse_json_text(text),
            input_tokens=as_int(resp.data.get("prompt_eval_count")),
            output_tokens=as_int(resp.data.get("eval_count")),
            truncated=resp.data.get("done_reason") == "length",
        )
