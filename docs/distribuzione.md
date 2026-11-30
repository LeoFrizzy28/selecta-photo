# Distribuzione (Fase 12)

Come si installa Selecta e come si costruiscono i pacchetti: comando `selecta`, pacchetto PyPI
(`pipx`), immagine Docker ed eseguibili autonomi per Windows, macOS e Linux. Nome del prodotto
**Selecta**; pacchetto PyPI **`selecta-photo`** («selecta» è occupato); comando **`selecta`**;
licenza **MIT**.

## Versione unica

L'unica fonte è `version` in `pyproject.toml`. `selecta.__version__`, `/api/health`, il report
delle statistiche (e quindi l'interfaccia) e `selecta --version` la leggono dai metadati
installati con `importlib.metadata.version("selecta-photo")`. Lo spec di PyInstaller include i
metadati (`copy_metadata`), quindi la versione è giusta anche nell'eseguibile: il test di fumo
lo controlla. Per un rilascio: si cambia la versione in `pyproject.toml`, si reinstalla
(`pip install -e .`) e si crea il tag `v<versione>`. Il workflow si ferma se tag e
`pyproject.toml` non coincidono. Test: `test_versione_unica_da_pyproject`.

## Il comando `selecta`

```text
selecta [--port PORT] [--data-dir DIR] [--no-browser] [--keep-running] [--version]
selecta --check-connection [URL ...]
```

Senza argomenti (è ciò che succede con il **doppio clic** sull'eseguibile) fa tutto da solo:
avvia il server, apre il browser predefinito e si chiude quando la pagina si chiude. Tutte le
opzioni sono facoltative. Vedi «Avvio con doppio clic, chiusura automatica e Quit» qui sotto.

- Ascolta **solo su 127.0.0.1**. Non esiste un'opzione per altre interfacce (test
  `test_cli_nessuna_opzione_per_altre_interfacce`).
- Porta: quella di `config.toml` (8000 di serie). Se è occupata si provano le 19 successive,
  poi una porta scelta dal sistema. La porta scelta compare nel terminale. Con `--port` la porta
  è obbligatoria: se è occupata il comando esce con un messaggio chiaro. Il socket si apre una
  volta sola e si passa a uvicorn, quindi non c'è corsa tra il controllo della porta e l'ascolto.
  Su Windows si usa `SO_EXCLUSIVEADDRUSE`, così un altro programma non può prendere la stessa
  porta.
- `--data-dir`: cartella di `config.toml`, database e cache (equivale a `SELECTA_DATA_DIR`).
  Senza, si usa la cartella dati dell'utente di `platformdirs`:
  `~/.local/share/selecta` su Linux, `~/Library/Application Support/selecta` su macOS,
  `%LOCALAPPDATA%\selecta` su Windows. Mai accanto all'eseguibile.
- Il browser si apre quando il server è pronto; `--no-browser` (o `SELECTA_NO_BROWSER=1`, usata
  in CI) lo evita.
- `--keep-running`: niente chiusura automatica (si ferma con Quit o Ctrl+C).
- `--check-connection [URL ...]`: diagnosi della connessione HTTPS ai provider (o agli indirizzi
  dati) e uscita, senza avviare il server e senza inviare chiavi. Vedi «Connessione HTTPS ai
  provider» più sotto.
- `python -m selecta` è equivalente.

## Avvio con doppio clic, chiusura automatica e Quit

Obiettivo: su Windows, macOS e Linux l'utente non scrive nessun comando.

| Sistema | Cosa si apre con il doppio clic | Note |
| --- | --- | --- |
| Windows | `selecta.exe` | eseguibile **senza finestra console** (windowed) |
| macOS arm64 e Intel | `Selecta.app` | senza icona nel Dock (`LSUIElement`): non ha finestre né menu |
| Linux | `selecta.desktop` (accanto a `selecta`) | su GNOME la prima volta: tasto destro → **Consenti l'avvio** |

**Avvio.** Server su 127.0.0.1 (porta di `config.toml`, o la prima libera), poi il browser
predefinito sull'indirizzo giusto. Se il browser non si apre, l'indirizzo è in
`<cartella dati>/instance.json` e in `<cartella dati>/logs/selecta.log`.

**Apertura del browser** (`backend/selecta/browser.py`). Difetto trovato nella prova manuale
(Fedora KDE, Brave, archivio linux-x64): il server partiva ma il browser no, in silenzio. Causa,
riprodotta con l'archivio della CI: il bootloader di PyInstaller imposta `LD_LIBRARY_PATH` sulla
cartella `_internal`; `xdg-open` su KDE chiama `kde-open`, che eredita la variabile, carica
`libstdc++` e `libssl` di Ubuntu 22.04 incluse nell'archivio e si ferma con
«GLIBCXX_3.4.32 / CXXABI_1.3.15 / OPENSSL_3.5.0 not found» (`xdg-open` esce con codice 4).
Correzione:

- ogni programma esterno parte con l'**ambiente originale**: `LD_LIBRARY_PATH` (e
  `DYLD_LIBRARY_PATH`, `DYLD_FALLBACK_LIBRARY_PATH`, `LIBPATH`) torna al valore di
  `<VAR>_ORIG` o, se in origine non c'era, perde le cartelle dell'eseguibile (e sparisce se resta
  vuota); spariscono le variabili interne `_PYI_*` e `_MEIPASS2`. `LD_PRELOAD` il bootloader non
  la tocca e resta quella dell'utente;
- **strategie in ordine**, ciascuna con il codice di uscita controllato: Linux `xdg-open`,
  `gio open`, `kde-open`, `kde-open5`, `$BROWSER` (anche con `%s`), `webbrowser` di Python (il
  comando che sceglie parte comunque con l'ambiente ripulito); macOS `open`, `$BROWSER`,
  `webbrowser`; Windows `os.startfile`, `$BROWSER`, `webbrowser`. Un programma che dopo 10 s è
  ancora in esecuzione (un browser lanciato direttamente) si considera riuscito;
- ogni tentativo va nel log: `Browser: xdg-open failed (exit code 4: …)`,
  `Browser: gio open succeeded (exit code 0)`;
- se nessuna strategia riesce: `Could not open the browser: open http://127.0.0.1:<porta>/ by
  hand` nel log e una **notifica di sistema** con l'indirizzo (`notify-send` su Linux,
  `osascript` su macOS, finestra di messaggio su Windows), solo se lo strumento c'è. In quel caso
  l'attesa «nessuna pagina mai arrivata» passa da 5 a **15 minuti**: 5 bastano quando il browser
  si apre (la pagina arriva in pochi secondi), ma non per leggere la notifica e scrivere
  l'indirizzo a mano.

Il filtro dei percorsi del log non oscura più gli indirizzi `http://127.0.0.1:<porta>/` seguiti
da punteggiatura (prima «already running at [PATH] opening it»).

macOS e Windows: il bootloader di PyInstaller 6 non imposta variabili di librerie su macOS
(usa `@rpath`) e su Windows usa `SetDllDirectory`, non l'ambiente; la pulizia vale comunque per
tutte le strategie. Il test di fumo E (CI) lo prova con un finto `open` su macOS; su Windows
`os.startfile` non si può simulare e resta la prova manuale.

