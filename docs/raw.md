# File RAW (Fase 11)

Selecta gestisce i RAW **senza svilupparli a piena risoluzione**: per vedere, analizzare e valutare una foto basta un'anteprima di circa 1024 px, che quasi tutte le fotocamere mettono già dentro il RAW. Codice: `backend/selecta/raw.py` (processo del server) e `backend/selecta/raw_child.py` (processo figlio).

## Formati

CR2, CR3 (Canon), NEF, NRW (Nikon), ARW, SRF, SR2 (Sony), RAF (Fujifilm), ORF (Olympus/OM System), RW2 (Panasonic), PEF (Pentax), DNG (Adobe, Leica, DJI, smartphone…). L'estensione si confronta senza distinzione tra maiuscole e minuscole (`foto.CR2`, `foto.cr2`, `foto.Cr2`). La scansione continua a ignorare `Selecta_selezione`, i file nascosti, i collegamenti simbolici e tutto ciò che non è un file regolare (FIFO, dispositivi).

## Dipendenza facoltativa: rawpy

```bash
pip install -e ".[raw]"        # oppure, da sviluppatore: pip install -e ".[dev,raw]"
```

**Perché rawpy.** È l'interfaccia Python di [LibRaw](https://www.libraw.org/), la libreria libera usata da molti programmi di sviluppo per leggere i RAW di quasi tutte le fotocamere. Un estrattore scritto da noi funzionerebbe solo per i formati basati su TIFF (CR2, NEF, ARW, DNG, PEF…) e non per CR3 (contenitore ISO/MP4) o RAF, e andrebbe seguito per ogni nuova fotocamera. Le wheel di rawpy includono LibRaw già compilata: nessun compilatore da installare.

**Versioni di Python** (rawpy 0.28.0, LibRaw 0.22, verificato il 25/11/2026 con `pip download --only-binary=:all:`): wheel disponibili per **3.12, 3.13 e 3.14** su Linux x86_64 (manylinux 2.28), Windows x86_64 e macOS arm64. In locale l'installazione e tutti i test sono stati provati su Python 3.14; la CI installa l'extra su Python 3.12 e fa girare i test dei RAW con LibRaw vero.

**macOS Intel (Fase 12, decisione dell'utente):** dalla 0.26 (gennaio 2026) rawpy non pubblica più wheel per macOS x86_64. Su quel solo sistema il lock e `pyproject.toml` usano **rawpy 0.25.1 (LibRaw 0.21.4)**, con un marker di piattaforma; altrove resta la 0.28.0 (LibRaw 0.22.2). Con LibRaw 0.21 alcune fotocamere uscite dopo la LibRaw 0.21 possono non essere lette (il file risulta «RAW unreadable»; i JPEG funzionano). I test dei RAW (66) passano anche con rawpy 0.25.1 (Linux, Python 3.12, 28/11/2026). Sul Mac Intel l'eseguibile usa Python 3.13.17, perché rawpy 0.25.1 non ha wheel per Python 3.14. Da rivalutare: il runner Intel di GitHub potrebbe essere ritirato; controllare la pagina ufficiale di runner-images prima di ogni release (`docs/distribuzione.md`).

**Senza rawpy** i RAW si elencano lo stesso ma risultano tra i file saltati con il motivo «RAW files need the optional RAW support. Install it with: pip install "selecta[raw]"…» (testo in `frontend/src/texts.ts`, codice `raw_unsupported`). I JPEG funzionano come prima, anche quelli che hanno un RAW con lo stesso nome (senza rawpy non si formano coppie). Dopo aver installato rawpy basta importare di nuovo la cartella: il JPEG importato da solo diventa il compagno del suo RAW (una foto per coppia).

**Import pigro.** Il server non importa mai rawpy: controlla solo che sia installato (`importlib.util.find_spec`). rawpy si importa nel processo figlio. Con «spawn» il figlio importa il pacchetto `selecta` e `selecta.raw_child` (libreria standard e Pillow); se il processo principale è uno script (test, `scripts/misura_raw.py`) il figlio reimporta anche quello, quindi carica anche i moduli dello script (per esempio `selecta.config`, `selecta.imaging`, `selecta.raw`). Avviato con `python -m selecta` il figlio non carica il server né i provider.

## Anteprima

1. **Anteprima incorporata** (`rawpy.extract_thumb()`), se il suo lato lungo è almeno `[raw] min_preview_px` (800 px). È l'immagine che la fotocamera ha già sviluppato: colori e correzioni dell'obiettivo come il JPEG della fotocamera, e costa pochi centesimi di secondo.
2. **Ripiego**: se l'anteprima incorporata manca, è troppo piccola o supera `max_preview_mb`, il figlio sviluppa il RAW a **metà risoluzione** (`postprocess(half_size=True)`: un pixel per ogni quadrato 2×2 del sensore, senza interpolazione), la riduce a 1024 px e la codifica in JPEG. Prima di svilupparla (`rawpy.imread` legge solo l'intestazione) controlla che l'immagine a metà risoluzione stia nel limite `max_preview_mb` e che la **memoria stimata di LibRaw** stia in `max_child_mb`: buffer grezzo intero `raw_width × raw_height × 2` byte (anche la parte fuori dall'area utile) più immagine di lavoro `iwidth × iheight × 8` byte. Un DNG che dichiara un sensore enorme con un'area attiva piccola si rifiuta così (`raw_too_large`) prima di allocare. **Mai sviluppo a piena risoluzione**: test `test_criterio_2_*`. Il ripiego non ha le correzioni dell'obiettivo né lo stile della fotocamera (inquadratura e colori possono differire un po' dall'anteprima incorporata).
3. Se lo sviluppo non riesce ma c'era un'anteprima piccola, si usa quella (meglio di niente).

