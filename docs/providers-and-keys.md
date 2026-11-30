# Vision providers and API keys

Selecta can ask a vision model to pick the best photo of each scene. You choose the provider:
Anthropic, OpenAI or Google Gemini with your own API key, or Ollama running on your own machine
(no key, no cost). The AI step is optional: without a provider, Selecta still groups the photos
and recommends one per scene from the local analysis. The code is in
`backend/selecta/providers/`.

Facts about the providers (authentication, prices, models) were checked on the official pages in
November 2026. Providers change them often: check the provider's own pages before relying on a
price.

## Recognising the provider from the key

Selecta guesses the provider from the beginning of the key, in this order: `sk-ant-`, then
`AIza`, then `sk-`. The guess is only a hint. If the key does not match any of these, the
Settings page shows a drop-down menu and you choose the provider yourself.

| Provider | Prefix used for the guess | Notes |
| --- | --- | --- |
| Anthropic | `sk-ant-` | The prefix shown in Anthropic's own examples (`sk-ant-...`) |
| OpenAI | `sk-` | Also covers keys such as `sk-proj-...` |
| Gemini | `AIza` | Keys created in Google AI Studio are "auth keys" bound to a service account; if your key has a different prefix, choose the provider from the menu |

Accepted format for every key: 8 to 512 printable ASCII characters, without spaces (the key
travels in an HTTP header). Leading and trailing spaces are removed.

The key is stored only in `config.toml`, in your user data folder (see the README). It never
appears in logs, API responses, error messages or exported files.

## How the key is sent

| Provider | Header | Notes |
| --- | --- | --- |
| Anthropic | `Authorization: Bearer <key>`, `anthropic-version: 2026-10-21` and, if set, `anthropic-workspace-id` | `Authorization: Bearer` is the documented way; the legacy `x-api-key` header is not used. A key scoped to the whole organisation (not to one workspace) must name a workspace in `anthropic-workspace-id`, otherwise Anthropic answers 400 `invalid_request_error`: fill in the optional **Workspace ID** field in Settings (the value in the ID column of the Workspaces page of the Claude Console, in the form `wrkspc_…`). A key scoped to one workspace does not need it. If the server rejects the API version, Selecta retries once with `2023-06-01` |
| OpenAI | `Authorization: Bearer <key>` | Chat Completions endpoint, with `max_completion_tokens` (`max_tokens` is deprecated) |
| Gemini | `x-goog-api-key` | Never in the query string (`?key=`) |
| Ollama | none | Local service, no key |

## Models and prices

The model list is in `backend/selecta/providers/catalog.py`; prices are in
`backend/selecta/pricing.toml` (dollars per million tokens). You can override the prices without
changing the program: see [rigor-and-profiles.md](rigor-and-profiles.md#prices-pricingtoml).

| Provider | Model | Input / output (USD per 1M tokens) | Default |
| --- | --- | --- | --- |
| Gemini | `gemini-2.5-flash-lite` | 0.10 / 0.40 | yes |
| Gemini | `gemini-3.1-flash-lite` | 0.25 / 1.50 | |
| Gemini | `gemini-3-flash-preview` | 0.50 / 3.00 | |
| OpenAI | `gpt-6-luna` | 0.10 / 0.50 | yes |
| OpenAI | `gpt-6.1-sol` | 2.00 / 10.00 | |
| Anthropic | `claude-haiku-5-5` | 0.10 / 0.50 | yes |
| Anthropic | `claude-sonnet-5-5` | 2.00 / 10.00 | |
| Anthropic | `claude-opus-5-5` | 4.00 / 20.00 | |

- **Claude Haiku 5.5** costs more for prompts over 100,000 tokens (0.50 / 2.50). Selecta splits
  batches at 80,000 estimated input tokens (`[evaluation] max_batch_tokens`), so a normal batch
  stays below that threshold.
- **Gemini 3.1 Flash-Lite will be shut down.** Google lists **7 May 2027** as its shutdown date
  (the earliest possible date) and recommends `gemini-3.5-flash-lite` as the replacement. It is
  never the default model (`catalog.RETIRING`) and stays selectable until then. Selecta's
  default Gemini model, `gemini-2.5-flash-lite`, has no shutdown date announced.
- **Gemini 3 Flash** is a preview model: Google may change or withdraw it.
- The default model of each provider can be changed in `config.toml`, section `[models]`
  ([rigor-and-profiles.md](rigor-and-profiles.md#default-model-per-provider)).

## Ollama

- **Address** (`backend/selecta/urls.py`, default `http://127.0.0.1:11434`): only `http` or
  `https`. No credentials, query, fragment or path, no control characters; the port must be
  valid.
- **Non-local address:** must be confirmed explicitly (`allow_remote`), because previews would
  travel over the network. Without confirmation the server answers `remote_not_confirmed` and
  contacts nothing.
- **Invalid address in `config.toml`** (for example written by hand with credentials): the status
  reports `url_invalid`, never returns the address, and treats Ollama as not configured.
- **Test:** `/api/tags` checks that the model exists, `/api/show` reads its `vision` capability.
  No redirect is followed, the timeout is 5 s and the response body is never forwarded.
- The model must support images (for example a model with the `vision` capability in Ollama).

## Errors

Error types returned by the endpoints (texts in `frontend/src/texts.ts`, section `errors`):

- `invalid_key`, `quota`, `rate_limited`, `forbidden`, `model_not_found`, `network`,
  `certificate`, `proxy`, `timeout`, `unreachable`, `unavailable`, `redirect`, `bad_request`,
  `bad_response`;
- local checks: `invalid_format`, `unknown_provider`, `invalid_model`, `no_key`, `invalid_url`,
  `remote_not_confirmed`, `ollama_not_configured`, `config_invalid`.

The provider's error body is read only to classify the error and never leaves the program: no
response, log line or message contains it.

If the key test in Settings fails with a network, certificate or proxy error, run
`selecta --check-connection` ([distribution.md](distribution.md#https-connection-to-the-providers-certificates-and-proxies)).
