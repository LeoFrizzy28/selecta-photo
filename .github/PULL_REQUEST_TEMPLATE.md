## What changes

<!-- Short description and reason. Link the issue: "Closes #N". -->

## How it was verified

<!-- Tests added or changed, commands run, manual checks. -->

## Checklist

- [ ] `ruff check .`, `ruff format --check .` and `pytest` pass
- [ ] Frontend: `npm run lint`, `npm test` and `npm run build` pass (if touched)
- [ ] No API key, `config.toml`, database or personal photo in the files or in the logs
- [ ] No network requests in the tests (simulated providers)
- [ ] The server stays on `127.0.0.1` only; no telemetry
- [ ] Originals are not modified; Selecta writes only to `Selecta_selection` and XMP files
- [ ] New dependencies explained and locks updated (`scripts/aggiorna_lock.py`)
- [ ] Interface texts in English in `frontend/src/texts.ts`; documentation updated
