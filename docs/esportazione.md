# Esportazione dei preferiti (Fase 8)

`POST /api/sessions/{id}/export` copia (o collega) le foto tenute nella sottocartella `Selecta_selezione` della cartella caricata. È l'unico punto in cui Selecta scrive nella cartella dell'utente (dalla Fase 10 anche i file XMP, vedi `docs/xmp-e-apprendimento.md`). Codice: `backend/selecta/export.py`.

## Quali foto

Una foto è tenuta se l'utente l'ha tenuta (`keep`) oppure, senza sua correzione, se è la scelta dell'AI del gruppo (senza valutazione AI: la foto consigliata dall'analisi locale). Una correzione `reject` la toglie. **«Your pick» sostituisce la scelta dell'AI**: se in un gruppo l'utente tiene almeno una foto, si tengono solo le foto tenute da lui (la scelta dell'AI resta solo se la conferma a mano). Un gruppo può avere più foto tenute (tutte scelte a mano). Un gruppo non rivisto esporta la scelta dell'AI. La regola è in `decisions.review_state` ed è la stessa per esportazione, statistiche ed elenco delle sessioni.

Le **decisioni** stanno nella tabella `decisions`: una riga per foto e origine. `source = 'user'` è la correzione dell'utente; `source = 'ai'` è un'istantanea di ciò che l'AI (o l'analisi locale) aveva scelto, salvata la prima volta che l'utente corregge quel gruppo. `group_id` è solo informativo: le decisioni seguono la foto e sopravvivono a unioni e divisioni. Finché esistono decisioni i gruppi non si ricalcolano da soli (regola della Fase 5).

## Richiesta

```json
{ "mode": "copy" | "hardlink", "structure": "single" | "scenes", "text_list": false, "csv": false, "raw_only": false }
```

I campi mancanti usano i valori di `[export]` in `config.toml`. Nessun percorso arriva dalla richiesta.

## Regole di sicurezza

