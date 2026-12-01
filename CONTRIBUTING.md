# Contributing to Selecta

Thank you for your interest. Selecta is a local app for culling photos with AI: privacy, untouched
originals and no telemetry are rules, not preferences. Before contributing, read the
documentation in [`docs/`](docs/).

## How to propose a change

1. For a bug or an idea, open an **issue** first with the matching template. For a
   **vulnerability** do not open a public issue: follow [`SECURITY.md`](SECURITY.md).
2. Work on your own branch, with small commits and clear messages.
3. Open a pull request against `main` and fill in the template. CI must be green.

## Development environment

Requirements: Python 3.12+, Node.js 24, npm.

```bash
python -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements/dev.txt
.venv/bin/python -m pip install --no-deps -e .
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/pytest
cd frontend && npm ci && npm run lint && npm test && npm run build
```

Start: `.venv/bin/selecta` (only on `127.0.0.1`). Package, Docker and executable builds:
[`docs/distribution.md`](docs/distribution.md).

## Rules checked in review

- The server listens **only on `127.0.0.1`**: no options for other interfaces.
- The **API key** lives only in `config.toml`: never in logs, API responses, error messages,
  tests, fixtures or commits. In tests use fake keys and simulated providers.
- **Tests without network**: no real requests to the providers.
- **Originals never modified or sent**: only reduced previews (about 1024 px) go to the AI. In the
  user's folder Selecta writes only to `Selecta_selezione` and to XMP files.
- **No telemetry**.
- Interface texts in **English**, in a single constants file (`frontend/src/texts.ts`).
  User-facing documentation (README, `docs/`, community files) in **English**.
- **Dependencies**: add one only if needed and explain why in the PR. The locks are updated with
  `python scripts/aggiorna_lock.py`, then `scripts/audit_lock.py`.
- Every endpoint that reads or writes the file system uses `security.require_same_origin` or
  the stricter `security.require_page_of_this_server`.
- Sample photos: only verified CC0 or public domain, no recognisable people, one line in
  `samples/SOURCES.md`. Never personal photos.

## Licence

By contributing you agree that your contribution is distributed under the project's MIT licence
([`LICENSE`](LICENSE)). Interactions follow the [Code of Conduct](CODE_OF_CONDUCT.md).
