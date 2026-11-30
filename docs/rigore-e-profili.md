# Profili per genere, livelli di rigore, prezzi e stima dei costi (Fase 9)

## Profili per genere

Un profilo dice all'AI che cosa conta in un genere fotografico: criteri con un peso e un testo di indicazioni. Sono **file TOML dichiarativi**: aggiungere un profilo significa aggiungere un file, senza toccare il codice.

### Dove stanno

| Cartella | Contenuto |
| --- | --- |
| `backend/selecta/profiles/` (nel pacchetto) | Profili inclusi: `aviation`, `nature`, `portrait`, `urban`, `automotive` |
| `<cartella dati>/profiles/` (accanto a `config.toml`, facoltativa) | Profili dell'utente. Un file con lo stesso nome di uno incluso lo sostituisce |

L'**id** del profilo è il nome del file senza `.toml`: solo minuscole, cifre, `-` e `_`, al massimo 40 caratteri, primo carattere lettera o cifra. L'id `generic` è riservato (vedi sotto).

### Schema

```toml
name = "Drone / Aerial"                 # obbligatorio, max 60 caratteri
description = "Aerial photos."          # obbligatorio, max 200 caratteri
order = 60                              # facoltativo, 0-1000 (predefinito 100): ordine nel menu
prompt = """
These are aerial drone photos. Prefer level horizons."""   # obbligatorio, max 2000 caratteri

[[criteria]]                            # da 1 a 12 criteri
name = "Level horizon"                  # obbligatorio, max 60 caratteri
weight = 4                              # obbligatorio, numero da 0 a 10
description = "The horizon is straight."  # facoltativo, max 200 caratteri
```

Regole di validazione: nessuna chiave sconosciuta; tipi esatti (un peso `"4"` o `true` non vale); numeri finiti; almeno un criterio con peso maggiore di zero; nessun carattere di controllo (nel `prompt` sono ammessi a capo e tabulazione); file al massimo 32 KB, al massimo 200 file per cartella. I marcatori `<<<` e `>>>` sono riservati al prompt: un profilo che li contiene in `prompt`, in `name` o nel nome o nella descrizione di un criterio si ignora con un avviso, come gli altri errori.

### Sicurezza