Il JPEG ottenuto (incorporato o sviluppato) si apre con Pillow **in modalità draft** (decodifica già ridotta di 1/2, 1/4 o 1/8) e diventa l'anteprima in cache come per i JPEG (`imaging.preview_from`). I limiti di Pillow contro le immagini bomba (`Image.MAX_IMAGE_PIXELS`) restano attivi: Selecta non li cambia mai. L'orientamento del RAW (`sizes.flip` di LibRaw) si applica all'anteprima incorporata quando questa non ha un proprio orientamento EXIF.

**All'AI va solo l'anteprima in cache** (circa 1024 px), come per i JPEG: il RAW non si invia mai (test `test_nessun_raw_inviato_all_ai`).

## Isolamento: processo figlio

LibRaw è codice nativo (C++) che legge file binari complessi: un file danneggiato o costruito apposta potrebbe mandarlo in crash, in un ciclo infinito o fargli allocare molta memoria. Il processo figlio **isola il server da crash e blocchi ma non è una sandbox**: ha gli stessi privilegi del server (stesso utente, può leggere gli stessi file, compreso `config.toml`). Per questo:

- la lettura avviene in un **processo figlio** avviato con `multiprocessing` in modalità **«spawn»** (processo nuovo, non una copia del server), **un file alla volta** (lock);
- ogni richiesta ha un tempo massimo (`[raw] timeout_seconds`, 30 s): se il figlio non risponde viene terminato (`kill`); se muore (crash) se ne avvia uno nuovo al file successivo;
- in entrambi i casi la foto risulta **«Preview unavailable»** (`raw_preview_unavailable`) tra i file saltati, l'importazione continua con gli altri file e il server non risponde mai 500;
- **limiti propri del figlio**, impostati all'avvio prima di importare rawpy, che valgono anche se il server muore:
  - Linux: `prctl(PR_SET_PDEATHSIG, SIGKILL)`, il figlio muore con il server (anche se questo viene ucciso con SIGKILL o va in crash); subito dopo controlla che il padre sia ancora quello atteso. **su macOS e Windows non c'è** (Fase 12): su Windows il padre mette il figlio in un **Job Object** con «kill on job close», e il sistema lo termina quando il server muore anche se ucciso (`winjob.py`); su tutti i sistemi un **thread di guardia** del figlio aspetta la fine del padre sul «sentinel» di multiprocessing ed esce. Su macOS il thread di guardia è l'unico meccanismo: se LibRaw tiene il GIL dentro una chiamata nativa il thread aspetta la fine di quella chiamata, e un figlio che intanto consuma CPU si ferma per `RLIMIT_CPU`;
  - Linux e macOS: `RLIMIT_CPU` per ogni richiesta (tempo CPU già usato + 2 × `timeout_seconds`), `RLIMIT_CORE` a 0 (nessun file core); Linux: `RLIMIT_AS` = `[raw] max_child_mb` (su macOS il sistema non lo applica);
  - nel figlio numpy usa un solo thread OpenBLAS: con un thread per core lo spazio di indirizzi crescerebbe di circa 44 MB per core e supererebbe il limite sui PC con molti core;
  - Windows (Fase 12): niente `rlimit`; il Job Object applica `ProcessMemoryLimit` = `[raw] max_child_mb` (memoria *impegnata*, non spazio di indirizzi come `RLIMIT_AS`: oltre il limite le allocazioni falliscono e la foto risulta «too large»), `ActiveProcessLimit` = 1 (il figlio non avvia altri processi) e nessuna finestra d'errore. Nessun limite di CPU: resta il tempo massimo del padre. Se il Job Object non si crea (per esempio un job padre che non permette job annidati) si prosegue senza e il log lo dice;
  - all'avvio del primo figlio il server scrive nel log quali protezioni sono attive davvero, per esempio `RAW reader started (dies with server: guard thread; memory limit: NONE (RLIMIT_AS not enforced on macOS, ...))`: nessun sistema dichiara un limite che non applica. Dove un limite non è supportato il figlio prosegue senza, senza errori;
