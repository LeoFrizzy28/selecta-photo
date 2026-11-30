# Contribuire a Selecta

Grazie dell'interesse. Selecta è un'app locale per selezionare foto con l'AI: privacy, originali
mai toccati e nessuna telemetria sono regole, non preferenze. Prima di contribuire leggi
la documentazione in [`docs/`](docs/).

## Come proporre una modifica

1. Per un bug o un'idea apri prima una **issue** con il modello adatto. Per una **vulnerabilità**
   non aprire una issue pubblica: segui [`SECURITY.md`](SECURITY.md).
2. Lavora su un ramo tuo, con commit piccoli e messaggi chiari.
3. Apri una pull request verso `main` compilando il modello. La CI deve essere verde.

## Ambiente di sviluppo

Requisiti: Python 3.12+, Node.js 24, npm.

```bash
python -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements/dev.txt
.venv/bin/python -m pip install --no-deps -e .
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/pytest
cd frontend && npm ci && npm run lint && npm test && npm run build
```

Avvio: `.venv/bin/selecta` (solo su `127.0.0.1`). Build di pacchetto, Docker ed eseguibili:
[`docs/distribuzione.md`](docs/distribuzione.md).

## Regole che la revisione controlla

- Il server ascolta **solo su `127.0.0.1`**: niente opzioni per altre interfacce.
- La **chiave API** sta solo in `config.toml`: mai in log, risposte API, messaggi di errore,
  test, fixture o commit. Nei test usa chiavi finte e provider simulati.
- **Test senza rete**: nessuna richiesta reale ai provider.
- **Originali mai modificati né inviati**: all'AI vanno solo anteprime ridotte (circa 1024 px).
  Nella cartella dell'utente si scrive solo in `Selecta_selezione` e negli XMP.
- **Nessuna telemetria**.
- Testi dell'interfaccia in **inglese**, in un unico file di costanti (`frontend/src/texts.ts`);
  documentazione e commenti in **italiano**.
- **Dipendenze**: aggiungine una solo se serve e spiega il perché nella PR. I lock si
  aggiornano con `python scripts/aggiorna_lock.py`, poi `scripts/audit_lock.py`.
- Ogni endpoint che legge o scrive il filesystem usa `security.require_same_origin`.
- Foto di prova: solo CC0 o pubblico dominio verificati, niente persone riconoscibili, una riga
  in `samples/FONTI.md`. Mai foto personali.

## Licenza

Contribuendo accetti che il tuo contributo sia distribuito con la licenza MIT del progetto
([`LICENSE`](LICENSE)). Le interazioni seguono il [codice di condotta](CODE_OF_CONDUCT.md).