**Una sola istanza per utente** (`backend/selecta/instance.py`). Nella cartella dati,
`selecta.lock` è bloccato dal sistema operativo finché il server vive (`flock` su macOS e
Linux, `msvcrt.locking` su Windows) e `instance.json` contiene indirizzo, porta, PID e versione.
Un secondo avvio trova il blocco, aspetta fino a 60 s che l'istanza risponda su `/api/health`,
apre il browser su di essa ed esce senza avviare un secondo server. Dopo un arresto brusco
(crash, kill, spegnimento) il blocco sparisce con il processo: il file rimasto non conta e il
primo avvio successivo riscrive `instance.json`. `instance.json` accetta solo indirizzi
`http://127.0.0.1:<porta>/`: un file alterato non può far aprire altri siti.

**Chiusura automatica** (`backend/selecta/lifecycle.py`, `frontend/src/lifecycle.ts`):

| Valore | Scelta | Perché |
| --- | --- | --- |
| Battito della pagina | ogni **10 s** (`POST /api/app/heartbeat`) | basso costo; più una richiesta appena la pagina torna visibile |
| Saluto alla chiusura | `POST /api/app/bye` con `fetch(keepalive)` su `pagehide` | chiusura della scheda o del browser riconosciuta subito |
| Pagina senza battito considerata chiusa | **90 s** | Chrome raggruppa i timer delle schede nascoste da più di 5 minuti a un risveglio al minuto: con meno, una scheda solo nascosta spegnerebbe il server |
| Attesa senza pagine prima di chiudere | **20 s** | un ricaricamento o una navigazione riaprono la pagina in meno di un secondo |
| Nessuna pagina mai arrivata | **5 min** | il browser non si è aperto: il tempo di aprire a mano l'indirizzo |

Import, analisi, scene, valutazione AI ed esportazione **tengono acceso il server**: a lavoro
finito partono i 20 s di attesa, poi si chiude. Caso limite: se il browser termina senza
saluto (crash) la chiusura arriva dopo 90 + 20 s; se il sistema «congela» una scheda in secondo
piano a lungo, il server può chiudersi e la pagina, tornando visibile, mostra «Selecta is not
running» con il pulsante per ricaricare.

**Disattivare la chiusura automatica** (in ordine di precedenza): `selecta --keep-running`;
variabile `SELECTA_AUTO_QUIT=0` (o `=1` per attivarla); in `config.toml`
`[app] auto_quit = false` (di serie `true`). Le variabili `SELECTA_AUTO_QUIT_PAGE_TIMEOUT`,
`SELECTA_AUTO_QUIT_GRACE` e `SELECTA_AUTO_QUIT_FIRST_PAGE` (secondi, da 0,5 a 86400) cambiano i
tempi: servono ai test, che li riducono a pochi secondi.

**Quit Selecta** (in fondo alla barra laterale). Se non c'è nulla in corso il server si ferma
subito; se un import/analisi, una valutazione AI o un'esportazione sono attivi la pagina chiede
conferma («Still running: … Quitting now interrupts it.»). L'arresto ferma prima il processo
figlio dei RAW e il lavoro in corso, poi il server (arresto ordinato di uvicorn, al massimo
10 s); la pagina mostra «Selecta has stopped». Un import interrotto si riprende al prossimo avvio
come dopo ogni interruzione.

