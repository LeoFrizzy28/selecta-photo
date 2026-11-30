# Valutazione AI a lotti (Fase 7)

Come Selecta chiede all'AI di scegliere la foto migliore di ogni scena, e quali parametri si possono cambiare in `config.toml`. Codice: `backend/selecta/evaluation.py` (logica) ed `evaluation_api.py` (endpoint).

## Flusso

1. **Candidati.** Le foto analizzate (Fase 4) della sessione, scena per scena (gruppi della Fase 5), senza gli *scarti evidenti*.
2. **Cache.** Una foto che ha già un risultato valido con la stessa chiave non si rimanda.
3. **Lotti.** Le scene si impacchettano in lotti di `[analysis] batch_size` foto; un lotto oltre la soglia di token in input (`max_batch_tokens`) o con una risposta attesa oltre il limite di uscita (`batch × output_tokens_per_photo + 256` > 4096 token, `MAX_EVAL_TOKENS`) si spezza a metà. Con i valori predefiniti un lotto ha al massimo 38 foto.
4. **Richieste.** Al massimo `max_parallel` insieme; riprove con attesa progressiva per i 429; una sola riprova per un JSON non valido.
5. **Salvataggio.** Ogni lotto si salva in una sola transazione: risultati, richieste e contatori. Un'interruzione non lascia mai un lotto a metà. Se il salvataggio fallisce (database bloccato, disco pieno, sessione eliminata) la valutazione si ferma subito (`failed`, errore `internal`): i lotti in coda non partono, finiscono solo le richieste già in volo. Le richieste del lotto non salvato si registrano comunque in `ai_requests` (transazione separata), perché sono state inviate e pagate.
6. **Esito.** `done` se almeno una foto è stata valutata in questa esecuzione (o non c'era nulla da inviare); `failed` con errore `no_results` se nessuna foto nuova è stata valutata e qualcuna è in errore (429 persistenti, 5xx, risposte non valide): non è un successo, anche se nessun errore era fatale.

La valutazione parte solo dopo la stima («Cost estimate» → «Continue») e si ferma con «Stop».

## Endpoint

| Metodo e percorso | Scopo |
| --- | --- |
| `POST /api/sessions/{id}/evaluate/estimate` | Stima: foto, candidati, scarti, in cache, richieste, token, costo. Non contatta il provider |
| `POST /api/sessions/{id}/evaluate` | Avvia in background (202) |
| `GET /api/sessions/{id}/evaluate/progress` | `status` (idle, running, done, cancelled, failed, interrupted), `error`, contatori, `requests`, `tokens_in`, `tokens_out`, `cost` (solo l'ultima valutazione avviata), `session` (gli stessi contatori per tutta la sessione), `retry_in` |
| `POST /api/sessions/{id}/evaluate/cancel` | Interrompe: i lotti in volo finiscono e si salvano, gli altri non partono |

`POST /api/sessions/{id}/analyze` resta l'analisi locale della Fase 4. Tutti gli endpoint richiedono la stessa origine (403 altrimenti). Errori 4xx con `{"detail": {"error": "<tipo>"}}`: `session_not_found` (404), `import_not_finished`, `analysis_not_finished`, `no_analyzed_photos`, `no_key`, `provider_not_configured`, `evaluation_running` (stessa sessione), `evaluation_busy` (un'altra sessione), `evaluation_not_running` (409). Una sola valutazione alla volta in tutto il programma: così il limite di richieste parallele vale davvero verso il provider.

I risultati si leggono da `GET /api/sessions/{id}/photos` (campo `ai`: punteggio, motivazione, difetti, `best`, `cached`, `error`) e da `GET /api/sessions/{id}/groups` (campo `ai_pick`).

## Scarti evidenti e rigore

Il livello di rigore della sessione decide quali difetti della Fase 4 escludono una foto dall'invio. Dalla Fase 9 le soglie stanno in `[rigor]` di `config.toml`: tabella completa in `docs/rigore-e-profili.md`. Con i valori predefiniti:

| Rigore | Esclusi |
| --- | --- |
| Lenient | Nitidezza sotto 30 |
| Standard (predefinito) | Nitidezza sotto 50 e mosse (Motion blur) |
| Strict | Nitidezza sotto 80, mosse, bruciate (Clipped), ombre chiuse (Crushed) |

Un valore sconosciuto (per esempio `normal` delle sessioni create prima della Fase 3) vale *Standard*. I duplicati non si escludono: tocca all'AI scegliere tra scatti quasi identici. Una scena senza candidati non si invia.

## Cache

Chiave: (hash dell'anteprima inviata, provider, modello, versione del prompt).

- L'hash è lo SHA-256 dei byte JPEG inviati davvero, non del percorso: la stessa cartella importata in una sessione nuova riusa i risultati (copiati con `cached = 1`, zero token).
- La versione del prompt (Fase 9) è `PROMPT_VERSION:profilo:rigore:impronta del profilo` (`evaluation.prompt_key`): cambiare profilo, rigore o il file del profilo rifà le richieste. `PROMPT_VERSION` va cambiata ogni volta che si modifica il testo fisso del prompt o il formato della risposta, e rende vecchi tutti i risultati. Dettagli in `docs/rigore-e-profili.md`. Dalla Fase 10, con l'apprendimento attivo e almeno una correzione, la chiave ha in più `:L<impronta degli esempi>` (`docs/xmp-e-apprendimento.md`).
- Cambiare provider o modello fa nuove richieste; tornare al modello precedente riusa la sua cache.
- Le foto in errore non sono cache: al rilancio si rimandano.
- I risultati mostrati sono quelli della chiave dell'ultima valutazione avviata (`sessions.eval_provider`, `eval_model`, `eval_prompt`).

## Migliore del gruppo

`ai_pick` si calcola alla lettura sui gruppi *attuali* (anche dopo unione o divisione manuale): la foto del gruppo con il punteggio AI più alto; a parità vince quella indicata dall'AI come migliore della scena nel suo lotto, poi la prima in ordine di orario. `recommended_photo` (la più nitida, Fase 5) non cambia: le decisioni sono della Fase 8.

## Risposta del provider

Il prompt chiede solo JSON: per ogni foto `id`, `score` (1-10), `reason` (massimo 25 parole), `defects` (etichette brevi); per ogni scena la migliore. Le foto sono numerate 1…n: nel prompt non ci sono mai nomi di file, percorsi o nomi di cartelle.

Lettura tollerante:

- JSON anche dentro un blocco ```` ```json ```` o circondato da testo;
- foto in più ignorate; foto mancanti in errore `missing` (senza altre richieste);
- punteggi fuori da 1-10 riportati nell'intervallo; punteggi non numerici = foto mancante;
- motivazione tagliata a 25 parole (e 300 caratteri), difetti al massimo 5 da 40 caratteri;
- la «migliore» indicata deve appartenere a quella scena del lotto, altrimenti si ignora.

Se non c'è nemmeno una foto valida si riprova **una** volta; alla seconda risposta non valida le foto del lotto risultano in errore `invalid_json`.

Se il provider dichiara la risposta **tagliata** per il limite di token in uscita (`stop_reason: max_tokens` per Anthropic, `finish_reason: length` per OpenAI, `finishReason: MAX_TOKENS` per Gemini, `done_reason: length` per Ollama) la stessa richiesta non si ripete: il lotto si divide a metà e ogni metà si invia da sola (al massimo 2n-1 richieste per n foto). Una foto sola tagliata risulta in errore `truncated`. La richiesta tagliata è registrata in `ai_requests` con esito `truncated` e i suoi token.

## Errori del provider

| Tipo | Comportamento |
| --- | --- |
| `rate_limited` (429), `unavailable` (5xx, 529) | Pausa di *tutte* le richieste per `retry_base_seconds × 2^tentativo` (al massimo `retry_max_seconds`), fino a `max_retries` volte; poi le foto del lotto risultano in errore e si prosegue |
| `invalid_key`, `quota`, `forbidden`, `model_not_found`, `redirect`, `network`, `unreachable` | La valutazione si ferma (`failed`): gli altri lotti non partono, quelli già salvati restano |
| `timeout`, `bad_request`, `bad_response` | Le foto del lotto risultano in errore, gli altri lotti proseguono |

Le eccezioni impreviste del provider diventano `bad_response`: il loro messaggio non si registra mai (potrebbe contenere dati della richiesta). Un valore anomalo nella risposta (per esempio `"id": "²"` o un punteggio di centinaia di cifre) rende non valida solo quella foto; un errore imprevisto nella lettura della risposta vale come JSON non valido. Se la valutazione fallisce per un errore interno, nel log va solo il tipo dell'eccezione, mai il traceback (potrebbe contenere valori ricevuti dal provider). La chiave si registra nel filtro dei log prima di ogni richiesta.

## Token e costi

- Ogni richiesta inviata (anche la riprova di un JSON non valido o un 429) è una riga di `ai_requests` con i token **dichiarati dal provider** e il costo calcolato con i prezzi di `pricing.toml` (Fase 9, `docs/rigore-e-profili.md`). In `progress`, `requests`, `tokens_*` e `cost` sono la somma delle richieste dell'ultima valutazione avviata (si confrontano con la stima appena accettata); `session` è la somma per tutta la sessione, con tutte le valutazioni e tutti i modelli. Il confine è `sessions.eval_req_from`, l'ultimo id di `ai_requests` prima dell'avvio.
- In `ai_results` i token del lotto sono ripartiti tra le foto valutate (la somma coincide).
- Dalla Fase 9 la stima usa la taratura per provider e modello di `pricing.toml` e il testo vero del prompt (`docs/rigore-e-profili.md`, «Stima dei costi»). Con Ollama il costo è zero.
- Ordine di grandezza misurato (prova C4 della Fase 9, 22/11/2026, dati sintetici, sessioni di circa 33 foto di cui 24 candidate): circa 10-14 centesimi di dollaro per 1.000 foto della sessione con GPT-6 Luna e Claude Haiku 5.5, circa 2 dollari per 1.000 con Claude Sonnet 5.5. Contando solo le foto candidate inviate all'AI: circa 13-19 centesimi per 1.000 con Luna e Haiku, circa 3 dollari con Sonnet 5.5. Dipende da modello, profilo e lunghezza delle motivazioni.

## Parametri in `config.toml`

`[analysis] batch_size` (predefinito 10, consigliato 8-15): foto per richiesta. Si cambia anche nelle Impostazioni.

Sezione `[evaluation]`, aggiunta con i valori predefiniti ai file già esistenti:

| Chiave | Predefinito | Significato |
| --- | --- | --- |
| `max_batch_tokens` | 80000 | Token stimati in input oltre i quali un lotto si spezza a metà (sotto i 100.000 oltre cui Haiku 5.5 costa cinque volte tanto) |
| `max_parallel` | 2 | Richieste contemporanee (1-16) |
| `max_retries` | 4 | Nuovi tentativi dopo un 429 o un servizio sovraccarico (0-10) |
| `retry_base_seconds` | 2.0 | Attesa del primo tentativo; poi raddoppia |
| `retry_max_seconds` | 60.0 | Attesa massima tra due tentativi |
| `tokens_per_photo` | 1500 | Stima prudente dei token in input per un'anteprima, solo per spezzare i lotti (la stima del costo usa `pricing.toml`) |
| `prompt_tokens` | 600 | Stima dei token del testo del prompt, solo per spezzare i lotti |
| `output_tokens_per_photo` | 100 | Stima dei token di risposta per foto, solo per spezzare i lotti |

Un valore fuori intervallo rende `config.toml` non valido (errore chiaro all'avvio, come per le altre sezioni).

## Cosa va al provider

Solo le anteprime in cache (`cache/previews`, lato lungo 1024 px): mai gli originali. Se `thumb_size` è stato alzato oltre 1280 px, l'anteprima si riduce in memoria a 1024 px prima dell'invio. Nessuna scrittura nella cartella dell'utente.
