# Selecta

[![PyPI](https://img.shields.io/pypi/v/selecta-photo)](https://pypi.org/project/selecta-photo/)
[![Python](https://img.shields.io/pypi/pyversions/selecta-photo)](https://pypi.org/project/selecta-photo/)
[![Release](https://img.shields.io/github/v/release/LeoFrizzy28/selecta-photo)](https://github.com/LeoFrizzy28/selecta-photo/releases)
[![CI](https://img.shields.io/github/actions/workflow/status/LeoFrizzy28/selecta-photo/ci.yml?branch=main&label=CI)](https://github.com/LeoFrizzy28/selecta-photo/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/github/license/LeoFrizzy28/selecta-photo)](https://github.com/LeoFrizzy28/selecta-photo/blob/main/LICENSE)
![Platforms](https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-informational)
![Privacy](https://img.shields.io/badge/privacy-local--first%20%C2%B7%20no%20telemetry-2ea44f)

[![Download](https://img.shields.io/badge/Download-Releases-1f6feb?style=for-the-badge)](https://github.com/LeoFrizzy28/selecta-photo/releases)
[![PyPI](https://img.shields.io/badge/Install-pipx-3775A9?style=for-the-badge)](https://pypi.org/project/selecta-photo/)
[![Website](https://img.shields.io/badge/Website-selectaphoto.it-111827?style=for-the-badge)](https://selectaphoto.it)
[![Docs](https://img.shields.io/badge/Docs-docs%2F-6b7280?style=for-the-badge)](https://github.com/LeoFrizzy28/selecta-photo/tree/main/docs)

**Works with:**
[![Anthropic](https://img.shields.io/badge/Anthropic-Claude-D97757?style=for-the-badge)](https://platform.claude.com/)
[![OpenAI](https://img.shields.io/badge/OpenAI-GPT-412991?style=for-the-badge)](https://platform.openai.com/)
[![Google Gemini](https://img.shields.io/badge/Google-Gemini-4285F4?style=for-the-badge)](https://aistudio.google.com/)
[![Ollama](https://img.shields.io/badge/Ollama-local%2C%20no%20key-000000?style=for-the-badge)](https://ollama.com/)

Open-source, local-first AI photo culling assistant. Selecta groups similar shots into scenes,
scores sharpness, motion blur and exposure on your own computer, can ask a vision model to pick the
best frame of each scene, and exports the photos you keep to a `Selecta_selection` subfolder.

Repository: `github.com/LeoFrizzy28/selecta-photo` · Licence: MIT · Version: 1.0.0

## See it in action

![Selecta in action](https://raw.githubusercontent.com/LeoFrizzy28/selecta-photo/main/docs/images/selecta-demo.gif)

Full video, with controls:

https://github.com/user-attachments/assets/d65c2433-48a6-4343-9f7f-96405454241e

| 1. Choose a folder | 2. Local analysis | 3. Review the proposals |
| --- | --- | --- |
| ![New session](https://raw.githubusercontent.com/LeoFrizzy28/selecta-photo/main/docs/images/new-session.png) | ![Analysing the photos](https://raw.githubusercontent.com/LeoFrizzy28/selecta-photo/main/docs/images/analyzing.png) | ![Review grid with scenes and AI picks](https://raw.githubusercontent.com/LeoFrizzy28/selecta-photo/main/docs/images/review-grid.png) |

## Which download do I need?

| If you… | Do this |
| --- | --- |
| **I just want to use Selecta** | Download the archive for your system from the [Releases](https://github.com/LeoFrizzy28/selecta-photo/releases) page. No Python needed; see [Install the standalone executable](https://github.com/LeoFrizzy28/selecta-photo#install-the-standalone-executable). Do not use **Code → Download ZIP**: that is the source code, not the app. |
| **I already use Python** | `pipx install "selecta-photo[raw]"`. See [Install with pipx or pip](https://github.com/LeoFrizzy28/selecta-photo#install-with-pipx-or-pip). |
| **I want to read or change the code** | Clone the repository and follow [Development](https://github.com/LeoFrizzy28/selecta-photo#development). |

## What it is and how it works

1. **Import** a folder of photos (JPEG and, with RAW support, CR2, CR3, NEF, NRW, ARW, SRF, SR2,
   RAF, ORF, RW2, PEF, DNG). Selecta reads the capture date and makes reduced previews; RAW+JPEG
   pairs count as one photo.
2. **Local analysis**, without AI and without network: sharpness, motion blur, clipped highlights,
   crushed shadows and near-duplicates. Similar shots taken close in time are grouped into scenes,
   and each scene gets a recommended photo.
3. **AI evaluation (optional).** Selecta sends the reduced previews of the candidate photos to a
   vision model, which scores them and picks the best one of each scene. Obvious rejects (blurry,
   and depending on the rigor level motion-blurred or badly exposed) are not sent, which saves
   money. You choose the provider and use your own API key: Anthropic, OpenAI or Google Gemini.
   **Ollama** is a local alternative: the model runs on your own computer, with no key and no
   cost. Genre profiles (aviation, nature, portrait, urban, automotive) and three rigor levels
   tune what the AI looks for.
4. **Review** the proposals, keep or reject photos, merge or split scenes. Selecta can learn from
   your corrections.
5. **Export** the kept photos (copies or hard links) into `Selecta_selection` (optionally one
   `scene-001`, `scene-002`, … subfolder per scene, and a `Selecta_favorites.txt` / `.csv` list),
   and optionally write XMP sidecar files (stars and colour labels) that darktable and other
   editors read.

The interface is a page in your browser; the server runs on your computer and listens only on
`127.0.0.1`.

### Privacy in brief

- Your original photos never leave your computer and are never modified. Only reduced previews
  (about 1024 px) go to the AI provider **you** chose, and only when you start an evaluation.
  With Ollama on your own computer, nothing leaves it at all.
- Your API key is stored only in `config.toml` in your user data folder. It never appears in logs,
  responses or exported files.
- No telemetry, no analytics, no account.
- In your photo folder Selecta writes only to `Selecta_selection` and to XMP files, and only when
  you ask.

Full details: [docs/privacy.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/privacy.md).

## Install the standalone executable

No Python needed. Download the archive for your system from the
[Releases](https://github.com/LeoFrizzy28/selecta-photo/releases) page, check it against
`SHA256SUMS` (`sha256sum -c SHA256SUMS --ignore-missing`) and extract it.

| System | File | Requirements |
| --- | --- | --- |
| Windows | `selecta-<version>-windows-x64.zip` | Windows 10/11, 64-bit (x64) |
| macOS, Apple Silicon | `selecta-<version>-macos-arm64.tar.gz` | macOS 15 (Sequoia) or later |
| macOS, Intel | `selecta-<version>-macos-x86_64.tar.gz` | macOS 14 (Sonoma) or later |
| Linux | `selecta-<version>-linux-x64.tar.gz` | x86-64 with **glibc 2.35 or later** (Ubuntu 22.04+, Debian 12+, Fedora 36+) |

### Start and stop

- **Double-click** `selecta.exe` (Windows), `Selecta.app` (macOS) or `selecta.desktop` (Linux; or
  run `./selecta` from the extracted folder). The server starts and your browser opens on
  Selecta.
- **Closing the Selecta page stops the server** (after a short wait, so a reload does not stop
  it). Work in progress (import, analysis, AI evaluation, export) keeps it running until it ends.
- The **Quit Selecta** button at the bottom of the sidebar stops it immediately (it asks for
  confirmation if something is still running).
- Only one Selecta runs per user: starting it again opens the browser on the running instance.

Command-line options (all optional):

| Option | Effect |
| --- | --- |
| `--keep-running` | do not stop when the page is closed (stop with Quit or Ctrl+C) |
| `--no-browser` | do not open the browser at start-up |
| `--port PORT` | use this port on 127.0.0.1 (default: the one in `config.toml`, 8000, or the next free one) |
| `--data-dir DIR` | keep `config.toml`, the database and the preview cache in this folder |
| `--check-connection [URL ...]` | check the HTTPS connection to the AI providers and exit (no key is sent) |
| `--install-launcher` | Linux only: add Selecta to your applications menu and exit |
| `--uninstall-launcher` | Linux only: remove that menu entry and exit |
| `--version` | print the version |

The environment variable `SELECTA_AUTO_QUIT=0` also turns automatic quitting off (as does
`[app] auto_quit = false` in `config.toml`). If the browser does not open, the address is written
in `selecta.log` and in `instance.json` in the data folder.

### Linux: add Selecta to your applications menu

Double-clicking `selecta.desktop` inside the extracted folder works, but KDE asks for confirmation
every time and Selecta does not appear in the application menu, so you cannot pin it to the
taskbar. On the first start on Linux, Selecta asks **"Add Selecta to your applications menu?"**:

- **Add to menu** writes one file, `selecta.desktop` in your applications folder (usually
  `~/.local/share/applications`), that starts Selecta from its current absolute path. From then
  on Selecta is in the menu and in the launcher search (KRunner, GNOME Activities), starts
  without confirmation and can be pinned to the taskbar.
- **No thanks** saves your answer and the question does not come back. You can add it later in
  **Settings → General → Applications menu**.

With pip/pipx, adding the entry also copies the Selecta icon from the package into your icon theme
(`~/.local/share/icons/hicolor`); the standalone executable does that at every start.

You can change your mind in **Settings → General → Applications menu** (Add / Remove), or from a
terminal:

```bash
selecta --install-launcher     # add (works for the standalone executable and for pip/pipx)
selecta --uninstall-launcher   # remove
```

**Extract Selecta in a folder of your home** (for example `~/Applications`), not in `/tmp`: the
menu entry is refused if the executable sits in `/tmp`, `/var/tmp`, `/dev/shm` or in any folder
that belongs to another user or that other users can write to, because whoever could replace the
file would run their own program when you click the entry. A folder path containing `%` is also
refused (some desktops do not load such an entry): rename the folder without `%`.

Selecta removes only an entry it created itself (it carries the line `X-Selecta-Launcher=true`);
an entry you wrote by hand is never overwritten or deleted. If you move the extracted folder or
extract a new version elsewhere, the next start from the new place updates the entry; if you
delete the file by hand, Selecta does not recreate it and does not ask again. Not available on
Windows, macOS or in Docker. Details: [docs/privacy.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/privacy.md#outside-the-data-folder-linux-icon-and-menu-entry).

### First start: unsigned executables

The executables are not signed (we have no code-signing certificate), so the first start shows a
warning:

- **Windows (SmartScreen):** "Windows protected your PC" → **More info** → **Run anyway**.
- **macOS 15 Sequoia and later (Gatekeeper):** the first start is blocked. Open **System Settings →
  Privacy & Security**, scroll to the message about Selecta and click **Open Anyway**. On macOS 14:
  right-click `Selecta.app` → **Open** → **Open**. Alternatively, in Terminal, from the extracted
  folder: `xattr -dr com.apple.quarantine Selecta.app`.
- **Linux:** extract the archive, then double-click `selecta.desktop` (on GNOME the first time:
  right-click → **Allow Launching**) or run `./selecta` in a terminal. From the first start on, the
  file manager shows the Selecta icon (see [docs/privacy.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/privacy.md#outside-the-data-folder-linux-icon-and-menu-entry)).
  With Docker on SELinux systems see the [Docker](https://github.com/LeoFrizzy28/selecta-photo#docker) section.

Download the executables only from this repository's Releases page and check them with
`SHA256SUMS`.

## Install with pipx or pip

Requires **Python 3.12, 3.13 or 3.14**. The PyPI package is called `selecta-photo`; the command is
`selecta`. The `[raw]` extra adds RAW support (rawpy/LibRaw); without it, JPEGs work and RAW files
are reported as not supported.

```bash
pipx install "selecta-photo[raw]"
selecta
```

or, in a virtual environment, `python -m pip install "selecta-photo[raw]"`.

To try a future release candidate, download its wheel from TestPyPI without dependencies and
install that file, so that the dependencies still come from PyPI:

```bash
python -m pip download --no-deps --index-url https://test.pypi.org/simple/ -d rc "selecta-photo==<version>"
pipx install "./rc/selecta_photo-<version>-py3-none-any.whl[raw]"
```

On an **Intel Mac** the `[raw]` extra installs rawpy 0.25.1, which has no wheels for Python 3.14:
use Python 3.12 or 3.13 there.

## Docker

```bash
docker build -t selecta .
mkdir -p "$HOME/.selecta-docker" "$HOME/Photos/shoot/Selecta_selection"
docker run --rm --user "$(id -u):$(id -g)" \
  -p 127.0.0.1:8000:8000 \
  -v "$HOME/.selecta-docker:/data" \
  -v "$HOME/Photos/shoot:/photos:ro" \
  -v "$HOME/Photos/shoot/Selecta_selection:/photos/Selecta_selection" \
  selecta
```

Then open <http://127.0.0.1:8000> and choose the `/photos` folder in the app.

- **Always publish the port as `127.0.0.1:8000:8000`.** With `-p 8000:8000` Docker opens the port
  on every network interface, often bypassing the firewall, and anyone on your network could
  browse your photos and use your API key. Selecta has no login: it is meant for one local user.
- **Photos read-only** (`:ro`); only the `Selecta_selection` subfolder is mounted writable. Create
  it first (`mkdir -p`). With read-only photos, XMP files next to the originals cannot be written.
- The container runs as a **non-root user** (uid 10001); with `--user "$(id -u):$(id -g)"` it
  writes as your own user. With rootless podman add `--userns=keep-id`.
- **SELinux** (Fedora, RHEL…): add `--security-opt label=disable`. **Never use `:Z` on the photo
  folder**: it would relabel every one of your photos on the host.
- Automatic quitting is off in the container (stop it with `docker stop` or the Quit button);
  `-e SELECTA_AUTO_QUIT=1` turns it on.

Details: [docs/distribution.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/distribution.md#docker).

## AI providers and API keys

Open **Settings** in Selecta, paste your key and press the test button. Selecta guesses the
provider from the key; if it cannot, choose it from the menu.

| Provider | Where to get a key | Notes |
| --- | --- | --- |
| Anthropic | <https://platform.claude.com/> | Sent as `Authorization: Bearer`. Optional **Workspace ID** (`wrkspc_…`), required only for keys scoped to the whole organisation |
| OpenAI | <https://platform.openai.com/> | Sent as `Authorization: Bearer` |
| Google Gemini | <https://aistudio.google.com/> | Sent in the `x-goog-api-key` header |
| Ollama | <https://ollama.com/> | Local, no key; use a model with vision. Default address `http://127.0.0.1:11434` |

Default models: Claude Haiku 5.5, GPT-6 Luna and Gemini 2.5 Flash-Lite. Models, prices and
announced shutdowns: [docs/providers-and-keys.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/providers-and-keys.md).

**Indicative costs.** Measured on test sessions with the default models (Claude Haiku 5.5, GPT-6
Luna): roughly **10–15 US cents per 1,000 photos**; with Claude Sonnet 5.5 about **2 dollars per
1,000**. Ollama costs nothing. Selecta shows an estimate before every evaluation and the real
spend afterwards. Costs depend on the model, the profile, how many photos are obvious rejects and
the provider's current prices ([docs/ai-evaluation.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/ai-evaluation.md#tokens-and-costs)).

### Data folder and log

| System | Data folder |
| --- | --- |
| Windows | `%LOCALAPPDATA%\Selecta` |
| macOS | `~/Library/Application Support/Selecta` |
| Linux | `~/.local/share/Selecta` (or `$XDG_DATA_HOME/Selecta`) |

It holds `config.toml` (settings and API key, readable only by your user), the database
`selecta.db`, the preview cache and `logs/selecta.log`. The log contains no API keys and no photo
paths. Use `--data-dir` or `SELECTA_DATA_DIR` to choose another folder. The thresholds of the local
analysis can be tuned in `config.toml`
([docs/local-analysis-thresholds.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/local-analysis-thresholds.md)).

### Network problems

If the key test fails with a network, certificate or proxy error, run:

```bash
selecta --check-connection
```

It reports where the trusted certificates come from and whether each provider can be reached over
HTTPS, without sending any key. The result is also written to `selecta.log` (useful on Windows,
where the executable has no console).
[Details](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/distribution.md#https-connection-to-the-providers-certificates-and-proxies).

## Known limitations

- **macOS Intel:** RAW files are read with an older LibRaw (rawpy 0.25.1, LibRaw 0.21), the last
  rawpy release with Intel Mac wheels. Some recent cameras may not be readable; JPEGs work
  normally. The Intel executable bundles Python 3.13 (the others Python 3.14).
- **Unsigned executables:** Windows and macOS show a warning on first start (see above). Apple
  notarisation is postponed.
- **Linux executable:** requires glibc 2.35 or later; older distributions can use pipx or Docker.
- **No authentication:** Selecta is for one user on their own computer. While it runs, another
  user account on the same computer can use it as you, on any folder you can read: browse your
  folders, create sessions and see the previews of any of your photos, export and write XMP files
  in your photo folders, delete sessions, start AI evaluations with your API key, add or remove
  the menu entry. Do not use Selecta on a shared computer; exposing it on a network is not
  supported ([SECURITY.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/SECURITY.md#known-limitations)).

## Documentation

| Topic | Document |
| --- | --- |
| Privacy | [docs/privacy.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/privacy.md) |
| Providers, keys, models and prices | [docs/providers-and-keys.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/providers-and-keys.md) |
| Installation, packaging, Docker, executables | [docs/distribution.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/distribution.md) |
| Local analysis thresholds | [docs/local-analysis-thresholds.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/local-analysis-thresholds.md) |
| Scene grouping | [docs/scene-grouping.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/scene-grouping.md) |
| AI evaluation | [docs/ai-evaluation.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/ai-evaluation.md) |
| Genre profiles, rigor levels, cost estimate | [docs/rigor-and-profiles.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/rigor-and-profiles.md) |
| Export | [docs/export.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/export.md) |
| XMP files and taste learning | [docs/xmp-and-learning.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/xmp-and-learning.md) |
| RAW files | [docs/raw.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/raw.md) |

Royalty-free sample photos (CC0) are in `samples/photos/` (sources in
[samples/SOURCES.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/samples/SOURCES.md)).

## Development

Requirements: Python 3.12 or later, Node.js 24 (the version used in CI) and npm.

**Backend** (from the repository root):

```bash
python -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements/dev.txt   # Windows: .venv\Scripts\python ...
.venv/bin/python -m pip install --no-deps -e .
.venv/bin/ruff check .                         # lint
.venv/bin/ruff format --check .                # formatting
.venv/bin/pytest                               # tests (no network)
.venv/bin/selecta --no-browser                 # or: .venv/bin/python -m selecta
```

`requirements/dev.txt` pins every dependency with hashes and includes RAW support; alternatively
`pip install -e ".[dev,raw]"` uses the minimum versions from `pyproject.toml`. How the locks are
updated: [docs/distribution.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/docs/distribution.md#dependency-lock-files).

**Frontend** (`frontend/` folder):

```bash
cd frontend
npm ci          # install the dependencies from the lock file
npm run lint    # oxlint
npm test        # unit tests
npm run build   # type check (tsc) and production build (vite)
npm run dev     # development server with live reload
```

CI (`.github/workflows/ci.yml`) runs the same checks on every push and pull request, plus a secret
scan with gitleaks.

## Licences

- Selecta is released under the **MIT** licence ([LICENSE](https://github.com/LeoFrizzy28/selecta-photo/blob/main/LICENSE)).
- The executables and the Docker image include **LibRaw**, distributed under the **LGPL 2.1**. The
  exact LibRaw source code used for each build is attached to every
  [Release](https://github.com/LeoFrizzy28/selecta-photo/releases)
  (`libraw-<version>-source-<commit>.tar.gz`); LibRaw is a separate, replaceable file in the
  executable folder.
- Every executable archive contains **`THIRD_PARTY_LICENSES.txt`** with the licences of all the
  bundled components (Python, OpenCV, numpy, Pillow, OpenSSL and more).

## Contributing and security

- Contributions are welcome: see [CONTRIBUTING.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/CONTRIBUTING.md) and the
  [Code of Conduct](https://github.com/LeoFrizzy28/selecta-photo/blob/main/CODE_OF_CONDUCT.md).
- **Do not report vulnerabilities in public issues.** Use GitHub's private reporting: see
  [SECURITY.md](https://github.com/LeoFrizzy28/selecta-photo/blob/main/SECURITY.md).