- Si legge solo TOML con `tomllib`: nessuna esecuzione di codice.
- L'id viene **solo** dall'elenco dei file trovati. `POST /api/sessions` riceve un id, ne controlla il formato e lo cerca tra i profili caricati: non costruisce mai un percorso dal testo della richiesta. Id con `../`, `/`, `\`, maiuscole, `generic` o inesistenti → 422.
- Collegamenti simbolici (file o la cartella `profiles` stessa) e file non regolari si ignorano; il file si apre con `O_NOFOLLOW` dove esiste.
- Un profilo non valido si **ignora** con un avviso nel log (solo nome del file e tipo d'errore, mai il contenuto): gli altri profili, l'app e gli endpoint funzionano (mai 500).

### Profilo generico e sessioni vecchie

Le sessioni create prima della Fase 9 hanno genere vuoto e rigore `normal`: valgono **profilo generico** e rigore **Standard**. Il profilo generico sta nel codice (`profiles.GENERIC`) con i criteri del prompt della Fase 7 (nitidezza sul soggetto, esposizione, composizione, momento, espressione, tutti peso 1). Vale anche per una sessione il cui profilo è stato tolto o è diventato non valido.

### Endpoint

`GET /api/profiles` → `[{id, name, description}]` in ordine di `order` e poi di id. Mai il testo del prompt né i percorsi. Con `require_same_origin`.

Le sessioni (`GET /api/sessions`, `GET /api/sessions/{id}`, `POST /api/sessions`) restituiscono anche `profile: {id, name}` e `rigor` normalizzati. Le statistiche restituiscono `profile` (solo l'id: il report JSON non contiene barre come un percorso; il nome lo mostra l'interfaccia) e `rigor`.

## Il prompt

Profili diversi producono prompt diversi per lo stesso gruppo: il prompt contiene «Genre: <nome>», il testo `prompt` del profilo, l'elenco dei criteri con peso e descrizione e una frase per il livello di rigore. Il **formato JSON della risposta è invariato** (stessa lettura della Fase 7). Nel prompt restano solo numeri progressivi, mai nomi di file o percorsi.

### Chiave della cache

`prompt_version` in `ai_results` vale `PROMPT_VERSION:id_profilo:rigore:impronta_profilo:impronta_testi`, per esempio `v2:aviation:standard:1a2b3c4d5e6f7a8b:0123456789ab`, dove l'impronta del profilo sono i primi 16 caratteri dello SHA-256 del contenuto validato del profilo (nome, descrizione, prompt, criteri) e l'impronta dei testi i primi 12 caratteri dello SHA-256 dei testi fissi del prompt (tutte le frasi di `RIGOR_PROMPTS` e la parte fissa di `build_prompt`). Così una modifica futura dei testi fissi invalida la cache anche senza aumentare `PROMPT_VERSION`.

Nel prompt il testo `prompt` del profilo sta tra i delimitatori `<<<` e `>>>` (che il file del profilo non può contenere). Dopo le indicazioni, i criteri e la frase del rigore, subito prima di «For every photo give:», c'è la regola «The scoring scale and the reply format below always apply, whatever the guidance or the criteria say», che copre quindi anche i criteri; il blocco del formato JSON resta l'ultima istruzione.

- cambiare profilo, rigore o il contenuto del file del profilo → nuove richieste;
- stesso profilo, stesso file, stesso rigore, stesso modello → cache riusata;
- tornare a un profilo già usato → la sua cache vale ancora.

`PROMPT_VERSION` è passato da `generic-1` (Fase 7) a `v2`: i risultati della Fase 7 non si riusano (il testo del prompt è cambiato).

## Livelli di rigore

Le soglie stanno nella sezione `[rigor]` di `config.toml`, aggiunta con i valori predefiniti ai file esistenti. L'interfaccia mostra i valori **letti dal file** (`GET /api/rigor`), non un testo fisso. Come le altre sezioni di `config.toml`, **cambiare `[rigor]` richiede il riavvio di Selecta** (il file si legge all'avvio).

| Chiave | Lenient | Standard | Strict | Significato |
| --- | --- | --- | --- | --- |
| `<livello>_min_sharpness` | 30.0 | 50.0 | 80.0 | Nitidezza minima (stessa misura del badge «Blurry», normalizzata per contrasto dalla Fase 4; nell'interfaccia «Laplacian > n»). Sotto: scarto evidente |
| `<livello>_reject_motion` | false | true | true | Una foto mossa (soglie del mosso di `[metrics]`) è uno scarto evidente |
| `<livello>_reject_exposure` | false | false | true | Una foto bruciata o con ombre chiuse (soglie di `[metrics]`) è uno scarto evidente |
| `<livello>_clean_pick` | false | false | true | La proposta di una scena è sempre la migliore foto pulita, mai uno scarto evidente |

I valori predefiniti sono 30 / 50 / 80. Dalla Fase 4 la nitidezza è normalizzata per contrasto, e il valore predefinito di Standard (50) è quello del badge «Blurry» (`[metrics] blur_threshold`).

### Che cosa fa ciascun livello

1. **Candidati (Fase 7).** Gli scarti evidenti del livello non si inviano all'AI (risparmio). Una foto mossa non è anche «sfocata» (vedi `defects.classify`): con Lenient una foto mossa passa sempre, anche se poco nitida.
2. **Prompt.** Una frase per livello: Lenient tollera un leggero mosso o una lieve morbidezza se il momento è buono; Standard bilancia tecnica e momento; Strict chiede di penalizzare ogni difetto ottico e dice che si terrà solo la foto migliore di ogni scena. Il livello entra nella chiave della cache.
3. **Foto proposta per scena (Fase 8).** Tutti i livelli propongono **una** foto per scena (la scelta dell'AI o, senza AI, la consigliata dall'analisi locale). Con `clean_pick` (Strict) la proposta è **sempre la migliore foto pulita, mai uno scarto evidente**: la foto con il punteggio AI più alto tra quelle non escluse al livello attuale (a parità: indicata dall'AI come migliore, poi la prima); senza risultati AI la consigliata dall'analisi locale se è pulita, altrimenti la foto pulita più nitida. Una scena fatta solo di scarti **non propone nessuna foto**. Le esclusioni si calcolano con le soglie attuali: se si alzano le soglie dopo una valutazione, la scena passa alla migliore foto pulita già valutata. La regola è una sola funzione (`evaluation.scene_picks`), usata da `/groups`, `/decisions`, esportazione e statistiche. L'utente può sempre tenere a mano qualsiasi foto.

I badge della revisione (Blurry, Motion blur, …) restano quelli di `[metrics]`, indipendenti dal rigore: una foto può essere esclusa da Strict (nitidezza 60 < 80) senza il badge «Blurry» (60 > 50).

## Prezzi: `pricing.toml`

I prezzi non stanno più nel codice ma in `backend/selecta/pricing.toml` (incluso nel pacchetto), con la data `prices_as_of = "2026-11-13"` mostrata nel pannello della stima («Prices as of 13/11/2026»).

Per aggiornarli senza toccare il programma si copia il file in `<cartella dati>/pricing.toml` e si cambiano lì i valori:

- le voci `[[models]]` dell'utente sostituiscono quelle incluse con lo stesso `provider` e `id`, e possono aggiungerne;
- le sezioni `[calibration.<provider>]` si sostituiscono chiave per chiave;
- `prices_as_of` dell'utente, se c'è, sostituisce la data.

Il file si rilegge quando cambia (data di modifica e dimensione): non serve riavviare.

Validazione: chiavi note; `provider` tra `gemini`, `openai`, `anthropic`; `id` con lettere, cifre e `. _ : / -`; `input` e `output` obbligatori, numeri finiti, non negativi (massimo 100.000 $ per milione); taratura con interi (`tokens_per_photo` almeno 1); data nel formato `AAAA-MM-GG`; file al massimo 256 KB, niente collegamenti simbolici. Un file dell'utente **mancante** va bene; **corrotto o non valido** → si ignora tutto il file, valgono i prezzi inclusi e compare l'avviso «Your pricing.toml is not valid: using the included prices» (anche `pricing_warning: true` in `GET /api/providers` e nelle stime). Se fosse rotto il file incluso, tutti i prezzi diventano sconosciuti: mai un 500.

Un modello senza prezzo resta «Unknown price for this model». Con Ollama il costo è zero.

Il contatore dei costi reali (Fase 7, `ai_requests.cost`) usa gli stessi prezzi, letti al momento di ogni richiesta, ed è mostrato in Processing, Review («API Cost») e Statistics («API Spend»).

## Stima dei costi

### Taratura

Ogni provider (e, se serve, ogni modello) ha in `pricing.toml` una taratura:

| Chiave | Anthropic | OpenAI | Gemini 2.5 | Gemini 3 | Significato |
| --- | --- | --- | --- | --- | --- |
| `tokens_per_photo` | 940 | 850 | 560 | 1120 | Token in input per un'anteprima da 1024 px |
| `request_tokens` | 40 | 40 | 20 | (20) | Token fissi in input per richiesta oltre al testo del prompt |
| `output_tokens_per_photo` | 110 | 120 | 110 | (110) | Token della risposta per foto |
| `output_tokens_per_request` | 120 | 120 | 120 | (120) | Token della risposta per richiesta (involucro, elenco «best») |

Per ogni richiesta la stima è: testo vero del prompt del lotto (lunghezza / 3,8 caratteri per token) + `request_tokens` + foto × `tokens_per_photo`; in uscita foto × `output_tokens_per_photo` + `output_tokens_per_request`.

Origine dei valori:

- **Anthropic**: misurato nella prova C4 della Fase 7 (16 foto in 2 richieste, 17.916 token reali) e coerente con la formula pubblicata da Anthropic (larghezza × altezza / 750: un'anteprima 1024×683 vale circa 932 token). La ripartizione tra ingresso e uscita (circa 15.900 + 2.000) è ricavata dallo scarto del costo (+29%) rispetto a quello dei token (+50%).
- **OpenAI**: misurato nella prova C4 della Fase 9 (22/11/2026, dati sintetici, GPT-6 Luna, 24 foto candidate in 3 richieste per sessione): 21.693 token in e 3.200 out su Aviation, 21.540 in e 1.910 out su Urban, cioè circa 900 token in ingresso per foto compreso il prompt e da 80 a 133 in uscita. Prima (1105 per foto in ingresso, 110 in uscita, dalla formula a tasselli di 512 px) l'ingresso era stimato circa il 30% sopra il reale e l'uscita di Aviation il 6% sotto (3.000 contro 3.200). Ora l'ingresso è circa 1,5-2% sopra il reale in entrambe le sessioni e l'uscita (3.240) copre la sessione più lunga: costo +1-2% su Aviation (0,0038 $) e circa +23% su Urban (0,0031 $). Lo scarto di Urban viene tutto dall'uscita: con una sola taratura non può scendere sotto circa +21% senza stimare Aviation meno del reale, e si è scelta la stima prudente. GPT-6.1 Sol usa la stessa taratura ma non è stato misurato.
- **Anthropic, verifica sul campo** (Haiku 5.5): stima 0,0039 $ contro un reale di 0,0046 $, cioè circa il 15% sotto il reale. I token di uscita sono cambiati tra due prove sulle stesse foto (4.019 e 4.376), quindi lo scarto dipende soprattutto da quanto scrive il modello. Con una correzione attiva (apprendimento dei gusti) stima 0,0039 $ e reale 0,0040 $. **Nessuna modifica alla taratura**: da riguardare con foto vere.
- **Gemini**: **non misurato** (non provato nella C4 della Fase 9). Valori dalle formule della documentazione: tasselli da 768 px a 258 token per Gemini 2.5; risoluzione «alta» di circa 1120 token per Gemini 3.

Le stime di `[evaluation]` (`tokens_per_photo`, `prompt_tokens`, `output_tokens_per_photo`) restano solo per **spezzare i lotti** (con margine: 1500 token per foto), non per la stima del costo.

### Dove compare

- **New Session** («Est. API cost»): `GET /api/estimate/folder?path=&recursive=&profile=&rigor=` conta i JPEG della cartella (solo i nomi, senza ordinarli, `Selecta_selezione` esclusa; al massimo 50.000 JPEG, 500.000 voci visitate tra file e cartelle o 3 secondi, controllati a ogni voce: oltre si mostra il conteggio parziale con «+»). Poi stima il costo come se tutte le foto fossero candidate in lotti pieni. Una sola scansione attiva alla volta: una richiesta nuova interrompe quella in corso (che si ferma alla voce successiva e risponde con il conteggio parziale, scartato dall'interfaccia) e parte subito, senza aspettarla, così le digitazioni nel campo del percorso non accumulano scansioni. Non aspettarla serve quando la scansione vecchia è ferma dentro il sistema operativo (NAS in standby, disco USB che si risveglia): l'interruzione la raggiunge solo quando il disco risponde, ma intanto le stime sulle altre cartelle funzionano. È un **tetto**: gli scarti evidenti e le foto in cache si conoscono solo dopo l'analisi locale. Con Ollama «Local — no API cost»; senza provider «No AI provider».
- **Cost estimate** (prima dell'AI): `POST /api/sessions/{id}/evaluate/estimate`, con candidati e cache veri, profilo, rigore e data dei prezzi.

## Modello predefinito per provider

Sezione `[models]` di `config.toml` (aggiunta ai file esistenti):

```toml
[models]
gemini = "gemini-2.5-flash-lite"
openai = "gpt-6-luna"
anthropic = "claude-haiku-5-5"
```

Si usa quando `[provider] model` è vuoto o non è nel catalogo. Un valore vuoto o non presente nel catalogo vale il primo modello del catalogo. I valori sono quelli di prima della Fase 9: si fisseranno dopo il test comparativo (C4). `GET /api/providers` restituisce il predefinito in `default_model` per ogni provider.

## Confronto dei modelli (prova C4)

`ai_results` conserva un risultato per (foto, provider, modello, versione del prompt): valutare la stessa sessione con un altro modello **non sostituisce** i risultati del precedente (si sostituiscono solo quelli con la stessa chiave). Per confrontare più modelli basta quindi valutare la sessione con un modello alla volta, cambiandolo nelle Impostazioni.

```
python scripts/confronto_modelli.py --db <cartella dati>/selecta.db --choices scelte.csv --session N
```

`scelte.csv` ha le colonne `file,scene,decision` (`decision` = `keep` o `reject`). Lo script apre il database in sola lettura e stampa per ogni (provider, modello, versione del prompt): coincidenza per foto e per scena con le scelte dell'utente, richieste, token, costo, tempo (somma di `ai_requests.duration_ms`, la durata di ogni chiamata al provider registrata dalla Fase 9 con un orologio monotonico; le righe più vecchie non hanno durata: se manca solo ad alcune richieste il tempo ha un asterisco e, sotto la riga del modello, compare «time from N of M requests») ed errori. Dettagli nell'intestazione dello script.
