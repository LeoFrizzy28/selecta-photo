# Batched AI evaluation

How Selecta asks the AI to pick the best photo of each scene, and which parameters you can change
in `config.toml`. Code: `backend/selecta/evaluation.py` (logic) and `evaluation_api.py`
(endpoints).

## Flow

1. **Candidates.** The analysed photos of the session, scene by scene (see
   [scene-grouping.md](scene-grouping.md)), without the *obvious rejects*.
2. **Cache.** A photo that already has a valid result with the same key is not sent again.
3. **Batches.** Scenes are packed into batches of `[analysis] batch_size` photos; a batch above
   the input token threshold (`max_batch_tokens`) or with an expected answer above the output
   limit (`batch × output_tokens_per_photo + 256` > 4096 tokens, `MAX_EVAL_TOKENS`) is split in
   half. With the default values a batch has at most 38 photos.
4. **Requests.** At most `max_parallel` at a time; retries with increasing waits for 429s; a
   single retry for invalid JSON.
5. **Saving.** Each batch is saved in a single transaction: results, requests and counters. An
   interruption never leaves a batch half-saved. If saving fails (database locked, disk full,
   session deleted) the evaluation stops immediately (`failed`, error `internal`): queued batches
   do not start, only requests already in flight finish. The requests of the unsaved batch are
   still recorded in `ai_requests` (separate transaction), because they were sent and paid for.
6. **Outcome.** `done` if at least one photo was evaluated in this run (or there was nothing to
   send); `failed` with error `no_results` if no new photo was evaluated and some are in error
   (persistent 429s, 5xx, invalid answers): it is not a success, even if no error was fatal.

The evaluation starts only after the estimate ("Cost estimate" → "Continue") and stops with
"Stop".

## Endpoints

| Method and path | Purpose |
| --- | --- |
| `POST /api/sessions/{id}/evaluate/estimate` | Estimate: photos, candidates, rejects, cached, requests, tokens, cost. Does not contact the provider |
| `POST /api/sessions/{id}/evaluate` | Starts in the background (202) |
| `GET /api/sessions/{id}/evaluate/progress` | `status` (idle, running, done, cancelled, failed, interrupted), `error`, counters, `requests`, `tokens_in`, `tokens_out`, `cost` (only the last evaluation started), `session` (the same counters for the whole session), `retry_in` |
| `POST /api/sessions/{id}/evaluate/cancel` | Stops: batches in flight finish and are saved, the others do not start |

`POST /api/sessions/{id}/analyze` is the local analysis. All endpoints require the same origin
(403 otherwise). 4xx errors with `{"detail": {"error": "<type>"}}`: `session_not_found` (404),
`import_not_finished`, `analysis_not_finished`, `no_analyzed_photos`, `no_key`,
`provider_not_configured`, `evaluation_running` (same session), `evaluation_busy` (another
session), `evaluation_not_running` (409). Only one evaluation at a time in the whole program: this
way the limit on parallel requests really holds towards the provider.

Results are read from `GET /api/sessions/{id}/photos` (field `ai`: score, reason, defects,
`best`, `cached`, `error`) and from `GET /api/sessions/{id}/groups` (field `ai_pick`).

## Obvious rejects and rigor