- **protocollo**: il padre invia una richiesta JSON (`send_bytes`); il figlio risponde con un'intestazione fissa (`raw_child.REPLY`: firma, esito, orientamento, tipo, lunghezza) seguita dai byte del JPEG. Il padre la legge con `recv_bytes(max_preview_mb + margine)`: una risposta più grande si rifiuta dall'intestazione senza leggerla. Mai pickle sui dati del figlio. Risposta troppo grande, malformata o di un tipo inatteso: il padre chiude la connessione, uccide il figlio, la foto risulta «Preview unavailable» e il file successivo avvia un figlio nuovo;
- le risposte contengono solo codici fissi, mai messaggi delle eccezioni né percorsi; **stdout e stderr del figlio vanno su `os.devnull`** (a livello di descrittore, con `dup2` su 1 e 2, e anche `sys.stdout`/`sys.stderr`; il canale con il server è una Pipe separata), perché LibRaw scrive da sé messaggi come `<percorso>: Unexpected end of file`: i log del server non contengono percorsi;
- prima di passare il file al figlio il server controlla che sia un file regolare (non un collegamento, non una FIFO), non vuoto (`raw_empty`), entro `max_file_mb` (`raw_too_large`) e che il percorso risolto stia **dentro la cartella della sessione** (come l'esportazione);
- **nessuna corsa tra controllo e apertura**: il figlio apre il RAW una volta sola partendo dalla cartella della sessione, componente per componente (`dir_fd`, `O_NOFOLLOW | O_NONBLOCK`: nessun collegamento seguito, neanche nelle cartelle intermedie, nessun blocco su una FIFO), controlla con `fstat` che sia lo stesso file regolare visto dal server (dispositivo e inode) e passa a LibRaw **quel descrittore** (`/proc/self/fd/N` su Linux, `/dev/fd/N` su macOS). `rawpy.imread` con un oggetto file non si usa: leggerebbe l'intero RAW in memoria. Su Windows (niente `dir_fd`) il file resta aperto durante la lettura e, senza `FILE_SHARE_DELETE`, non si può rinominare né sostituire; le cartelle intermedie si controllano solo con il percorso risolto del server. Limite residuo su tutti i sistemi: le cartelle *sopra* la cartella della sessione non sono protette (come nell'esportazione);
- un file che LibRaw non riconosce (troncato, estensione falsa, testo) è `raw_unreadable`;
- alla fine di ogni importazione il figlio si ferma. All'**arresto del server** (Ctrl+C) il figlio si ferma *prima* di aspettare il job in corso (`terminate`, poi `kill`): un figlio bloccato non fa più aspettare `timeout_seconds`; la foto in lettura si rifà alla ripresa dell'importazione.

