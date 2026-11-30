# Selecta

Open-source, local-first AI photo culling assistant. It groups similar shots, scores sharpness and exposure on your machine, asks a vision model (your own API key, or Ollama locally) to pick the best frame, and exports the approved photos to a `Selecta_selezione` subfolder.

> Stato: release candidate della versione 1.0. Il README completo, con screenshot e guida alle chiavi, è in preparazione.

- Gira in locale (`127.0.0.1`), interfaccia nel browser.
- Gli originali non lasciano mai il PC: al provider vanno solo anteprime da ~1024 px.
- Nessuna telemetria, nessun account.

## Installazione

Tre modi, tutti solo su `127.0.0.1`. Dettagli, verifiche e limiti: [`docs/distribuzione.md`](docs/distribuzione.md).

**Eseguibile (senza Python).** Scarica dalla pagina *Releases* l'archivio per il tuo sistema, controlla `SHA256SUMS`, estrai la cartella e avvia `selecta` (`selecta.exe` su Windows): il browser si apre da solo.

| Sistema | File | Requisiti |
| --- | --- | --- |
| Windows | `selecta-<versione>-windows-x64.zip` | Windows 10/11, 64 bit |
| macOS Apple Silicon | `selecta-<versione>-macos-arm64.tar.gz` | macOS 13 o successivo |
| macOS Intel | `selecta-<versione>-macos-x86_64.tar.gz` | macOS 14 o successivo |
| Linux | `selecta-<versione>-linux-x64.tar.gz` | x86-64 con **glibc 2.35 o successiva** (Ubuntu 22.04+, Debian 12+, Fedora 36+) |

- **Eseguibili non firmati** (non abbiamo un certificato): al primo avvio Windows mostra SmartScreen («Ulteriori informazioni» → «Esegui comunque»); macOS blocca l'apertura: su macOS 15 e successivi *Impostazioni di Sistema → Privacy e sicurezza → Apri comunque*, sulle versioni precedenti tasto destro → *Apri*, oppure `xattr -dr com.apple.quarantine <cartella>`. La notarizzazione Apple richiede un account a pagamento ed è rinviata.
- **macOS Intel:** i RAW si leggono con una LibRaw più vecchia (rawpy 0.25.1, LibRaw 0.21: l'ultima con supporto ai Mac Intel). Alcune fotocamere recenti potrebbero non essere lette; i JPEG funzionano normalmente.

**pipx (con Python 3.12+).** Il pacchetto non è ancora pubblicato su PyPI: per ora si installa la wheel (`pipx install "selecta_photo-<versione>-py3-none-any.whl[raw]"`, costruita come in `docs/distribuzione.md`). Dopo la pubblicazione:

```bash
pipx install "selecta-photo[raw]"   # [raw]: supporto RAW (rawpy/LibRaw), facoltativo
selecta                             # opzioni: --port, --data-dir, --no-browser, --version
```

**Docker:** vedi `Dockerfile` e `docs/distribuzione.md`. Pubblica la porta **solo** come `127.0.0.1:8000:8000`: con `-p 8000:8000` l'app sarebbe raggiungibile da tutta la rete locale.

Foto di prova libere da diritti (CC0): `samples/photos/` (provenienza in `samples/FONTI.md`).

Documentazione di progetto: `docs/`. Soglie dell'analisi locale (nitidezza, mosso, esposizione, duplicati) in `config.toml`: `docs/soglie-analisi-locale.md`.

## Sviluppo

Requisiti: Python 3.12 o successivo, Node.js 24 (la versione usata in CI) e npm.

**Backend** (dalla radice del repository):

```bash
python -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"   # Windows: .venv\Scripts\python -m pip install -e ".[dev]"
.venv/bin/ruff check .                         # lint
.venv/bin/ruff format --check .                # formato
.venv/bin/pytest                               # test
```

**Supporto RAW (facoltativo):** `.venv/bin/python -m pip install -e ".[dev,raw]"` installa anche `rawpy` (LibRaw) per leggere CR2, CR3, NEF, NRW, ARW, SRF, SR2, RAF, ORF, RW2, PEF e DNG. Senza, i RAW risultano non supportati e i JPEG funzionano come sempre. Dettagli in `docs/raw.md`.

**Avvio del server** (solo su `127.0.0.1`, porta 8000 o quella in `config.toml`; se è occupata ne sceglie una libera):

```bash
.venv/bin/selecta --no-browser  # oppure: .venv/bin/python -m selecta; poi http://127.0.0.1:8000
```

Dipendenze bloccate con hash in `requirements/` (CI, Docker ed eseguibili): `python -m pip install --require-hashes -r requirements/dev.txt && python -m pip install --no-deps -e .`. Come si aggiornano: `docs/distribuzione.md`. Contribuire: `CONTRIBUTING.md`; segnalare vulnerabilità: `SECURITY.md`.

`config.toml` e il database `selecta.db` vengono creati al primo avvio nella cartella dati dell'utente (con permessi ristretti, fuori dal repository). Per usare un'altra cartella: variabile `SELECTA_DATA_DIR`.

**Frontend** (cartella `frontend/`):

```bash
cd frontend
npm ci          # installa le dipendenze dal lock file
npm run lint    # oxlint
npm run build   # controllo dei tipi (tsc) e build di produzione (vite)
npm run dev     # sviluppo, con ricaricamento automatico
```

La CI (`.github/workflows/ci.yml`) esegue gli stessi controlli a ogni push e pull request, più la scansione dei segreti con gitleaks.

**Licenza:** MIT (`LICENSE`).