The session's rigor level decides which defects found by the local analysis exclude a photo from
being sent. The thresholds are in `[rigor]` of `config.toml`: full table in
[rigor-and-profiles.md](rigor-and-profiles.md#rigor-levels). With the default values:

| Rigor | Excluded |
| --- | --- |
| Lenient | Sharpness below 30 |
| Standard (default) | Sharpness below 50 and motion-blurred (Motion blur) |
| Strict | Sharpness below 80, motion-blurred, clipped (Clipped), crushed shadows (Crushed) |

An unknown value (for example `normal`, used by sessions created by older versions) means
*Standard*. Duplicates are not excluded: choosing between almost identical shots is the AI's job.
A scene without candidates is not sent.

## Cache

Key: (hash of the preview actually sent, provider, model, prompt version).

- The hash is the SHA-256 of the JPEG bytes actually sent, not of the path: the same folder
  imported in a new session reuses the results (copied with `cached = 1`, zero tokens).
- The prompt version is `PROMPT_VERSION:profile:rigor:profile fingerprint`
  (`evaluation.prompt_key`): changing profile, rigor or the profile file sends the requests again.
  `PROMPT_VERSION` must change every time the fixed prompt text or the answer format changes, and
  makes all results obsolete. Details in [rigor-and-profiles.md](rigor-and-profiles.md#cache-key).
  With learning active and at least one correction, the key also has `:L<examples fingerprint>`
  ([xmp-and-learning.md](xmp-and-learning.md#cache-and-prompt-key)).
- Changing provider or model sends new requests; going back to the previous model reuses its
  cache.
- Photos in error are not cached: they are sent again on the next run.
- The results shown are those for the key of the last evaluation started
  (`sessions.eval_provider`, `eval_model`, `eval_prompt`).

## Best of the group

`ai_pick` is computed at read time on the *current* groups (also after a manual merge or split):
the photo of the group with the highest AI score; on a tie, the one the AI marked as best of the
scene in its batch, then the first in time order. `recommended_photo` (the sharpest one, from the
local analysis) does not change: decisions are described in [export.md](export.md#which-photos).

## Provider answer

The prompt asks for JSON only: for every photo `id`, `score` (1-10), `reason` (at most 25
words), `defects` (short labels); for every scene the best one. Photos are numbered 1…n: the
prompt never contains file names, paths or folder names.

Tolerant parsing:

- JSON also inside a ```` ```json ```` block or surrounded by text;
- extra photos ignored; missing photos in error `missing` (without further requests);
- scores outside 1-10 clamped to the range; non-numeric scores = missing photo;
- reason truncated to 25 words (and 300 characters), at most 5 defects of 40 characters;
- the "best" photo indicated must belong to that scene of the batch, otherwise it is ignored.

If there is not even one valid photo, Selecta retries **once**; on the second invalid answer the
photos of the batch are in error `invalid_json`.

If the provider reports the answer as **truncated** because of the output token limit
(`stop_reason: max_tokens` for Anthropic, `finish_reason: length` for OpenAI,
`finishReason: MAX_TOKENS` for Gemini, `done_reason: length` for Ollama), the same request is not
repeated: the batch is split in half and each half is sent on its own (at most 2n-1 requests for n
photos). A single truncated photo is in error `truncated`. The truncated request is recorded in
`ai_requests` with outcome `truncated` and its tokens.

## Provider errors

| Type | Behaviour |
| --- | --- |
| `rate_limited` (429), `unavailable` (5xx, 529) | *All* requests pause for `retry_base_seconds × 2^attempt` (at most `retry_max_seconds`), up to `max_retries` times; then the photos of the batch are in error and the evaluation goes on |
| `invalid_key`, `quota`, `forbidden`, `model_not_found`, `redirect`, `network`, `certificate`, `proxy`, `unreachable` | The evaluation stops (`failed`): the other batches do not start, those already saved remain |
| `timeout`, `bad_request`, `bad_response` | The photos of the batch are in error, the other batches go on |

Unexpected provider exceptions become `bad_response`: their message is never logged (it might
contain request data). An anomalous value in the answer (for example `"id": "²"` or a score with
hundreds of digits) invalidates only that photo; an unexpected error while parsing the answer
counts as invalid JSON. If the evaluation fails because of an internal error, only the exception
type is logged, never the traceback (it might contain values received from the provider). The key
is registered in the log filter before every request.

## Tokens and costs

- Every request sent (including the retry of an invalid JSON or a 429) is a row in `ai_requests`
  with the tokens **reported by the provider** and the cost computed with the prices in
  `pricing.toml` ([rigor-and-profiles.md](rigor-and-profiles.md#prices-pricingtoml)). In
  `progress`, `requests`, `tokens_*` and `cost` are the sum of the requests of the last evaluation
  started (to compare with the estimate just accepted); `session` is the sum for the whole
  session, with every evaluation and every model. The boundary is `sessions.eval_req_from`, the
  last id of `ai_requests` before the start.
- In `ai_results` the batch tokens are split among the evaluated photos (the sum matches).
- The estimate uses the per-provider and per-model calibration in `pricing.toml` and the real
  prompt text ([rigor-and-profiles.md](rigor-and-profiles.md#cost-estimate)). With Ollama the cost
  is zero.
- Measured order of magnitude (test run of 22/11/2026, synthetic data, sessions of about 33
  photos of which 24 candidates): about 10-14 US cents per 1,000 session photos with GPT-6 Luna
  and Claude Haiku 5.5, about 2 dollars per 1,000 with Claude Sonnet 5.5. Counting only the
  candidate photos sent to the AI: about 13-19 cents per 1,000 with Luna and Haiku, about 3
  dollars with Sonnet 5.5. It depends on model, profile and length of the reasons.

## Parameters in `config.toml`

`[analysis] batch_size` (default 10, recommended 8-15): photos per request. It can also be changed
in Settings.

Section `[evaluation]`, added with the default values to existing files:

| Key | Default | Meaning |
| --- | --- | --- |
| `max_batch_tokens` | 80000 | Estimated input tokens above which a batch is split in half (below the 100,000 above which Claude Haiku 5.5 costs five times as much) |
| `max_parallel` | 2 | Concurrent requests (1-16) |
| `max_retries` | 4 | New attempts after a 429 or an overloaded service (0-10) |
| `retry_base_seconds` | 2.0 | Wait before the first attempt; then it doubles |
| `retry_max_seconds` | 60.0 | Maximum wait between two attempts |
| `tokens_per_photo` | 1500 | Cautious estimate of the input tokens for one preview, only to split batches (the cost estimate uses `pricing.toml`) |
| `prompt_tokens` | 600 | Estimate of the tokens of the prompt text, only to split batches |
| `output_tokens_per_photo` | 100 | Estimate of the answer tokens per photo, only to split batches |

A value out of range makes `config.toml` invalid (clear error at start-up, as for the other
sections).

## What goes to the provider

Only the cached previews (`cache/previews`, long side 1024 px): never the originals. If
`thumb_size` has been raised above 1280 px, the preview is scaled down in memory to 1024 px before
sending. Nothing is written into your photo folder. See also [privacy.md](privacy.md).
