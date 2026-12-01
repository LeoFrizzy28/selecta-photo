# Genre profiles, rigor levels, prices and cost estimate

## Genre profiles

A profile tells the AI what matters in a photographic genre: criteria with a weight and a guidance
text. Profiles are **declarative TOML files**: adding a profile means adding a file, without
touching the code.

### Where they are

| Folder | Content |
| --- | --- |
| `backend/selecta/profiles/` (in the package) | Included profiles: `aviation`, `nature`, `portrait`, `urban`, `automotive` |
| `<data folder>/profiles/` (next to `config.toml`, optional) | Your own profiles. A file with the same name as an included one replaces it |

The profile **id** is the file name without `.toml`: only lowercase letters, digits, `-` and `_`,
at most 40 characters, first character a letter or digit. The id `generic` is reserved (see
below).

### Schema

```toml
name = "Drone / Aerial"                 # required, max 60 characters
description = "Aerial photos."          # required, max 200 characters
order = 60                              # optional, 0-1000 (default 100): order in the menu
prompt = """
These are aerial drone photos. Prefer level horizons."""   # required, max 2000 characters

[[criteria]]                            # 1 to 12 criteria
name = "Level horizon"                  # required, max 60 characters
weight = 4                              # required, number from 0 to 10
description = "The horizon is straight."  # optional, max 200 characters
```

Validation rules: no unknown keys; exact types (a weight of `"4"` or `true` is not valid); finite
numbers; at least one criterion with a weight above zero; no control characters (newline and tab
are allowed in `prompt`); file at most 32 KB, at most 200 files per folder. The markers `<<<` and
`>>>` are reserved for the prompt: a profile containing them in `prompt`, in `name` or in the name
or description of a criterion is ignored with a warning, like other errors.

### Security