Nota tecnica: con «spawn» il figlio reimporta il modulo principale del processo padre solo se è uno script; con `python -m selecta` e con i test non succede (`__main__.py` è comunque protetto da `if __name__ == "__main__"`). Gli eseguibili PyInstaller (Fase 12) chiamano `multiprocessing.freeze_support()` come prima istruzione (`packaging/selecta_entry.py` e `selecta.cli.main`): il figlio rilancia lo stesso eseguibile, che lo riconosce ed esegue solo il figlio. Il test di fumo della CI lo verifica su ogni sistema importando dei DNG con l'eseguibile.

## Metadati

Data di scatto, fotocamera, obiettivo, tempo, diaframma e ISO, in quest'ordine di fonti (i campi mancanti si completano con le fonti successive):

1. **EXIF dell'anteprima incorporata**, letto con lo stesso codice dei JPEG (`imaging.meta_from_exif`). Nota: LibRaw sostituisce l'EXIF dell'anteprima che estrae con il proprio (marca e modello normalizzati, per esempio «Nikon Z 6», data, ISO, tempo, diaframma; niente obiettivo).
2. **Ripiego: intestazione TIFF/EXIF del RAW** (CR2, NEF, ARW, DNG, PEF, ORF, RW2…), letta nel processo del server con il parser TIFF di Pillow (Python puro, nessun codice nativo), limitata ai primi 4 MB. Origine registrata come `raw_header` quando ne viene la data.
3. **Ripiego: data di modifica del file**, segnalata (`photos.meta_source = 'file_date'`): l'interfaccia mostra la data con un asterisco e la nota «Date from the file (no capture date in the metadata)».

Una data precedente al 1990 non è plausibile per un RAW e si scarta (LibRaw scrive la data 0, cioè il 1970, quando il RAW non ne ha una).

## Coppie RAW+JPEG

Un RAW e un JPEG con **lo stesso nome** (senza estensione e senza distinzione tra maiuscole e minuscole: `IMG_1.CR2` e `img_1.jpg`) **nella stessa cartella** sono **una sola foto**: il RAW è il file principale (`photos.path`), il JPEG è il compagno (`photos.companion_path`). Nella griglia compare una volta, con il segno «RAW+JPEG» (solo «RAW» per un RAW da solo).

**Anteprima e analisi locale dal JPEG compagno**, se c'è: è un'immagine già sviluppata dalla fotocamera, di solito più grande dell'anteprima incorporata, con l'EXIF completo, e non richiede il processo figlio (più veloce e più sicuro). Nitidezza, esposizione e raggruppamento valgono quindi su quello che la fotocamera ha prodotto. Se il JPEG compagno non si legge, si usa l'anteprima del RAW.

**Casi ambigui, mai uniti in silenzio.** Più RAW con lo stesso nome ed estensioni diverse nella stessa cartella (`DUP.CR2` e `DUP.DNG`), oppure più JPEG con lo stesso nome accanto a un RAW (`foto.jpg` e `foto.JPEG`): ogni file resta una foto separata e l'importazione lo segnala con un avviso («N RAW files were not paired», codice `raw_not_paired`; tabella `import_errors` con `kind = 'notice'`: gli avvisi non tolgono foto).

**Conteggi.** Una coppia è una foto ovunque: totale dell'importazione, stima da cartella in New Session, griglia, statistiche, elenco e CSV dei preferiti.

**JPEG in formato MPO.** Molti `.JPG` (droni DJI, alcune fotocamere) sono «MPO»: un JPEG con un secondo fotogramma. Dalla Fase 11 si accettano (si usa il primo fotogramma); prima venivano scartati come «Not a JPEG file», anche da soli.

