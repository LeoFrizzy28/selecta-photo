## Cosa cambia

<!-- Descrizione breve e motivo. Collega la issue: «Chiude #N». -->

## Come è stato verificato

<!-- Test aggiunti o modificati, comandi eseguiti, prove manuali. -->

## Controlli

- [ ] `ruff check .`, `ruff format --check .` e `pytest` passano
- [ ] Frontend: `npm run lint`, `npm test` e `npm run build` passano (se toccato)
- [ ] Nessuna chiave API, `config.toml`, database o foto personale nei file o nei log
- [ ] Nessuna richiesta di rete nei test (provider simulati)
- [ ] Il server resta solo su `127.0.0.1`; nessuna telemetria
- [ ] Gli originali non vengono modificati; si scrive solo in `Selecta_selezione` e negli XMP
- [ ] Nuove dipendenze motivate e lock aggiornati (`scripts/aggiorna_lock.py`)
- [ ] Testi dell'interfaccia in inglese in `frontend/src/texts.ts`; documentazione aggiornata
