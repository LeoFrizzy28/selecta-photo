# Provider di visione e chiavi API

Questo documento raccoglie le scelte della Fase 6 sui provider e l'esito della verifica sulle pagine ufficiali. La verifica è del 18 novembre 2026 ed è da ripetere prima del rilascio. Il codice è in `backend/selecta/providers/`.

## Riconoscimento del provider dalla chiave

Il provider si riconosce dal prefisso della chiave, in quest'ordine: prima `sk-ant-`, poi `AIza`, poi `sk-`. Il riconoscimento è solo indicativo. Se il prefisso non corrisponde a nessun provider, l'interfaccia mostra un menu a tendina e l'utente sceglie il provider.

| Provider | Prefisso | Esito della verifica | Fonte |
| --- | --- | --- | --- |
| Anthropic | `sk-ant-` | Confermato: «The Console shows the full key, which starts with `sk-ant-`» (esempio `sk-ant-api03-...`) | platform.claude.com/docs/en/get-api-key |
| OpenAI | `sk-` | **Non documentato**: nessuna pagina ufficiale leggibile indica il prefisso (guide alle chiavi, quickstart, reference); la pagina dell'autenticazione su platform.openai.com risponde 403. `sk-` copre anche `sk-proj-` e `sk-svcacct-` | developers.openai.com/api/docs/guides/api-keys |
| Gemini | `AIza` | **Solo come esempio** (`AIzaSy…` nella pagina sulle chiavi API di Google Cloud), non come regola. Dal 28 maggio 2026 AI Studio crea solo «auth keys» legate a un service account: nessuna pagina dice se hanno un prefisso diverso | aistudio.google.com/docs/api-key, docs.cloud.google.com/docs/authentication/api-keys |

Formato accettato per ogni chiave: da 8 a 512 caratteri ASCII stampabili, senza spazi (la chiave va in un'intestazione HTTP). Gli spazi all'inizio e alla fine vengono tolti.

## Come viaggia la chiave

| Provider | Intestazione | Note |
| --- | --- | --- |
| Gemini | `x-goog-api-key` | Mai nella query string (`?key=`), anche se alcuni esempi di Google la usano: è il metodo indicato da Google Cloud |
| OpenAI | `Authorization: Bearer` | `chat/completions`, con `max_completion_tokens` (`max_tokens` è deprecato) |
| Anthropic | `Authorization: Bearer <key>`, `anthropic-version: 2026-10-21` e, se impostato, `anthropic-workspace-id` | Fase 12 (pagina ufficiale «Authentication», platform.claude.com/docs/en/manage-claude/authentication, letta il 28/11/2026): la chiave va «as `Authorization: Bearer <key>`»; `x-api-key` è «legacy», ancora accettato ma non più usato. Per una chiave non legata a un workspace l'intestazione `anthropic-workspace-id` è obbligatoria (senza: 400 `invalid_request_error`): campo facoltativo «Workspace ID» in Impostazioni (ID dalla colonna ID della pagina Workspaces della Console; negli esempi ha la forma `wrkspc_…`). Il versioning elenca anche `2023-06-01`: se il server rifiuta la versione, l'app riprova una volta con quella. Provato solo con provider simulato: la prova con una chiave vera, con e senza workspace, è nella C4 |
| Ollama | nessuna | Servizio locale, senza chiave |

## Modelli e prezzi

Il catalogo dell'app (`providers/catalog.py`, prezzi in `pricing.toml` dalla Fase 9) riprende la sezione 7.1 di `project.md` (prezzi al 13/11/2026). Differenze trovate:

- **Confermati:** Haiku 5.5 ($0,10 / $0,50), Sonnet 5.5, Opus 5.5, GPT-6 Luna, GPT-6.1 Sol, Gemini 3.1 Flash-Lite, Gemini 3 Flash preview.
- **Gemini 2.5 Flash-Lite** ($0,10 / $0,40): confermato solo dal riassunto della pagina, da ricontrollare.
- **Gemini 3.5 Flash non esiste** sulle pagine di Google ed è escluso dal catalogo. Esistono Gemini 3.5 Flash-Lite ($0,30 / $2,50), 3.6 Flash e 3.8 Flash ($0,75 / $3,75 fino al 31/12/2026). Il sostituto è da decidere.
- **OpenAI** elenca come attuali GPT-6.2 Sol ($2 / $10) e GPT-6.1 Terra ($1 / $5).
- Le pagine `ai.google.dev/gemini-api/docs/*` reindirizzano ad `aistudio.google.com/docs/*`.
- **Gemini 3.1 Flash-Lite verrà spento** (verificato il 28/11/2026 sulla pagina ufficiale delle deprecazioni, <https://ai.google.dev/gemini-api/docs/deprecations>): «Shutdown date May 7, 2027», che Google indica come la data *più vicina possibile*; sostituto consigliato `gemini-3.5-flash-lite`. Non è e non deve diventare il modello predefinito (`catalog.RETIRING`, test `test_modello_in_spegnimento_mai_predefinito`); resta scegliibile fino ad allora. Il predefinito `gemini-2.5-flash-lite` non ha date di spegnimento annunciate («not deprecated … until further notice»). Prima di maggio 2027: toglierlo dal catalogo o sostituirlo con `gemini-3.5-flash-lite` (prezzi da verificare).

## Ollama

- **Indirizzo** (`backend/selecta/urls.py`): solo `http` o `https`. Niente credenziali, query, frammento o percorso, niente caratteri di controllo; la porta deve essere valida.
- **Indirizzo non locale:** va confermato esplicitamente (`allow_remote`), perché le anteprime viaggerebbero in rete. Senza conferma il server risponde `remote_not_confirmed` e non contatta nulla.
- **Indirizzo non valido in `config.toml`** (per esempio scritto a mano con credenziali): lo stato lo segnala con `url_invalid`, non lo restituisce mai e considera Ollama non configurato.
- **Prova:** `/api/tags` verifica che il modello esista, `/api/show` legge la capacità `vision`. Nessun reindirizzamento viene seguito, il timeout è di 5 s e il corpo della risposta non viene inoltrato.

## Errori

Tipi restituiti dagli endpoint (testi in `frontend/src/texts.ts`, sezione `errors`):

- `invalid_key`, `quota`, `rate_limited`, `forbidden`, `model_not_found`, `network`, `timeout`, `unreachable`, `unavailable`, `redirect`, `bad_request`, `bad_response`;
- controlli locali: `invalid_format`, `unknown_provider`, `invalid_model`, `no_key`, `invalid_url`, `remote_not_confirmed`, `ollama_not_configured`, `config_invalid`.

Il corpo d'errore del provider si legge solo per classificare l'errore e non esce mai: niente risposte, log o messaggi che lo contengano.