## Esportazione e XMP

Vedi `docs/esportazione.md` («RAW e coppie RAW+JPEG») e `docs/xmp-e-apprendimento.md` («RAW»). In breve: si esporta il RAW e, per le coppie, anche il JPEG (opzione «RAW only»); l'XMP è sempre riferito al RAW (`foto.CR2.xmp` con `naming = "full"`), mai al JPEG compagno.

## config.toml

```toml
[raw]
max_file_mb = 1024      # un RAW più grande non si apre (raw_too_large)
max_preview_mb = 64     # anteprima incorporata e immagine a metà risoluzione, in MB
min_preview_px = 800    # anteprima incorporata più piccola (lato lungo) -> sviluppo half_size
timeout_seconds = 30    # tempo massimo per file nel processo figlio (CPU del figlio: il doppio)
max_child_mb = 2048     # memoria del figlio (RLIMIT_AS, Linux; 1536-16384) e stima di LibRaw
```

**Perché 2048 MB.** Misurato con LibRaw 0.22 su CR2 Canon EOS 77D e DNG DJI veri: il figlio parte da circa 340 MB di spazio di indirizzi (Python, Pillow, numpy, rawpy) e arriva a circa 545 MB con lo sviluppo half_size di un CR2 da 24 MP (12 thread OpenMP). Con 64 e 128 thread OpenMP (PC con molti core) il picco sale a circa 960 e 1470 MB. Un RAW da 100 MP richiede circa 1 GB secondo la stima di LibRaw. 2048 lascia margine a tutti questi casi e ferma comunque un file che chiede diversi GB. Il minimo accettato è **1536**: il controllore ha misurato 780–1260 MB di spazio di indirizzi del figlio (numpy e librerie) prima di leggere un file, e un limite più basso farebbe fallire anche i RAW validi. Massimo 16384. Su Windows (Fase 12) lo applica il Job Object come memoria impegnata; su macOS il sistema non applica `RLIMIT_AS` e resta solo la stima di LibRaw prima dello sviluppo.

Un superamento del limite nel figlio diventa `MemoryError` → `raw_too_large`, oppure la morte del figlio → «Preview unavailable»: in entrambi i casi l'importazione continua e il server non cade.

La sezione si aggiunge da sola ai `config.toml` esistenti.

## Database (schema 11)

- `photos.kind`: `'jpeg'` | `'raw'`; `photos.companion_path`: JPEG compagno (o NULL); `photos.meta_source`: `'exif'` | `'raw_header'` | `'file_date'`; `photos.preview_source`: `'jpeg'` | `'companion'` | `'embedded'` | `'developed'`.
- `import_errors.kind`: `'error'` (file saltato) | `'notice'` (avviso).
- Indice su `photos.file_hash`: un RAW già importato in un'altra sessione riusa anteprima e metadati senza aprire il figlio.

Le righe dei database precedenti diventano JPEG (`kind = 'jpeg'`).

## Tempi e prova con RAW veri (C4)

```bash
python scripts/misura_raw.py <cartella_di_RAW>                    # tempo medio e massimo
python scripts/misura_raw.py <cartella> --min-preview 5000        # forza il ripiego half_size
python scripts/misura_raw.py <cartella> --salva /tmp/anteprime    # anteprime da guardare
python scripts/misura_raw.py --sintetici 20                       # senza RAW veri
```

Lo script usa lo stesso codice dell'app (processo figlio compreso), apre i RAW solo in lettura e scrive le anteprime in una cartella temporanea. Il primo file include l'avvio del processo figlio.

**Prova manuale (C4)**: una cartella con RAW di almeno due marche (meglio se con qualche coppia RAW+JPEG e un CR3 o RAF), importata dall'interfaccia; controllare che le anteprime siano giuste (colori, orientamento verticale/orizzontale), che le coppie compaiano una volta con «RAW+JPEG», poi esportare (con e senza «RAW only») e scrivere gli XMP; aprire `foto.CR2.xmp` in darktable.
