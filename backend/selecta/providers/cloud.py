"""Provider cloud con chiave: Gemini, OpenAI e Anthropic, con chiamate HTTP dirette.

La chiave viaggia solo in un'intestazione (mai nell'URL): `x-goog-api-key` per Gemini,
`Authorization: Bearer` per OpenAI e Anthropic (Fase 12). Le immagini sono anteprime JPEG
in base64.
Il corpo delle risposte d'errore si legge solo per classificare l'errore: non si restituisce,
non si registra nei log e non entra nei messaggi.
"""

from __future__ import annotations

from urllib.parse import quote

from .base import (
    EVALUATE_TIMEOUT,
    MAX_TEST_TOKENS,
    TEST_PROMPT,
    TEST_TIMEOUT,
    Evaluation,
    ProviderError,
    VisionProvider,
    as_int,
    b64,
    error_text,
    parse_json_text,
)
from .http import HttpResponse, Transport

MAX_EVAL_TOKENS = 4096  # risposta massima di una valutazione (JSON di un lotto)


class CloudProvider(VisionProvider):
    """Base dei provider con chiave: la chiave non compare mai in repr o messaggi."""

    def __init__(
        self,
        api_key: str,
        model: str,
        transport: Transport | None = None,
        endpoint: str | None = None,
    ) -> None:
        super().__init__(model, transport)
        self._api_key = api_key
        # Per i provider ufficiali è None e vale URL; per un custom è l'URL completo di inferenza.
        self.endpoint = endpoint

    def __repr__(self) -> str:
        return f"{type(self).__name__}(model={self.model!r})"

    def test_connection(self) -> dict:
        self._generate([], TEST_PROMPT, MAX_TEST_TOKENS, TEST_TIMEOUT)
        return {}

    def evaluate(self, images: list[bytes], prompt: str) -> Evaluation:
        timeout = getattr(self, "evaluate_timeout", EVALUATE_TIMEOUT)
        return self._generate(images, prompt, MAX_EVAL_TOKENS, timeout)

    def _generate(
        self, images: list[bytes], prompt: str, max_tokens: int, timeout: float
    ) -> Evaluation:
        url, headers, body = self._build(images, prompt, max_tokens)
        resp = self._send("POST", url, headers, body, timeout)
        if resp.status != 200:
            raise ProviderError(self._error_kind(resp))
        try:
            return self._parse(resp.data)
        except ProviderError:
            raise
        except Exception:  # forma inattesa: nessun dettaglio della risposta
            raise ProviderError("bad_response") from None

    def _build(self, images: list[bytes], prompt: str, max_tokens: int):
        raise NotImplementedError

    def _parse(self, data: object) -> Evaluation:
        raise NotImplementedError

    def _error_kind(self, resp: HttpResponse) -> str:
        return self._classify(resp.status, resp.data)


def _evaluation(
    text: str, input_tokens: object, output_tokens: object, truncated: bool = False
) -> Evaluation:
    return Evaluation(
        text=text,
        data=parse_json_text(text),
        input_tokens=as_int(input_tokens),
        output_tokens=as_int(output_tokens),
        truncated=truncated,
    )


class _VersionRejected(Exception):
    """Il server Anthropic non accetta la versione dell'API richiesta."""


class AnthropicProvider(CloudProvider):
    """Messages API.

    Autenticazione (Fase 12, pagina ufficiale «Authentication», platform.claude.com, verificata
    il 28/11/2026): la chiave va in `Authorization: Bearer <key>`; `x-api-key` è «legacy», ancora
    accettato ma non più usato qui. Per una chiave non legata a un workspace serve
    `anthropic-workspace-id: <ID>` (campo facoltativo «Workspace ID» delle impostazioni).
    Versione: `anthropic-version: 2026-10-21`; la pagina del versioning elenca anche
    `2023-06-01`: se la versione nuova venisse rifiutata si riprova una volta con quella.
    Vedi docs/providers-and-keys.md.
    """

    name = "anthropic"
    URL = "https://api.anthropic.com/v1/messages"
    API_VERSION = "2026-10-21"
    FALLBACK_VERSION = "2023-06-01"

    def __init__(
        self,
        api_key: str,
        model: str,
        transport: Transport | None = None,
        workspace_id: str = "",
        endpoint: str | None = None,
    ) -> None:
        super().__init__(api_key, model, transport, endpoint=endpoint)
        self._version = self.API_VERSION
        self._workspace_id = workspace_id

    def _generate(self, images, prompt, max_tokens, timeout):
        try:
            return super()._generate(images, prompt, max_tokens, timeout)
        except _VersionRejected:
            self._version = self.FALLBACK_VERSION
            return super()._generate(images, prompt, max_tokens, timeout)

    def _build(self, images, prompt, max_tokens):
        content: list[dict] = [
            {
                "type": "image",
                "source": {"type": "base64", "media_type": "image/jpeg", "data": b64(img)},
            }
            for img in images
        ]
        content.append({"type": "text", "text": prompt})
        headers = {"anthropic-version": self._version}
        if self._api_key or self.endpoint is None:
            headers["Authorization"] = f"Bearer {self._api_key}"
        if self._workspace_id:
            headers["anthropic-workspace-id"] = self._workspace_id
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": content}],
        }
        return self.endpoint or self.URL, headers, body

    def _parse(self, data):
        text = "".join(
            part.get("text", "")
            for part in data["content"]
            if isinstance(part, dict) and part.get("type") == "text"
        )
        usage = data.get("usage") or {}
        truncated = data.get("stop_reason") == "max_tokens"
        return _evaluation(text, usage.get("input_tokens"), usage.get("output_tokens"), truncated)

    def _error_kind(self, resp):
        msg = error_text(resp.data)
        if (
            resp.status == 400
            and "anthropic-version" in msg
            and self._version != self.FALLBACK_VERSION
        ):
            raise _VersionRejected
        if resp.status in (400, 429) and any(
            w in msg for w in ("credit", "billing", "spend limit", "spend_limit")
        ):
            return "quota"
        if resp.status == 529:
            return "unavailable"
        return self._classify(resp.status, resp.data)