- **Destinazione**: `<cartella della sessione dal database>/Selecta_selezione`. Se esiste ed è un collegamento simbolico (o una giunzione di Windows) → 409 `destination_is_symlink`. La cartella si apre con `O_NOFOLLOW` e ogni operazione usa quel descrittore (`dir_fd`): uno scambio dopo il controllo non porta fuori. Dove `dir_fd` non c'è (Windows) si usano i percorsi: la cartella resta aperta con un handle senza `FILE_SHARE_DELETE` (finché dura l'esportazione non si può rinominare, spostare né sostituire, nemmeno attraverso le cartelle che la contengono) e prima di ogni operazione si verifica che il percorso porti ancora alla stessa cartella (dispositivo, inode, percorso risolto, nessun collegamento o giunzione). Se è cambiata l'esportazione si ferma: 409 `destination_changed`, nulla scritto fuori (provato su Linux forzando questo ramo; su Windows vero non provato).
- **Sorgenti**: file regolari, non collegamenti simbolici; il percorso risolto deve stare dentro la cartella della sessione e fuori da `Selecta_selezione`; apertura in sola lettura con `O_NOFOLLOW` e `O_NONBLOCK` (una FIFO messa al posto della foto non blocca l'esportazione: viene rifiutata come `source_changed`) e verifica di identità (dispositivo e inode). Altrimenti il file è saltato e finisce in `rejected` con un motivo fisso (`source_is_symlink`, `source_outside_folder`, `source_missing`, ...).
- **Nomi**: solo il basename originale (nomi con separatori, caratteri di controllo come a capo e tabulazione, `.`/`..`, oltre 255 byte o con il prefisso dei temporanei sono rifiutati: `unsafe_name`). Nella struttura per scena le sottocartelle sono `scena-001`, `scena-002`, ... (prefisso in `[export] scene_folder_prefix`, solo lettere, cifre, `-`, `_`): mai testo dell'utente o dell'AI.
- **Nessuna sovrascrittura**: creazione esclusiva (`O_EXCL`, `os.link` che fallisce se il nome esiste), mai «controlla poi scrivi». Nome già presente: identico (dimensione e SHA-256) → saltato; diverso → `nome_1.jpg`, `nome_2.jpg`, ... (fino a `max_name_suffix`). Il rilancio non crea doppioni (anche il suffisso già scritto è riconosciuto come identico).
- **Copia atomica**: scrittura su un file temporaneo nella stessa cartella (`.selecta-tmp-…`), `fsync`, poi pubblicazione con `os.link` solo a copia finita. In caso di errore il temporaneo si rimuove: nessun file parziale con il nome definitivo. La copia conserva la data di modifica dell'originale. Solo se `os.link` dice che il file system non ha hard link (FAT/exFAT: `EPERM`, `EOPNOTSUPP`, `ENOSYS`; su Windows errori 1 e 50) la pubblicazione ripiega su controllo + `os.rename`, con una finestra di gara minima (vedi «Decisioni aperte»; su Windows `os.rename` non sovrascrive mai); qualsiasi altro errore fa fallire quel file (`write_failed`). Dopo un crash o uno spegnimento può restare un temporaneo `.selecta-tmp-<16 cifre esadecimali>`: l'esportazione successiva lo toglie (solo file regolari con quel nome esatto, in `Selecta_selezione` e nelle sottocartelle `scena-NNN`). Per questo c'è una sola esportazione alla volta per cartella, anche tra sessioni diverse.
- **Hard link**: `os.link(..., follow_symlinks=False)` agli originali; dopo il collegamento si verifica che il nome creato sia proprio quell'inode (altrimenti si rimuove e si rifiuta). Se il collegamento fallisce (altro disco, file system senza link, permessi) si ripiega sulla copia e la risposta ha `fallback_copy: true` e `fallback_copy_files: n`. Attenzione: un hard link è lo stesso file dell'originale con un altro nome; modificarlo sul posto cambia anche l'originale.

### Hard link: cosa sapere (Fase 12)

- Un hard link **non è una copia**: è lo stesso file con un secondo nome. Occupa zero spazio in più, ma se un programma lo modifica *sul posto* (alcuni editor di metadati, strumenti che riscrivono l'EXIF nello stesso file) cambia anche l'originale. Lightroom, darktable e gli altri editor non distruttivi non toccano il file (le modifiche vanno in un catalogo o in un XMP). In caso di dubbio usa la copia, che resta il metodo predefinito.
- Funziona solo sullo **stesso disco** e su file system che li supportano (ext4, btrfs, APFS, NTFS). Su **FAT32 ed exFAT** (schede di memoria, molte chiavette e dischi esterni) e verso un altro disco non esistono: Selecta ripiega sulla copia e lo dice (`fallback_copy`).
- Verifica della Fase 12 su file system veri (immagini da 64 MB montate con udisks su Fedora, kernel 7.3): con `--mode hardlink` sia **exFAT** sia **FAT32** rispondono `fallback_copy: true`, i file esportati sono identici agli originali (`cmp`), non restano temporanei `.selecta-tmp-…`, e una seconda esportazione riconosce il file già presente (`skipped_identical`) senza sovrascrivere. Stesso esito in Docker, dove `Selecta_selezione` è un montaggio a parte (altro dispositivo). Script per ripetere la prova: `scripts/prova_esportazione.py`. Resta da provare su una vera scheda SD o chiavetta e su Windows/macOS (C4).
- **Originali**: mai spostati, rinominati, aperti in scrittura né modificati (test con hash, mtime e dimensione prima e dopo).
- **Elenco e CSV** (`Selecta_preferiti.txt`, `Selecta_preferiti.csv`): scritti in `Selecta_selezione` con le stesse regole (identico → saltato, diverso → suffisso). Il CSV ha UTF-8 con BOM, citazione di virgole e virgolette e protezione dall'iniezione di formule: le celle che iniziano con `=`, `+`, `-`, `@` (anche nelle varianti a larghezza piena e dopo spazi iniziali), tab, CR o LF sono precedute da un apostrofo. Riportano il nome con cui il file sta davvero in `Selecta_selezione` (con il suffisso `_1`, se c'è; con la struttura per scena `scena-001/nome.jpg`), mai percorsi assoluti.
- **Concorrenza**: una sola esportazione alla volta per sessione e per cartella: 409 `export_running` se l'operazione in corso è della stessa sessione, 409 `folder_busy` se è di un'altra sessione sulla stessa cartella o su una cartella antenata o discendente (senza percorsi). L'eliminazione di una sessione la riserva fino al commit: un'esportazione che parte in quel momento riceve 409.

## RAW e coppie RAW+JPEG (Fase 11)

- Per una foto RAW si esporta (copia o hard link) il **RAW**, con le stesse regole di sicurezza di tutti gli altri file (nessuna sovrascrittura, suffisso `_1` in caso di conflitto, hard link con ripiego sulla copia, collegamenti simbolici rifiutati, originali mai modificati).
- Per una **coppia RAW+JPEG** si esporta anche il JPEG compagno, nella stessa cartella (anche con la struttura per scena). **Il RAW e il JPEG hanno sempre lo stesso nome** anche in `Selecta_selezione` (Lightroom e darktable riconoscono la coppia dal nome): in caso di conflitto su uno dei due si sceglie il primo suffisso `_n` libero per **entrambi** (`IMG_1_1.CR2` e `IMG_1_1.jpg`); un file già presente e identico conta come libero, quindi il rilancio non crea doppioni. Un compagno già esportato si riusa solo con lo stesso suffisso del RAW. Gli XMP delle copie seguono il nome finale del RAW (`IMG_1_1.CR2.xmp`). Opzione «RAW only» nella pagina Export (compare solo se tra le foto tenute ci sono coppie; predefinito: entrambi i file). Richiesta: `"raw_only": true`; anteprima: `GET …/export/preview?raw_only=true`.
- Il JPEG compagno ha gli stessi controlli: se è stato sostituito da un collegamento, è sparito o è fuori dalla cartella, si rifiuta (voce di `rejected` con `"companion": true`) e il RAW si esporta comunque.
- **Una foto per coppia**: `approved`, elenco TXT, CSV e statistiche contano la coppia una volta (nella lista compare il nome del RAW). La risposta ha in più `companions` (JPEG compagni esportati) e `raw_only`; l'anteprima `pairs` (foto tenute con un compagno) e `raw_only`. `files` e `written` contano i file.

Vedi `docs/raw.md`.

## Risposta

`ok`, `mode`, `structure`, `approved`, `written`, `linked`, `copied`, `skipped_identical`, `renamed`, `fallback_copy`, `fallback_copy_files`, `failed` (errori per file, `reason` fisso), `rejected`, `lists`. Un errore di scrittura su un file non ferma gli altri: va in `failed` e `ok` è `false`; rilanciare completa il lavoro. Senza foto tenute: 409 `nothing_to_export` e la cartella non viene creata.

`GET /api/sessions/{id}/export/preview?mode=...` dice quanti file, quanti byte, se la cartella esiste già e quanti file sono su un altro disco (hard link non possibile). Non scrive nulla.

## Apri cartella

`POST /api/sessions/{id}/export/open` non riceve percorsi: apre solo la `Selecta_selezione` della sessione (xdg-open / open / `os.startfile`, lanciati come lista di argomenti, mai con shell). Se il programma non c'è risponde `{"opened": false, "path": ...}` senza errore. 409 se la cartella manca o è un collegamento.

## Eliminazione della sessione

`DELETE /api/sessions/{id}` cancella righe del database (a cascata) e le anteprime in cache che nessun'altra sessione usa più; ogni file da cancellare deve stare in `<dati app>/cache/previews`, essere un file regolare e non un collegamento. Non apre mai la cartella dell'utente. 409 se importazione, analisi locale, valutazione AI o esportazione sono in corso.

## Statistiche

`GET /api/sessions/{id}/stats` (è anche il «JSON Report»): foto totali, tenute, scartate; scartate per motivo (ogni scartata ha un solo motivo, in quest'ordine: `user`, `blur` = sfocata o mossa, `clipped`, `duplicate`, `ai` = non scelta nel suo gruppo); richieste, token e spesa dalla tabella `ai_requests`; tempo = dalla creazione della sessione all'ultima attività registrata (importazione, fine dell'analisi o della valutazione, richiesta AI, correzione, esportazione). `ai.local` è vero se tutte le richieste sono andate a Ollama; senza richieste (valutazione tutta dalla cache) segue il provider della sessione. Il report contiene solo il nome della cartella, mai percorsi assoluti né chiavi.

## config.toml

```toml
[export]
mode = "copy"                # copy | hardlink (valore proposto dalla schermata Export)
structure = "single"         # single | scenes
scene_folder_prefix = "scena"
max_name_suffix = 1000
hash_chunk_kb = 1024
max_decisions_per_request = 5000
```