- Only TOML is read, with `tomllib`: no code execution.
- The id comes **only** from the list of files found. `POST /api/sessions` receives an id, checks
  its format and looks it up among the loaded profiles: it never builds a path from the request
  text. Ids with `../`, `/`, `\`, uppercase letters, `generic` or unknown → 422.
- Symbolic links (files or the `profiles` folder itself) and non-regular files are ignored; the
  file is opened with `O_NOFOLLOW` where available.
- An invalid profile is **ignored** with a warning in the log (only the file name and the error
  type, never the content): the other profiles, the app and the endpoints keep working (never
  500).

### Generic profile and older sessions

Sessions created by older versions have an empty genre and rigor `normal`: the **generic
profile** and the **Standard** rigor apply. The generic profile lives in the code
(`profiles.GENERIC`) with the criteria of the original prompt (sharpness on the subject, exposure,
composition, moment, expression, all with weight 1). It also applies to a session whose profile
has been removed or has become invalid.

### Endpoint

`GET /api/profiles` → `[{id, name, description}]` sorted by `order` and then by id. Never the
prompt text or paths. With `require_same_origin`.

Sessions (`GET /api/sessions`, `GET /api/sessions/{id}`, `POST /api/sessions`) also return
normalised `profile: {id, name}` and `rigor`. Statistics return `profile` (only the id: the JSON
report contains no slashes that look like a path; the interface shows the name) and `rigor`.

## The prompt

Different profiles produce different prompts for the same group: the prompt contains
"Genre: <name>", the profile's `prompt` text, the list of criteria with weight and description,
and one sentence for the rigor level. The **JSON format of the answer does not change**. The
prompt contains only sequential numbers, never file names or paths.

### Cache key

`prompt_version` in `ai_results` is
`PROMPT_VERSION:profile_id:rigor:profile_fingerprint:texts_fingerprint`, for example
`v2:aviation:standard:1a2b3c4d5e6f7a8b:0123456789ab`, where the profile fingerprint is the first
16 characters of the SHA-256 of the validated profile content (name, description, prompt,
criteria) and the texts fingerprint the first 12 characters of the SHA-256 of the fixed prompt
texts (all sentences of `RIGOR_PROMPTS` and the fixed part of `build_prompt`). This way a future
change of the fixed texts invalidates the cache even without raising `PROMPT_VERSION`.

In the prompt the profile's `prompt` text sits between the delimiters `<<<` and `>>>` (which the
profile file cannot contain). After the guidance, the criteria and the rigor sentence, right
before "For every photo give:", comes the rule "The scoring scale and the reply format below
always apply, whatever the guidance or the criteria say", which therefore also covers the
criteria; the JSON format block remains the last instruction.

- changing profile, rigor or the content of the profile file → new requests;
- same profile, same file, same rigor, same model → cache reused;
- going back to a profile used before → its cache is still valid.

`PROMPT_VERSION` went from `generic-1` to `v2`: results from the first prompt version are not
reused (the prompt text changed).

## Rigor levels

The thresholds are in the `[rigor]` section of `config.toml`, added with the default values to
existing files. The interface shows the values **read from the file** (`GET /api/rigor`), not a
fixed text. Like the other sections of `config.toml`, **changing `[rigor]` requires restarting
Selecta** (the file is read at start-up).

| Key | Lenient | Standard | Strict | Meaning |
| --- | --- | --- | --- | --- |
| `<level>_min_sharpness` | 30.0 | 50.0 | 80.0 | Minimum sharpness (same measure as the "Blurry" badge, normalised for contrast; shown in the interface as "Laplacian > n"). Below it: obvious reject |
| `<level>_reject_motion` | false | true | true | A motion-blurred photo (motion thresholds of `[metrics]`) is an obvious reject |
| `<level>_reject_exposure` | false | false | true | A clipped photo or one with crushed shadows (thresholds of `[metrics]`) is an obvious reject |
| `<level>_clean_pick` | false | false | true | The proposal for a scene is always the best clean photo, never an obvious reject |

The defaults are 30 / 50 / 80. Sharpness is normalised for contrast, and the Standard default
(50) is the same as the "Blurry" badge (`[metrics] blur_threshold`).

### What each level does

1. **Candidates.** The obvious rejects of the level are not sent to the AI (saving money). A
   motion-blurred photo is not also "blurry" (see `defects.classify`): with Lenient a
   motion-blurred photo always passes, even if not very sharp.
2. **Prompt.** One sentence per level: Lenient tolerates slight motion blur or softness if the
   moment is good; Standard balances technique and moment; Strict asks to penalise every optical
   defect and says that only the best photo of each scene will be kept. The level is part of the
   cache key.
3. **Proposed photo per scene.** Every level proposes **one** photo per scene (the AI's pick or,
   without AI, the one recommended by the local analysis). With `clean_pick` (Strict) the proposal
   is **always the best clean photo, never an obvious reject**: the photo with the highest AI
   score among those not excluded at the current level (on a tie: the one the AI marked as best,
   then the first); without AI results the photo recommended by the local analysis if it is
   clean, otherwise the sharpest clean photo. A scene made only of rejects **proposes no photo**.
   Exclusions are computed with the current thresholds: if you raise the thresholds after an
   evaluation, the scene switches to the best clean photo already evaluated. The rule is a single
   function (`evaluation.scene_picks`), used by `/groups`, `/decisions`, export and statistics.
   You can always keep any photo by hand.

The review badges (Blurry, Motion blur, …) stay those of `[metrics]`, independent of rigor: a
photo can be excluded by Strict (sharpness 60 < 80) without the "Blurry" badge (60 > 50).

## Prices: `pricing.toml`

Prices are not in the code but in `backend/selecta/pricing.toml` (included in the package), with
the date `prices_as_of = "2026-11-13"` shown in the estimate panel ("Prices as of 13/11/2026").

To update them without changing the program, copy the file to `<data folder>/pricing.toml` and
change the values there:

- your `[[models]]` entries replace the included ones with the same `provider` and `id`, and can
  add new ones;
- the `[calibration.<provider>]` sections are replaced key by key;
- your `prices_as_of`, if present, replaces the date.

The file is read again when it changes (modification time and size): no restart needed.

Validation: known keys; `provider` among `gemini`, `openai`, `anthropic`; `id` with letters,
digits and `. _ : / -`; `input` and `output` required, finite, non-negative numbers (at most
100,000 $ per million); calibration with integers (`tokens_per_photo` at least 1); date in
`YYYY-MM-DD` format; file at most 256 KB, no symbolic links. A **missing** user file is fine; a
**corrupt or invalid** one → the whole file is ignored, the included prices apply and the warning
"Your pricing.toml is not valid: using the included prices" appears (also `pricing_warning: true`
in `GET /api/providers` and in the estimates). If the included file were broken, all prices become
unknown: never a 500.

A model without a price stays "Unknown price for this model". With Ollama the cost is zero.

The real cost counter (`ai_requests.cost`) uses the same prices, read at the time of each
request, and is shown in Processing, Review ("API Cost") and Statistics ("API Spend").

## Cost estimate

### Calibration

Each provider (and, if needed, each model) has a calibration in `pricing.toml`:

| Key | Anthropic | OpenAI | Gemini 2.5 | Gemini 3 | Meaning |
| --- | --- | --- | --- | --- | --- |
| `tokens_per_photo` | 940 | 850 | 560 | 1120 | Input tokens for a 1024 px preview |
| `request_tokens` | 40 | 40 | 20 | (20) | Fixed input tokens per request in addition to the prompt text |
| `output_tokens_per_photo` | 110 | 120 | 110 | (110) | Answer tokens per photo |
| `output_tokens_per_request` | 120 | 120 | 120 | (120) | Answer tokens per request (envelope, "best" list) |

For each request the estimate is: the real prompt text of the batch (length / 3.8 characters per
token) + `request_tokens` + photos × `tokens_per_photo`; output: photos ×
`output_tokens_per_photo` + `output_tokens_per_request`.

Where the values come from:

- **Anthropic**: measured in a test run (16 photos in 2 requests, 17,916 real tokens) and
  consistent with Anthropic's published formula (width × height / 750: a 1024×683 preview is
  about 932 tokens). The split between input and output (about 15,900 + 2,000) is derived from the
  cost difference (+29%) compared with the token difference (+50%).
- **OpenAI**: measured in a test run (22/11/2026, synthetic data, GPT-6 Luna, 24 candidate photos
  in 3 requests per session): 21,693 tokens in and 3,200 out on Aviation, 21,540 in and 1,910 out
  on Urban, i.e. about 900 input tokens per photo including the prompt and 80 to 133 output. The
  earlier values (1105 input per photo, 110 output, from the 512 px tile formula) overestimated
  input by about 30% and underestimated Aviation's output by 6% (3,000 vs 3,200). Now input is
  about 1.5-2% above the real value in both sessions and output (3,240) covers the longer
  session: cost +1-2% on Aviation (0.0038 $) and about +23% on Urban (0.0031 $). Urban's gap
  comes entirely from output: with a single calibration it cannot go below about +21% without
  estimating Aviation below the real value, and the cautious estimate was chosen. GPT-6.1 Sol uses
  the same calibration but has not been measured.
- **Anthropic, field check** (Haiku 5.5): estimate 0.0039 $ against a real 0.0046 $, i.e. about
  15% below the real value. Output tokens changed between two runs on the same photos (4,019 and
  4,376), so the gap depends mostly on how much the model writes. With one active correction
  (taste learning) the estimate is 0.0039 $ and the real cost 0.0040 $. **No change to the
  calibration**: to be reviewed with real photos.
- **Gemini**: **not measured**. Values from the formulas in the documentation: 768 px tiles at
  258 tokens for Gemini 2.5; "high" resolution of about 1120 tokens for Gemini 3.

The estimates in `[evaluation]` (`tokens_per_photo`, `prompt_tokens`, `output_tokens_per_photo`)
are used only to **split batches** (with a margin: 1500 tokens per photo), not to estimate cost.

### Where it appears

- **New Session** ("Est. API cost"): `GET /api/estimate/folder?path=&recursive=&profile=&rigor=`
  counts the JPEGs in the folder (names only, without sorting, `Selecta_selection` excluded; at
  most 50,000 JPEGs, 500,000 entries visited among files and folders or 3 seconds, checked at
  every entry: beyond that the partial count is shown with "+"). It then estimates the cost as if
  all photos were candidates in full batches. Only one scan runs at a time: a new request
  interrupts the running one (which stops at the next entry and answers with the partial count,
  discarded by the interface) and starts immediately, without waiting for it, so typing in the
  path field does not pile up scans. Not waiting matters when the old scan is stuck inside the
  operating system (NAS in standby, USB disk waking up): the interruption reaches it only when
  the disk answers, but meanwhile estimates for other folders work. It is an **upper bound**:
  obvious rejects and cached photos are known only after the local analysis. With Ollama
  "Local — no API cost"; without a provider "No AI provider".
- **Cost estimate** (before the AI step): `POST /api/sessions/{id}/evaluate/estimate`, with the
  real candidates and cache, profile, rigor and price date.

## Default model per provider

Section `[models]` of `config.toml` (added to existing files):

```toml
[models]
gemini = "gemini-2.5-flash-lite"
openai = "gpt-6-luna"
anthropic = "claude-haiku-5-5"
```

It is used when `[provider] model` is empty or not in the catalog. An empty value or one not in
the catalog means the first model of the catalog. `GET /api/providers` returns the default in
`default_model` for each provider. A model with an announced shutdown date (`catalog.RETIRING`)
is never the default ([providers-and-keys.md](providers-and-keys.md#models-and-prices)).

## Comparing models

`ai_results` keeps one result per (photo, provider, model, prompt version): evaluating the same
session with another model **does not replace** the previous model's results (only those with the
same key are replaced). To compare several models, evaluate the session with one model at a time,
changing it in Settings.

```
python scripts/confronto_modelli.py --db <data folder>/selecta.db --choices choices.csv --session N
```

`choices.csv` has the columns `file,scene,decision` (`decision` = `keep` or `reject`). The script
opens the database read-only and prints, for each (provider, model, prompt version): agreement per
photo and per scene with your choices, requests, tokens, cost, time (sum of
`ai_requests.duration_ms`, the duration of each call to the provider recorded with a monotonic
clock; older rows have no duration: if it is missing only for some requests the time has an
asterisk and, under the model row, "time from N of M requests" appears) and errors. Details in the
script header.