class OpenAIProvider(CloudProvider):
    name = "openai"
    URL = "https://api.openai.com/v1/chat/completions"
    QUOTA_CODES = (
        "insufficient_quota",
        "credit_balance_exhausted",
        "spend_limit_exceeded",
        "usage_limit_exceeded",
        "billing",
    )

    def _build(self, images, prompt, max_tokens):
        content: list[dict] = [{"type": "text", "text": prompt}]
        content += [
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{b64(img)}", "detail": "auto"},
            }
            for img in images
        ]
        headers = (
            {"Authorization": f"Bearer {self._api_key}"}
            if self._api_key or self.endpoint is None
            else {}
        )
        body = {
            "model": self.model,
            "max_completion_tokens": max_tokens,
            "messages": [{"role": "user", "content": content}],
        }
        return self.endpoint or self.URL, headers, body

    def _parse(self, data):
        choice = data["choices"][0]
        message = choice["message"]
        text = message.get("content") or ""
        usage = data.get("usage") or {}
        truncated = choice.get("finish_reason") == "length"
        return _evaluation(
            text, usage.get("prompt_tokens"), usage.get("completion_tokens"), truncated
        )

    def _error_kind(self, resp):
        msg = error_text(resp.data)
        if resp.status in (429, 403) and any(c in msg for c in self.QUOTA_CODES):
            return "quota"
        if resp.status in (400, 404) and ("model_not_found" in msg or "does not exist" in msg):
            return "model_not_found"
        return self._classify(resp.status, resp.data)


class GeminiProvider(CloudProvider):
    name = "gemini"
    BASE = "https://generativelanguage.googleapis.com/v1beta/models/"

    def _build(self, images, prompt, max_tokens):
        parts: list[dict] = [
            {"inlineData": {"mimeType": "image/jpeg", "data": b64(img)}} for img in images
        ]
        parts.append({"text": prompt})
        # La chiave va nell'intestazione, mai nella query string (?key=...).
        url = f"{self.BASE}{quote(self.model, safe='')}:generateContent"
        headers = {"x-goog-api-key": self._api_key}
        body = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"maxOutputTokens": max_tokens},
        }
        return url, headers, body

    def _parse(self, data):
        candidates = data.get("candidates") or []
        content = (candidates[0].get("content") or {}) if candidates else {}
        parts = content.get("parts") or []
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
        usage = data.get("usageMetadata") or {}
        truncated = bool(candidates) and candidates[0].get("finishReason") == "MAX_TOKENS"
        return _evaluation(
            text, usage.get("promptTokenCount"), usage.get("candidatesTokenCount"), truncated
        )

    def _error_kind(self, resp):
        msg = error_text(resp.data)
        if resp.status in (400, 401, 403) and (
            "api_key_invalid" in msg or "api key not valid" in msg or "api key expired" in msg
        ):
            return "invalid_key"
        if resp.status == 400 and "billing" in msg:
            return "quota"
        if resp.status == 429:
            if "rate_limit_exceeded" in msg or "too_many_requests" in msg:
                return "rate_limited"
            return "quota"  # RESOURCE_EXHAUSTED / quota_exceeded: quota del progetto
        return self._classify(resp.status, resp.data)


CLOUD_CLASSES: dict[str, type[CloudProvider]] = {
    "gemini": GeminiProvider,
    "openai": OpenAIProvider,
    "anthropic": AnthropicProvider,
}