**Sicurezza dei comandi nuovi** (`require_page_of_this_server` in `security.py`). Battito,
saluto, stato e Quit accettano solo richieste che **dimostrano** di venire da una pagina di
questo server: `Sec-Fetch-Site: same-origin`, oppure (browser senza quell'intestazione) `Origin`
uguale all'indirizzo reale del server. Una richiesta senza `Origin` né `Sec-Fetch-Site` è
rifiutata (a differenza degli altri endpoint). Il corpo deve essere JSON: da un altro sito
`application/json` richiede un preflight CORS che il server non autorizza mai. Così un altro
sito non può chiudere Selecta né tenerlo acceso con battiti finti; l'Host manipolato è respinto
da `TrustedHostMiddleware`. Gli identificativi di pagina sono casuali, con formato controllato e
al massimo 64 in memoria. Test: `tests/test_fase12_avvio.py`.

**Log su file** (`backend/selecta/applog.py`): `<cartella dati>/logs/selecta.log`, a rotazione
(1 MB × 3). Contiene avvisi ed errori (anche di uvicorn) e i messaggi di Selecta (avvio,
indirizzo, arresto), mai le singole richieste HTTP. Mai chiavi (filtro dei segreti) e mai
percorsi: ogni parola con `/` o `\` e ogni testo tra virgolette che ne contiene diventa
`[PATH]`, traceback compresi; restano leggibili solo gli indirizzi `http://…` senza percorso.
Su Windows un errore di avvio (per esempio `config.toml` non valido) mostra anche una finestra di
messaggio, perché non c'è un terminale.

## Controllo dell'Origin (correzione di sicurezza)

Prima `security.py` confrontava l'`Origin` con la porta di `config.toml`. Con `--port`, con una
porta libera scelta all'avvio o dentro Docker rifiutava le richieste legittime, e accettava
l'Origin della porta di configurazione anche quando il server ascoltava su un'altra. Ora:

1. se c'è `Sec-Fetch-Site` decide solo quello (`same-origin` o `none`);
2. altrimenti l'`Origin` deve essere uguale a `http://<host>:<porta>` costruito dall'intestazione
   `Host`. Il nome è già validato da `TrustedHostMiddleware` (127.0.0.1 o localhost) e la porta
   dell'Host deve coincidere con quella **su cui il server ascolta davvero**: `scope["server"]`,
   presa dal socket della connessione;
3. senza nessuna delle due intestazioni la richiesta non viene da un browser (curl, script)
   e passa.

`testserver` non è più tra gli host ammessi: i test si presentano come il browser
(`http://127.0.0.1:8000`, `tests/conftest.py`). Test su un server vero e su una porta non
predefinita: `test_origin_sulla_porta_reale_non_predefinita`. I casi coperti sono porta giusta,
porta di config, altro sito, `null`, schema diverso, localhost contro 127.0.0.1, Host
manipolato (nome o porta), assenza di Origin e `Sec-Fetch-Site`.

## Lock file delle dipendenze

`requirements/` contiene quattro lock con versioni esatte e **hash SHA-256 di ogni wheel**:

| File | Contenuto | Usato da |
| --- | --- | --- |
| `runtime.txt` | dipendenze dell'app + extra `[raw]` | Docker |
| `dev.txt` | runtime + `[raw]` + `[dev]` (pytest, ruff, httpx2) | CI |
| `build.txt` | runtime + `[raw]` + PyInstaller, `build`, psutil (test di fumo) | eseguibili, pacchetto |
| `audit.txt` | pip-audit, in un ambiente separato | CI |

**Strumento: `uv pip compile --universal --generate-hashes`** (`scripts/aggiorna_lock.py`).
È l'unico strumento diffuso che risolve **una volta per tutte le piattaforme**, scrivendo i
marker d'ambiente: un solo `build.txt` serve ai runner Windows, macOS arm64, macOS Intel e Linux.
Le sue particolarità per piattaforma sono `rawpy==0.25.1` solo su macOS Intel, `pefile` e
`pywin32-ctypes` solo su Windows. pip-tools (`pip-compile`) risolve solo per il sistema su cui
gira e richiederebbe un lock per sistema. Poetry e PDM avrebbero un formato proprio e un
installatore in più. L'uscita di uv è un normale `requirements.txt` per pip: chi installa usa
`pip install --require-hashes -r ...` e non ha bisogno di uv. uv serve solo a chi aggiorna i
lock. Le versioni bloccate alla prima generazione sono quelle già provate in sviluppo (fastapi
0.163.1, starlette 1.10.0, uvicorn 0.54.0, pydantic 2.14.3, numpy 2.5.5, opencv-python-headless
5.0.0.93, Pillow 13.0.0, rawpy 0.28.0).

Nota sulla telemetria: fastapi 0.163 dipende da `opentelemetry-api`. È solo l'interfaccia: non
include né un SDK né un esportatore, non configura nulla e non invia dati. Nessuna telemetria.

**Audit:** `scripts/audit_lock.py` passa ogni lock a `pip-audit --disable-pip --require-hashes`.
pip-audit valuta i marker del sistema su cui gira e non accetta lo stesso pacchetto due volte,
quindi lo script toglie i marker e divide il lock in più file: così si controllano anche le
versioni usate solo su macOS Intel o Windows. Esito al 28/11/2026: nessuna vulnerabilità nota in
nessuno dei quattro lock.

```bash
pip install uv                                # fuori dal progetto, solo per aggiornare i lock
python scripts/aggiorna_lock.py               # mantiene le versioni attuali
python scripts/aggiorna_lock.py --upgrade-package fastapi
python scripts/audit_lock.py requirements/*.txt   # nell'ambiente di requirements/audit.txt
```

## Pacchetto Python e pipx

```bash
python scripts/build_frontend.py   # npm ci + build, copia in backend/selecta/web (non nel repo)
python -m build                    # dist/selecta_photo-<v>.tar.gz e -py3-none-any.whl
pipx install "dist/selecta_photo-<v>-py3-none-any.whl[raw]"
selecta
```

Wheel e sdist contengono il frontend già compilato (`selecta/web`), quindi chi installa non ha
bisogno di Node.js. `pipx` installa le dipendenze da PyPI con le versioni minime di
`pyproject.toml`: è il comportamento normale di un pacchetto, mentre il lock serve alle build
riproducibili. Extra:

- `[raw]`: supporto RAW (rawpy/LibRaw). Senza, i RAW risultano «non supportati» e i JPEG
  funzionano. Su macOS Intel installa rawpy 0.25.1 (vedi sotto).
- `[dev]`: test e lint.

Verificato in locale (28/11/2026): `pipx install` della wheel con `[raw]` in un ambiente pulito
con Python 3.12. `selecta --version`, `/api/health` con la versione giusta, pagina servita,
importazione delle 9 foto di esempio senza errori con `raw_supported: true`, ascolto solo su
`127.0.0.1`. La CI ripete la prova (job «Pacchetto»).

## Docker

```bash
docker build -t selecta .
mkdir -p "$HOME/.selecta-docker" "$HOME/Foto/uscita/Selecta_selezione"
docker run --rm --user "$(id -u):$(id -g)" \
  -p 127.0.0.1:8000:8000 \
  -v "$HOME/.selecta-docker:/data" \
  -v "$HOME/Foto/uscita:/photos:ro" \
  -v "$HOME/Foto/uscita/Selecta_selezione:/photos/Selecta_selezione" \
  selecta
```

Poi si apre `http://127.0.0.1:8000` e nell'app si sceglie la cartella `/photos`.

Nel container la **chiusura automatica è spenta** di serie: il browser non sta nel container e
il container si ferma con `docker stop`. Per attivarla: `-e SELECTA_AUTO_QUIT=1` (il container
si ferma quando l'ultima pagina si chiude; con `--rm` sparisce). Il pulsante Quit funziona
anche qui e ferma il container.

- **Tre fasi**: Node (build del frontend), Python (dipendenze dal lock `runtime.txt` con hash,
  poi il pacchetto), immagine finale `python:3.14.10-slim-bookworm` con solo il venv (circa
  420 MB). Immagini base fissate per digest dell'indice multi-architettura.
- **Utente non root** (uid 10001). Con `--user "$(id -u):$(id -g)"`, che consigliamo, il
  container scrive come l'utente del computer: la cartella dati e `Selecta_selezione` devono
  essere cartelle sue. Con podman rootless serve anche `--userns=keep-id`.
- **Foto in sola lettura** (`:ro`), **export scrivibile**: `Selecta_selezione` è un montaggio a
  parte dentro quello delle foto. Va creata prima (`mkdir -p`), perché nel montaggio in sola
  lettura Docker non può creare il punto di montaggio. Si monta una cartella di scatti alla
  volta. Con questa configurazione gli **XMP** accanto agli originali non si possono scrivere:
  serve montare le foto senza `:ro`.
- **Rete**: dentro il container il server ascolta su `0.0.0.0` (lo avvia uvicorn direttamente,
  il comando `selecta` non lo permette), perché la rete del container è isolata. La porta va
  pubblicata **sempre** come `127.0.0.1:PORTA:PORTA`.
- **Porta diversa**: `-e SELECTA_PORT=9000 -p 127.0.0.1:9000:9000`, cioè lo stesso numero dentro
  e fuori. Il controllo Origin confronta la porta del browser con quella su cui il server
  ascolta. I browser attuali mandano `Sec-Fetch-Site` e funzionano anche con porte diverse, ma
  un client che manda solo `Origin` verrebbe rifiutato.
- Nessun segreto nell'immagine: `.dockerignore` esclude `config.toml`, `.env`, `*.db`, `.git`.
  La CI controlla che nell'immagine non ci siano `config.toml` né database. La chiave sta solo
  nel `config.toml` del volume dati.

**Rischio se pubblicata diversamente.** Con `-p 8000:8000`, cioè senza `127.0.0.1:`, Docker apre
la porta su **tutte le interfacce** del computer e spesso **scavalca il firewall**: Docker su
Linux inserisce regole iptables proprie, che ufw/firewalld non vedono. Chiunque sulla stessa rete
(Wi-Fi di casa, ufficio, hotel) potrebbe allora:

- sfogliare le cartelle montate;
- leggere le anteprime delle foto;
- avviare valutazioni AI a spese della chiave salvata;
- cambiare le impostazioni.

Il controllo dell'Host blocca solo i nomi diversi da 127.0.0.1 e localhost, non un accesso
diretto via IP con un Host falsificato. Selecta non ha autenticazione perché è pensata per un
solo utente in locale. Non usare `--network host` e non pubblicare la porta dietro un reverse
proxy esposto.

Verificato in locale con podman 5 (28/11/2026), con foto in sola lettura e `Selecta_selezione`
scrivibile:

- importazione di JPEG e DNG;
- esportazione `hardlink` con ripiego sulla copia (`fallback_copy: true`: altro dispositivo);
- porta pubblicata solo su `127.0.0.1`;
- Origin corretto 200, altro sito 403, senza Origin 200;
- con porte diverse dentro e fuori, Origin senza `Sec-Fetch-Site` 403, come previsto;
- utente del container uguale a quello del computer.

## Eseguibili autonomi (PyInstaller)

Non richiedono Python. Si costruiscono con `.github/workflows/release.yml`, su tag `v*` (con la
Release) oppure a mano o quando cambia il packaging (solo artefatti).

**Prove manuali senza tag** (`workflow_dispatch`): Actions → «Eseguibili e Release» → **Run
workflow** sul ramo. Costruisce e prova i quattro eseguibili e il pacchetto Python e li lascia
come artefatti del run (14 giorni); **non** crea la Release e **non** pubblica su TestPyPI/PyPI,
nemmeno se il run manuale parte da un tag (i job hanno `github.event_name == 'push'`). Così i
test manuali non consumano tag di prova.

Contenuto degli archivi per l'avvio con doppio clic: Windows `selecta.exe` (senza console) con
`_internal`; macOS **solo `Selecta.app`** con `LICENSE.txt` e `THIRD_PARTY_LICENSES.txt` accanto
(fuori dal pacchetto); Linux `selecta`, `_internal`, `selecta.desktop` (eseguibile),
`selecta.svg` e `selecta.png`. Gli archivi tar conservano permessi e collegamenti simbolici;
`prepare_release.py` si ferma se manca uno di questi file (compresa l'icona del `.app`) o se
l'eseguibile del `.app`, `selecta` o `selecta.desktop` hanno perso il permesso di esecuzione.

**Icone** (`packaging/icons/`). Sorgente: `selecta.svg`, copia esatta del logo ufficiale
`logo-dark.svg` fornito dall'utente (S bianca su quadrato nero, vettoriale 1254×1254). Le
dimensioni si rasterizzano dal vettore con `scripts/genera_icone.py` (strumento di sola build:
ImageMagick + Pillow, già dipendenza), e i file generati sono nel repository, così la CI non
dipende da ImageMagick:

| File | Uso | Dimensioni |
| --- | --- | --- |
| `selecta.ico` | icona di `selecta.exe` (opzione `icon` dello spec) | 16, 24, 32, 48, 64, 128, 256 px |
| `selecta.icns` | icona di `Selecta.app` (`CFBundleIconFile`) | 16–1024 px |
| `selecta.svg`, `selecta.png` | Linux, accanto a `selecta.desktop` | vettoriale; 256 px |

Linux: in un `.desktop` fuori da un tema, `Icon=` vuole un percorso assoluto, sconosciuto prima
dell'estrazione. Il `.desktop` usa quindi il nome `io.github.leofrizzy28.selecta` e l'eseguibile,
a ogni avvio, copia `selecta.svg` e `selecta.png` nel tema dell'utente
(`$XDG_DATA_HOME/icons/hicolor/{scalable,256x256}/apps/`, di solito `~/.local/share/icons`),
solo se mancano o sono diversi (`backend/selecta/desktop_icon.py`). Prima del primo avvio il
gestore di file mostra l'icona generica; dal primo avvio in poi, il logo. Nessun comando.
Il test di fumo controlla l'icona incorporata in `selecta.exe` (ogni immagine del `.ico`),
quella del `.app` (uguale a `selecta.icns`) e, su Linux, i file accanto all'eseguibile e la
copia nel tema; lo SHA-256 del logo è nel report di build (`icon_sha256`). PyInstaller non fa
cross-compilazione: ogni sistema si costruisce sul proprio runner. I dati dichiarati per ogni
eseguibile (runner, Python, macOS minimo, glibc) stanno in un solo file,
**`packaging/targets.py`**; il test di fumo controlla che i valori reali del bundle coincidano e un
test controlla che il workflow usi gli stessi runner e Python.

| File | Runner | Requisiti | Python incluso | rawpy / LibRaw |
| --- | --- | --- | --- | --- |
| `selecta-<v>-windows-x64.zip` | `windows-2025` | Windows 10/11 64 bit | 3.14.10 | 0.28.0 / 0.22.2 |
| `selecta-<v>-macos-arm64.tar.gz` | `macos-15` | **macOS 15+** (Apple Silicon) | 3.14.10 | 0.28.0 / 0.22.2 |
| `selecta-<v>-macos-x86_64.tar.gz` | `macos-15-intel` | **macOS 14+** (Intel) | **3.13.17** | **0.25.1 / 0.21.4** |
| `selecta-<v>-linux-x64.tar.gz` | `ubuntu-22.04` | **glibc 2.35+** (Ubuntu 22.04+, Debian 12+, Fedora 36+) | 3.14.10 | 0.28.0 / 0.22.2 |

**Python: stessa patch, 3.14.10.** `setup-python` riceve la patch esatta (`check-latest: false`).
Python 3.12 e 3.13 sono in fase «solo sicurezza»: le patch nuove escono solo come sorgente e
setup-python ha build Windows e macOS di 3.12 solo fino a 3.12.10 e di 3.13 fino a 3.13.17 (al
28/11/2026, manifest di actions/python-versions). Con 3.12 gli eseguibili avrebbero avuto patch
diverse (3.12.10 su Windows/macOS, 3.12.16 su Linux). 3.14.10 ha build per tutti i sistemi ed è
in manutenzione completa fino a ottobre 2027 (scelta dell'utente). **Eccezione dichiarata:**
macOS Intel usa **3.13.17**, perché rawpy 0.25.1 (l'unica con wheel macOS x86_64) non ha wheel
per Python 3.14. Il pacchetto continua a supportare Python 3.12+; la CI esegue tutta la suite su
3.12 e su 3.14.10, e anche l'immagine Docker usa 3.14.10. La versione di Python di ogni binario
compare in `selecta --version` («selecta 1.0.0rc1 (Python 3.14.10)»), nel report di build del
workflow (riepilogo del job e `build-<sistema>.json`) e nelle note di rilascio; il test di fumo
la confronta con quella dichiarata e le note di rilascio si fermano se i tre sistemi principali
non coincidono.

**macOS minimo: 15 su Apple Silicon, 14 su Intel.** Su Intel lo impongono numpy 2.5.5 e
opencv-python-headless 5.0.0.93 (`macosx_14_0_x86_64`). Su Apple Silicon il secondo giro di
correzione ha trovato che la wheel arm64 di **opencv-python-headless 5.0.0.93** (e anche 4.13 e
4.14) incorpora 99 librerie di un FFmpeg di Homebrew, tra cui **x264, x265, libpostproc,
rubberband e vidstab, tutte GPL**: l'eseguibile arm64 sarebbe diventato un'opera GPL. L'unica
wheel arm64 senza librerie GPL è la **5.1.0.95** (16 librerie), che richiede macOS 15. Scelta
dell'utente: OpenCV 5.1.0.95 **solo su macOS arm64** (marker nel lock), 5.0.0.93 altrove, e
quindi **macOS 15 (Sequoia)** come minimo per arm64. Le metriche dell'analisi locale con le due
versioni coincidono: `scripts/confronta_metriche_opencv.py` le confronta sulle foto di esempio
con tolleranze dichiarate (nitidezza ±2%, mosso e accordo ±0,02, luminosità ed esposizione
±0,002, hash percettivo ≤ 2 bit, classificazione identica). In locale su Linux: valori identici
su tutte e 9 le foto; la CI ripete il confronto su macOS arm64 (job «metriche-opencv»). Per
ottenere macOS 13 bisognerebbe forzare wheel diverse dal lock per una versione di macOS che Apple
non aggiorna più. Il test di fumo legge i comandi di caricamento Mach-O (`LC_BUILD_VERSION` /
`LC_VERSION_MIN_MACOSX`) di ogni libreria del bundle (`packaging/binaries.py`, solo la parte
dell'architettura giusta nei binari «fat») e fallisce se il massimo non è esattamente quello
dichiarato. Il README dice ancora «macOS 13» per arm64: va corretto nella sessione di
documentazione.

**Formato: cartella («onedir»), non file singolo.** Ogni archivio contiene una cartella con
`selecta` (`selecta.exe`), `_internal/`, `LICENSE.txt` e `THIRD_PARTY_LICENSES.txt`. Il file
singolo («onefile») a ogni avvio estrae circa 260 MB in una cartella temporanea (lento,
soprattutto su Windows con l'antivirus) e crea due processi (bootloader e Python): se il
bootloader viene ucciso, Python e il processo figlio dei RAW possono restare vivi. La cartella è
un solo processo e parte subito; in più LibRaw resta un file separato, sostituibile come chiede la
LGPL. Per passare al file singolo basta cambiare lo spec.

**Linux: tar.gz, non AppImage.** L'AppImage richiede FUSE 2 (`libfuse2`), che Ubuntu 22.04 e
successive non installano più di serie: per molti utenti non partirebbe. È pensata per app
grafiche con integrazione nel desktop, mentre Selecta è un server da terminale con interfaccia
nel browser. Il tar.gz si estrae e si avvia ovunque ci sia la glibc richiesta.

**glibc minima.** La glibc di un eseguibile Linux dipende dal sistema su cui si costruisce: in
locale, su Fedora con kernel 7.3, la stessa build richiedeva glibc 2.38 per la `libstdc++`
inclusa. Si costruisce quindi sul runner più vecchio disponibile, `ubuntu-22.04` (glibc 2.35), e
il test di fumo controlla che il massimo tra i file inclusi sia esattamente 2.35
(`packaging/binaries.py`). Le wheel richiedono al massimo glibc 2.28 (manylinux_2_28). Verificato
in locale anche con una build in un container `ubuntu:22.04` e Python 3.14.10: glibc 2.35.

`ubuntu-22.04` è deprecato dal 17/09/2026 e non sarà più supportato dal 17/04/2027 (brownout da
marzo 2027). Prima di allora va costruito in un container `ubuntu:22.04` (per esempio con il
Python gestito da uv, come nella prova locale). Con `ubuntu-24.04` la glibc minima salirebbe a
2.39. Vedi «Decisioni aperte» nel piano.

**macOS Intel.** Il runner `macos-15-intel` è oggi l'unico runner Intel standard usato; il README
di runner-images elenca anche `macos-26-intel`. **Da rivalutare: il runner Intel potrebbe essere
ritirato, controllare la pagina ufficiale di GitHub runner-images
(<https://github.com/actions/runner-images>) prima di ogni release.** rawpy non pubblica wheel
x86_64 dalla 0.26 (gennaio 2026): per scelta dell'utente su macOS Intel si usa **rawpy 0.25.1
(LibRaw 0.21.4)**, bloccata con un marker di piattaforma, e quindi Python 3.13.17. Conseguenza: i
RAW di fotocamere più recenti di LibRaw 0.21 possono non essere letti; i JPEG funzionano.
universal2 non risolverebbe, perché manca proprio la parte x86_64 di rawpy. Alternative quando
il runner o Python 3.13 non bastano più: solo arm64, oppure rawpy compilata dal sorgente.

**Dati utente fuori dalla cartella dell'eseguibile.** Configurazione, database e cache stanno
nella cartella di `platformdirs` (vedi sopra). Il test di fumo calcola l'hash di ogni file della
cartella prima e dopo due avvii completi: non deve cambiare nulla.

### Licenze di terze parti

Ogni archivio contiene `THIRD_PARTY_LICENSES.txt`, generato dopo PyInstaller con
`packaging/third_party_licenses.py --bundle dist/selecta` a partire da **ciò che c'è davvero
nel bundle**, separatamente su ogni sistema:

- ogni file nativo (`.so`, `.dylib`, `.dll`, `.pyd`, il binario `Python` di macOS, l'eseguibile)
  viene attribuito a un componente: un pacchetto Python (file dentro `numpy/`, `cv2/.dylibs/`,
  `pillow.libs/`… o copie con lo stesso nome nella radice di `_internal`), CPython (libpython,
  `lib-dynload`, moduli `.pyd` della libreria standard), il bootloader di PyInstaller oppure una
  **libreria copiata dal sistema o dall'installazione di Python**: OpenSSL 3, SQLite, zlib,
  bzip2, xz, libffi, libuuid, zstd, runtime GCC (libstdc++, libgcc_s), runtime Microsoft
  (VC++ e UCRT) — `SYSTEM_COMPONENTS`, con i testi ufficiali in `packaging/licenses/` (fonti e
  SHA-256 in `packaging/licenses/FONTI.md`);
- **se un file non si può attribuire la build si ferma**; in fondo al file c'è l'inventario
  «file → componente», e il test di fumo controlla che ogni file nativo del bundle ci sia;
- per CPython ci sono la sua `LICENSE.txt` e `Doc/license.rst` della versione esatta (3.14.10 e
  3.13.17), con le licenze del software compilato dentro Python (expat, libmpdec, HACL*…);
- i pacchetti Python puri (nell'archivio PYZ) sono quelli del lock di runtime installati
  nell'ambiente di build, con i file di licenza delle loro wheel (numpy, Pillow e
  opencv-python-headless descrivono lì le librerie native che incorporano: OpenBLAS, libjpeg,
  FFmpeg…; per rawpy le native senza file proprio sono elencate a parte).

Uscita ordinata e senza date: stesso bundle, stesso file (test
`test_licenze_di_terze_parti_dal_bundle_e_riproducibili`). La classificazione è stata provata
sugli elenchi dei quattro bundle reali del run 46173757255: gli unici file non attribuibili erano
`libreadline`/`libtinfo`/`libncurses` e `psutil`, che ora sono esclusi.

**Esclusi dal bundle** (`packaging/selecta.spec`): il modulo `readline` (`libreadline.so.8` è
**GPL-3**; si porta dietro `libtinfo`/`libncurses`), `curses` e `psutil` (lo trascinava
`numpy.testing`, Selecta non lo usa). Verificato nella build locale in `ubuntu:22.04`: nessun
file `readline`, `tinfo` o `psutil` nel bundle, nessuna libreria che vi si colleghi (`ldd`),
l'app parte e passa il test di fumo. **Scansione GPL** (`packaging/binaries.py`,
`GPL_LIBRARIES`): il test di fumo di ogni eseguibile fallisce se nel bundle c'è una libreria GPL
nota (x264, x265, libpostproc, rubberband, vidstab, xvid, fdk-aac, fftw, readline, libbluray…).

**LibRaw** (verificato sul file `COPYRIGHT` ufficiale): doppia licenza **LGPL 2.1 oppure CDDL
1.0**, a scelta di chi la distribuisce. Selecta, come rawpy, la distribuisce con la **LGPL 2.1**.
Quando la libreria compilata è inclusa in un binario la LGPL 2.1 (§4 e §6) chiede:

1. testo della licenza e note di copyright: in `THIRD_PARTY_LICENSES.txt` (testo LGPL dalla wheel
   di rawpy, `LICENSE.LibRaw`, e le note di `COPYRIGHT`: dcraw, DCB/FBDD, X3F, DNG SDK);
2. che l'utente possa sostituire la libreria: in «onedir» LibRaw è un file separato
   (`libraw_r.*` in `_internal`); il resto di Selecta è MIT e si può modificare liberamente;
3. il **sorgente corrispondente**, allegato oppure offerto «dallo stesso posto» da cui si scarica
   il binario: il job Release scarica l'archivio di LibRaw **al commit esatto** del sottomodulo
   `external/LibRaw` di rawpy (0.28.0 → `b93f6e45…`, LibRaw 0.22.2; 0.25.1 → `9646d776…`,
   LibRaw 0.21.4), ne verifica lo SHA-256 (`LIBRAW_SOURCES`) e lo allega alla Release
   (`libraw-<versione>-source-<commit>.tar.gz`, anche in `SHA256SUMS`).

Le wheel di rawpy 0.28.0 e 0.25.1 **non** includono i «demosaic pack» GPL di LibRaw
(`rawpy.flags`): lo script si ferma se un giorno li includessero. Altre librerie LGPL incluse
attraverso le wheel: FFmpeg in opencv-python-headless (licenze nel suo `LICENSE-3RD-PARTY.txt`,
riportato nel file). **OpenCV usato solo per le immagini**: le wheel Linux di
opencv-python-headless 5.0.0.93 incorporano anche OpenSSL 1.1.1k (fuori supporto), che pip-audit
non vede. Selecta usa solo decodifica in memoria e filtri (`imdecode`, `resize`, `GaussianBlur`,
`Laplacian`, `Sobel`, `dct`): il test `test_opencv_usato_solo_per_le_immagini` fallisce se il
codice usa qualunque altra funzione di OpenCV (video, rete, `imread` da percorso o URL, `dnn`…).

### Processo figlio dei RAW negli eseguibili

`multiprocessing.freeze_support()` è la prima istruzione (`packaging/selecta_entry.py` e
`selecta.cli.main`): il figlio («spawn») rilancia lo stesso eseguibile, che lo riconosce. Lo spec
include `rawpy` e `selecta.raw_child`, importati per nome solo nel figlio, e si ferma se rawpy
manca.

| Sistema | Il figlio muore con il server | Limite di memoria | Limite di CPU |
| --- | --- | --- | --- |
| Linux | `PR_SET_PDEATHSIG` + thread di guardia | `RLIMIT_AS` | `RLIMIT_CPU` |
| Windows | **Job Object** (`KILL_ON_JOB_CLOSE`) + thread di guardia | **Job Object** (`ProcessMemoryLimit`, memoria impegnata) | nessuno (tempo massimo del padre) |
| macOS | thread di guardia | **nessuno** applicato dal sistema: solo la stima di LibRaw prima dello sviluppo | `RLIMIT_CPU` |

Il **thread di guardia** (`raw_child._watch_parent`) aspetta la fine del padre sul «sentinel» di
multiprocessing (POSIX: la pipe del padre che si chiude; Windows: l'handle del processo padre) ed
esce. Limite onesto: se il codice nativo di LibRaw tiene il GIL senza rilasciarlo, il thread
aspetta la fine di quella chiamata. Su Linux e Windows c'è comunque il meccanismo del sistema; su
macOS un figlio che intanto consuma CPU si ferma per `RLIMIT_CPU`, uno fermo in attesa di I/O
finisce l'operazione e poi esce. Su macOS `setrlimit(RLIMIT_AS)` non dà errore ma il sistema non
lo applica: non lo presentiamo come limite. All'avvio del figlio il log dice quali protezioni
sono attive (`raw.protection_summary`). Il Job Object vieta anche al figlio di avviare altri
processi (`ActiveProcessLimit = 1`). Se non si può creare si prosegue senza, e il log lo dice.

### Connessione HTTPS ai provider: certificati e proxy

**Difetto** trovato nella prova manuale (Fedora 44 KDE, archivio linux-x64 della CI): il test
della chiave nelle Impostazioni falliva sempre con «Network error», anche con la rete a posto.
Riprodotto senza chiavi vere, con chiavi inventate:

| Versione | Anthropic | OpenAI | Gemini |
| --- | --- | --- | --- |
| eseguibile della CI su Fedora 44 | `network` | `network` | `network` |
| pacchetto in una venv (Python di Fedora) | `invalid_key` (401) | `invalid_key` | `invalid_key` |

Causa: il Python incluso nell'eseguibile porta OpenSSL 3.0.2 della macchina di build (Ubuntu
22.04), che cerca le CA in `/usr/lib/ssl/cert.pem` e `/usr/lib/ssl/certs`. Su Fedora quei
percorsi non esistono, quindi nessuna CA viene caricata e ogni HTTPS fallisce con
`SSLCertVerificationError`, che veniva classificato come `network`. La prova con
`SSL_CERT_FILE=/etc/pki/tls/certs/ca-bundle.crt` non poteva funzionare: su Fedora 44 quel file
non esiste più (il pacchetto è `/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem`, con il link
`/etc/ssl/certs/ca-certificates.crt`). Con un file che esiste, l'eseguibile della CI risponde
`invalid_key`. Le altre ipotesi sono escluse:
- proxy: nessuna variabile `*_PROXY` sulla macchina;
- moduli mancanti: `_ssl` e OpenSSL sono nel bundle; il trasporto è `urllib`, senza h2, SOCKS o
  brotli;
- intestazioni: con la stessa intestazione `Authorization: Bearer` la venv riceve 401;
- timeout: l'errore è immediato.

**Correzione** (`providers/http.py`, nessuna dipendenza nuova):
- `ssl_context()` usa i percorsi predefiniti di OpenSSL (compresi `SSL_CERT_FILE` e
  `SSL_CERT_DIR`) quando esistono. Altrimenti cerca il pacchetto di CA del sistema nei percorsi
  noti (`CA_FILES`, `CA_DIRS`: Debian/Ubuntu, Fedora/RHEL, openSUSE, Alpine/Arch, macOS
  `/etc/ssl/cert.pem`).
- Si usano le CA del sistema, non certifi: valgono anche quelle aggiunte dall'utente o
  dall'azienda.
- Windows legge l'archivio certificati di sistema.

**Errori distinti** (Impostazioni, valutazione AI e log), con testi in `frontend/src/texts.ts`:

| Tipo | Quando |
| --- | --- |
| `network` | rete assente, nome non risolto (`gaierror`), connessione interrotta |
| `certificate` | certificato non verificabile (`SSLCertVerificationError`): CA mancanti, data del PC sbagliata, rete che ispeziona HTTPS |
| `proxy` | proxy delle variabili `HTTPS_PROXY`/`HTTP_PROXY` spento o che rifiuta il tunnel (anche 407); proxy SOCKS (`socks5://`), che `urllib` non supporta |
| `timeout` | nessuna risposta entro il tempo (20 s per la prova, 120 s per un lotto) |
| `invalid_key` | il provider rifiuta la chiave (401) |
| `bad_response` | risposta inattesa del provider |

Il log registra il fornitore, il tipo e la classe dell'eccezione, mai testo, intestazioni, URL
o chiavi. Esempio: `API key test failed: provider=anthropic error=certificate
cause=SSLCertVerificationError`. Lo stesso vale per la valutazione AI che si ferma.

**Diagnosi**: `selecta --check-connection` (o con indirizzi) dice da dove vengono le CA e, per
ogni provider, se la connessione HTTPS riesce o il tipo d'errore. Fa una GET senza chiave:
qualsiasi risposta HTTP vuol dire raggiungibile. Codice di uscita 0 se tutto risponde, 1
altrimenti. Il risultato va anche in `logs/selecta.log`, comodo su Windows dove l'eseguibile
non ha console.

**Altri sistemi**:
- macOS: l'OpenSSL incluso cerca le CA nella sua cartella di build. Il ripiego è
  `/etc/ssl/cert.pem`, le radici di sistema mantenute da Apple. Le CA aggiunte solo al
  Portachiavi (proxy aziendali) non sono lette: serve `SSL_CERT_FILE`.
- Windows: archivio certificati di sistema, comprese le CA aziendali distribuite con le
  policy.
- Proxy su tutti i sistemi: valgono le variabili d'ambiente; su Windows e macOS anche le
  impostazioni di sistema lette da `urllib`. Non verificati: proxy con autenticazione NTLM o
  Kerberos e file PAC, che `urllib` non supporta.

### Test di fumo (CI, ogni eseguibile)

`packaging/smoke_test.py`, uguale sui quattro runner. Un fallimento blocca la Release.

1. Dati dichiarati (`--target`): `selecta --version` stampa la versione del tag e la patch di
   Python dichiarata; macOS minimo (Mach-O) o glibc massima uguali a quelli dichiarati; file di
   licenza presenti.
2. Avvio A con `--no-browser` su una porta libera e una cartella dati temporanea. Si controllano
   `/api/health` con la versione del tag e la pagina dell'interfaccia. Poi si importano JPEG di
   esempio e DNG: l'import deve finire senza errori e con `raw_supported`, cioè con rawpy/LibRaw
   incluso e il figlio funzionante. Infine l'arresto con **Quit** (`POST /api/app/quit`; il
   segnale `CTRL_BREAK` non raggiunge un eseguibile Windows senza console): non deve restare
   nessun processo dell'albero (figlio RAW e resource tracker di multiprocessing).
3. Avvio B: durante l'importazione di 400 DNG, appena il figlio RAW è vivo, il server viene
   **ucciso** (SIGKILL / TerminateProcess). Il figlio deve sparire da solo entro 15 secondi.
4. Avvio C **senza argomenti** (come il doppio clic), con `SELECTA_NO_BROWSER=1` (in CI non si
   apre nessun browser) e tempi ridotti (attesa 2 s, pagina scaduta dopo 4 s): indirizzo da
   `instance.json`, `/api/health`; un secondo avvio esce con codice 0 lasciando l'istanza
   esistente; la pagina finta batte, il server resta acceso, poi saluta e il server si chiude
   da solo; nessun processo rimasto, `instance.json` cancellato.
5. Avvio D senza argomenti: durante l'importazione di 400 DNG, Quit senza conferma riceve 409;
   Quit confermato ferma subito server e figlio RAW; nessun processo rimasto.
6. Avvio F (`--check-connection`) verso un finto server HTTPS su 127.0.0.1 con la CA di prova di
   `tests/tls`, senza rete vera:
   - le CA del sistema vengono trovate (mai `none`);
   - il server non fidato dà `certificate`;
   - con `SSL_CERT_FILE` sulla CA di prova risponde 200;
   - un proxy spento dà `proxy`.
   Su Linux lo stesso eseguibile gira anche nel container `fedora:44`, con la CA di prova tra
   quelle del sistema: è il difetto dei certificati. Il report di build registra da dove
   vengono le CA (`certificates`).
7. La cartella dell'eseguibile (e su macOS `Selecta.app`, il cui eseguibile si usa per tutti gli
   avvii, figlio RAW compreso: `--app`) è identica a prima.
8. `--report build-<sistema>.json`: valori misurati (Python, rawpy, LibRaw, minimi) per il
   riepilogo del job e le note di rilascio.

Verificato in locale solo su Linux: build in un container `ubuntu:22.04` con Python 3.14.10,
test di fumo completo sul Fedora di casa (glibc 2.35 misurata = dichiarata). Su Windows e macOS
lo verifica solo la CI.

### Firma: eseguibili non firmati

Non abbiamo un certificato di firma. Gli eseguibili sono **non firmati**; su macOS PyInstaller
applica solo la firma «ad hoc», obbligatoria su Apple Silicon, che non identifica nessuno. Al
primo avvio:

- **Windows (SmartScreen)**: «Windows ha protetto il PC» → **Ulteriori informazioni** (in alcune versioni «Maggiori informazioni») →
  **Esegui comunque**.
- **macOS (Gatekeeper)**: il primo avvio viene bloccato. Su **macOS 15 Sequoia e successivi** il
  vecchio «tasto destro → Apri» non basta più: si apre **Impostazioni di Sistema → Privacy e
  sicurezza** e si sceglie **Apri comunque** accanto al messaggio su Selecta. Su macOS 14:
  tasto destro (o Ctrl-clic) su `Selecta.app` → **Apri** → **Apri**. In alternativa, nel
  Terminale: `xattr -dr com.apple.quarantine selecta-<v>-macos-arm64/Selecta.app`, con `-r`
  perché la quarantena è su ogni file del pacchetto.
- **Linux**: nessun avviso.

La **notarizzazione Apple** richiede un account Apple Developer a pagamento (99 USD/anno): è
rinviata. Il certificato Windows (OV/EV) ha un costo simile ed è rinviato anch'esso. Le
istruzioni sono anche nelle note di ogni Release (`packaging/release_notes.py`).

### Release e pubblicazione del pacchetto

Workflow `release.yml`, job in quest'ordine:

1. **`versione`**: `packaging/version_check.py` legge la versione di `pyproject.toml`, la
   normalizza (PEP 440: `1.0.0-rc1` → `1.0.0rc1`), la confronta con il tag e dice se è una
   **pre-release** (aN, bN, rcN, devN). Formati diversi da `X.Y.Z[rcN]` fermano il workflow.
2. **`eseguibile`** (quattro sistemi) e **`pacchetto`** (sdist e wheel con il frontend).
   Ogni artefatto contiene i file **direttamente** (cartella `uscita/`). Il glob del primo giro
   non trovava gli archivi perché erano in `dist/` dentro l'artefatto (`artefatti/dist/…`),
   verificato sugli artefatti scaricati del run 46173757255.
3. **`release`** (solo sui tag, solo se i quattro test di fumo passano):
   `packaging/prepare_release.py` controlla che ci siano esattamente i quattro archivi con i loro
   report, che ognuno contenga `LICENSE.txt` e `THIRD_PARTY_LICENSES.txt`, scarica i sorgenti di
   LibRaw (SHA-256), scrive `SHA256SUMS` e le note; poi `gh release create`, con `--prerelease`
   per i tag rc. Provato in locale sugli **artefatti veri del run 46173757255** (disposti come
   nel workflow corretto): quattro archivi, licenze presenti, sorgenti scaricati con SHA-256 ok,
   `SHA256SUMS` verificato con `sha256sum -c`, note complete.
4. **`testpypi`** (solo tag pre-release) e **`pypi`** (solo tag definitivi): **Trusted
   Publishing** con `pypa/gh-action-pypi-publish` (fissata per SHA), `id-token: write` solo nel
   job, nessun token né segreto. Un tag rc non può arrivare su PyPI: la condizione del job,
   `version_check.py --require-final` dentro il job, il controllo dei nomi dei file e l'ambiente
   GitHub `pypi` separato (al quale PyPI lega il trusted publisher).

Per verificare un download: `sha256sum -c SHA256SUMS --ignore-missing`. Permessi:
`contents: read` per tutto il workflow; `contents: write` solo per `release`, `id-token: write`
solo per `testpypi` e `pypi`.

**Prova senza rilasciare.** La versione in `pyproject.toml` è **`1.0.0rc1`**, la forma PEP 440
del tag di prova **`v1.0.0-rc1`** (`version_check.py` le considera uguali). Con quel tag la
Release risulta «pre-release», gli archivi si chiamano `selecta-1.0.0rc1-<sistema>.*` e il
pacchetto va su **TestPyPI** (job `testpypi`); il job `pypi` non parte e, se partisse, si
fermerebbe a `version_check.py --require-final`. Verificato in locale il 28/11/2026:
`--tag v1.0.0-rc1` → `version=1.0.0rc1 prerelease=true`; con `--require-final` → errore;
`/api/health` e `selecta --version` mostrano `1.0.0rc1`. Dopo la prova si cancellano la Release
e il tag di prova. Su TestPyPI una versione caricata non si può ricaricare con lo stesso numero:
per una seconda prova `1.0.0rc2` in `pyproject.toml` e tag `v1.0.0-rc2`.

**Versione definitiva** (dopo la C4 sulla rc):

1. in `pyproject.toml` portare `version` a **`1.0.0`**, reinstallare (`pip install -e .`) e
   fare il commit (test e CI verdi);
2. dopo il merge su `main`, creare e pubblicare il tag **`v1.0.0`** su quel commit
   (`git tag v1.0.0 && git push origin v1.0.0`);
3. con un tag senza `rc`/`a`/`b`/`dev` `version_check.py` dà `prerelease=false`: la GitHub
   Release è normale (non pre-release) e **si attiva il job `pypi`**, che pubblica su PyPI vero
   dopo l'approvazione manuale dell'ambiente `pypi` (il job `testpypi` non parte);
4. se tag e `pyproject.toml` non coincidono (per esempio tag `v1.0.0` con versione ancora
   `1.0.0rc1`) il workflow si ferma al primo job, prima di costruire o pubblicare qualcosa.

**Passi manuali una tantum** (dalla documentazione ufficiale: docs.pypi.org/trusted-publishers e
la guida «Publishing package distribution releases using GitHub Actions» di
packaging.python.org, lette il 28/11/2026):

1. **Account**: uno su <https://pypi.org> e uno separato su <https://test.pypi.org> («It's not
   the same as a regular PyPI account»).
2. **Progetto nuovo → «pending publisher»**: su PyPI, nella barra laterale dell'account,
   «Publishing» (<https://pypi.org/manage/account/publishing/>): nome del progetto PyPI
   `selecta-photo`, proprietario `LeoFrizzy28`, repository `Selecta-V0.1`, workflow
   `release.yml`, ambiente `pypi`, poi «Add». Stessa cosa su TestPyPI
   (<https://test.pypi.org/manage/account/publishing/>) con ambiente `testpypi`. Il pending
   publisher **non riserva il nome** finché non viene usato per il primo caricamento.
   (Per un progetto già esistente: «Your projects» → «Manage» → «Publishing».)
3. **Ambienti GitHub**: nel repository, Settings → Environments, creare `pypi` e `testpypi`. La
   guida chiede l'**approvazione manuale** («required reviewers») per `pypi`; per `testpypi`
   non serve. Il modello di sicurezza consiglia anche le regole di protezione dei tag (`v*`).
4. Nessun token: se in passato si sono creati `PYPI_API_TOKEN` / `TEST_PYPI_API_TOKEN`, sono
   obsoleti e vanno revocati.

Non verificato su PyPI/TestPyPI veri in questa sessione (servono gli account e i passi sopra):
è il primo passo della C4 con il tag `v1.0.0-rc1`.

## Cosa è verificato e dove

| Verifica | Locale (Linux) | Solo CI | Prova manuale (C4) |
| --- | --- | --- | --- |
| Versione unica, `selecta`, porta libera, Origin | sì (test) | anche Windows e macOS (job «Fase 12 su tre sistemi») | |
| Lock con hash, pip-audit su tutte le piattaforme | sì | sì | |
| sdist + wheel con frontend, `pipx install` pulito | sì | sì | |
| Docker (ro + export, porta, utente) | sì (podman) | sì (docker) | Docker Desktop su macOS/Windows |
| Eseguibile Linux + test di fumo | sì (container `ubuntu:22.04`, Python 3.14.10, glibc 2.35) | sì (ubuntu-22.04) | una distribuzione vecchia (Ubuntu 22.04) |
| Eseguibile Windows + test di fumo, Job Object | no | **sì** | **PC senza Python**, SmartScreen, RAW veri |
| Eseguibili macOS arm64 e Intel + test di fumo (macOS 15 / 14 misurati, nessuna GPL) | solo il parser Mach-O, con file sintetici | **sì** | Gatekeeper su Sequoia, macOS 14 vero, RAW veri, Mac Intel |
| Licenze di terze parti e sorgenti di LibRaw | generazione e download con SHA-256 | presenza in ogni archivio | lettura del file da parte di un umano |
| Thread di guardia (macOS), Job Object e limite di memoria (Windows) | solo Linux | **sì** (`tests/test_fase12.py`) | |
| Export su FAT32/exFAT | sì (immagini montate) | | scheda SD o chiavetta vera, Windows/macOS |
| HTTPS ai provider: CA del sistema, errori distinti (difetto Fedora) | sì (finto server HTTPS con CA di prova; riproduzione con l'OpenSSL dell'archivio della CI: `SSLCertVerificationError`, poi 401 con chiave inventata) | test di fumo F sui quattro sistemi, su Linux anche in `fedora:44` | test della chiave nelle Impostazioni su Fedora, macOS e Windows; reti con proxy |
| Apertura del browser con ambiente ripulito (difetto KDE) | sì (finto kde-open che fallisce con `_internal`; riproduzione con l'archivio della CI: `xdg-open` codice 4) | test di fumo E su Linux e macOS | doppio clic su KDE e GNOME con browser vero; Windows e macOS |
| Avvio senza argomenti, istanza unica, chiusura automatica, Quit | sì (test con `python -m selecta`; test di fumo C/D sull'eseguibile Linux; `selecta.desktop` con `gio launch`, anche da cartella con spazi) | Windows, macOS (`Selecta.app`), Linux: test di fumo C/D e `test_fase12_avvio.py` sui tre sistemi | doppio clic vero su ogni sistema, browser che si apre, chiusura della scheda |
