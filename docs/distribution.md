# Distribution

How Selecta is installed and how the packages are built: the `selecta` command, the PyPI package
(`pipx`), the Docker image and the standalone executables for Windows, macOS and Linux. Product
name **Selecta**; PyPI package **`selecta-photo`** ("selecta" is taken); command **`selecta`**;
licence **MIT**. Repository: `github.com/LeoFrizzy28/selecta-photo`.

## Single version

The only source is `version` in `pyproject.toml`. `selecta.__version__`, `/api/health`, the
statistics report (and therefore the interface) and `selecta --version` read it from the installed
metadata with `importlib.metadata.version("selecta-photo")`. The PyInstaller spec includes the
metadata (`copy_metadata`), so the version is right in the executable too: the smoke test checks
it. For a release: change the version in `pyproject.toml`, reinstall (`pip install -e .`) and
create the tag `v<version>`. The workflow stops if the tag and `pyproject.toml` do not match.
Test: `test_versione_unica_da_pyproject`.

## The `selecta` command

```text
selecta [--port PORT] [--data-dir DIR] [--no-browser] [--keep-running] [--version]
selecta --check-connection [URL ...]
```

Without arguments (which is what happens with a **double-click** on the executable) it does
everything by itself: it starts the server, opens the default browser and quits when the page is
closed. All options are optional. See "Double-click start, automatic quit and Quit" below.

- It listens **only on 127.0.0.1**. There is no option for other interfaces (test
  `test_cli_nessuna_opzione_per_altre_interfacce`).
- Port: the one in `config.toml` (8000 by default). If it is busy the next 19 are tried, then a
  port chosen by the system. The chosen port is printed in the terminal. With `--port` the port is
  mandatory: if it is busy the command exits with a clear message. The socket is opened once and
  handed to uvicorn, so there is no race between checking the port and listening. On Windows
  `SO_EXCLUSIVEADDRUSE` is used, so another program cannot take the same port.
- `--data-dir`: folder for `config.toml`, the database and the cache (same as
  `SELECTA_DATA_DIR`). Without it, the `platformdirs` user data folder is used:
  `~/.local/share/Selecta` (or `$XDG_DATA_HOME/Selecta`) on Linux,
  `~/Library/Application Support/Selecta` on macOS, `%LOCALAPPDATA%\Selecta` on Windows. Never
  next to the executable.
- The browser opens when the server is ready; `--no-browser` (or `SELECTA_NO_BROWSER=1`, used in
  CI) prevents it.
- `--keep-running`: no automatic quit (stop it with Quit or Ctrl+C).
- `--check-connection [URL ...]`: diagnoses the HTTPS connection to the providers (or to the
  given addresses) and exits, without starting the server and without sending keys. See
  "HTTPS connection to the providers" below.
- `python -m selecta` is equivalent.

## Double-click start, automatic quit and Quit

Goal: on Windows, macOS and Linux the user types no command.

| System | What you double-click | Notes |
| --- | --- | --- |
| Windows | `selecta.exe` | executable **without a console window** (windowed) |
| macOS arm64 and Intel | `Selecta.app` | no Dock icon (`LSUIElement`): it has no windows or menus |
| Linux | `selecta.desktop` (next to `selecta`) | on GNOME the first time: right-click → **Allow Launching** |

**Applications menu (Linux, optional).** The `selecta.desktop` in the archive finds the
executable through `%k` (its own path), so it works only from the extracted folder: KDE asks for
confirmation at every double-click and the app is not in the menu, so it cannot be pinned. That
file cannot simply be copied into the menu. With the user's consent (prompt in the page, Settings,
or `selecta --install-launcher`) `backend/selecta/launcher.py` **generates** a separate entry in
`$XDG_DATA_HOME/applications/selecta.desktop` (usually `~/.local/share/applications`) with `Exec`
set to the absolute path of the executable in use: the real `selecta` next to `_internal` for the
PyInstaller build, the `selecta` script of the running environment for pip/pipx (`sys.argv[0]` or
the one next to the interpreter, checked to exist and be executable; never a blind `PATH` search).
`Exec` is quoted and escaped as the Desktop Entry Specification requires (`"`, `` ` ``, `$`, `\`
with a backslash, `%` as `%%`, then the string escape of `\`); it is checked with
`desktop-file-validate` and, for real, with `gio launch` in `tests/test_launcher.py`. Known GLib
limit: GLib checks that the program exists *before* turning `%%` back into `%`, so on GNOME an
entry whose path contains `%` is not loaded; avoid `%` in the folder name. The entry carries
`X-Selecta-Launcher=true`: `--uninstall-launcher` and Settings → Remove delete only such an entry.
Atomic write (temporary file + `os.replace`, 0644), symbolic links refused, then
`update-desktop-database` and `kbuildsycoca6`/`kbuildsycoca5` (best effort, short timeout, no
shell, environment cleaned as for the browser). The state is `[app] launcher` in `config.toml`;
`GET /api/app/status` exposes `launcher: {supported, state}` and `POST /api/app/launcher` takes
only `{"action": "install" | "decline" | "remove"}` with the same Origin/Host checks as Quit.
`supported` is true only on Linux, only when started by the `selecta` command (not in Docker: the
same rule that turns automatic quitting off) and only if the executable is found. At start-up an
accepted entry with a different `Exec` is rewritten; a deleted entry is not recreated (state
becomes `declined`). Nothing changes on Windows and macOS. The archive's `selecta.desktop` stays
as it is. Smoke test G (`packaging/smoke_test.py`) runs both commands on the built executable with
`HOME` and `XDG_DATA_HOME` in a temporary folder.

**Start.** Server on 127.0.0.1 (port from `config.toml`, or the first free one), then the default
browser on the right address. If the browser does not open, the address is in
`<data folder>/instance.json` and in `<data folder>/logs/selecta.log`.

**Opening the browser** (`backend/selecta/browser.py`). On KDE the server used to start while the
browser silently did not: the PyInstaller bootloader sets `LD_LIBRARY_PATH` to the `_internal`
folder; `xdg-open` on KDE calls `kde-open`, which inherits the variable, loads the Ubuntu 22.04
`libstdc++` and `libssl` included in the archive and stops with "GLIBCXX_3.4.32 / CXXABI_1.3.15 /
OPENSSL_3.5.0 not found" (`xdg-open` exits with code 4). How it works now:

- every external program starts with the **original environment**: `LD_LIBRARY_PATH` (and
  `DYLD_LIBRARY_PATH`, `DYLD_FALLBACK_LIBRARY_PATH`, `LIBPATH`) goes back to the value of
  `<VAR>_ORIG` or, if it was not originally set, loses the executable's folders (and disappears if
  it ends up empty); the internal variables `_PYI_*` and `_MEIPASS2` are removed. The bootloader
  does not touch `LD_PRELOAD`, which stays the user's own;
- **strategies in order**, each with its exit code checked: Linux `xdg-open`, `gio open`,
  `kde-open`, `kde-open5`, `$BROWSER` (also with `%s`), Python's `webbrowser` (the command it
  chooses still starts with the cleaned environment); macOS `open`, `$BROWSER`, `webbrowser`;
  Windows `os.startfile`, `$BROWSER`, `webbrowser`. A program still running after 10 s (a browser
  launched directly) counts as a success;
- every attempt is logged: `Browser: xdg-open failed (exit code 4: …)`,
  `Browser: gio open succeeded (exit code 0)`;
- if no strategy works: `Could not open the browser: open http://127.0.0.1:<port>/ by hand` in
  the log and a **system notification** with the address (`notify-send` on Linux, `osascript` on
  macOS, a message box on Windows), only if the tool exists. In that case the "no page ever
  arrived" wait goes from 5 to **15 minutes**: 5 are enough when the browser opens (the page
  arrives in a few seconds), but not to read the notification and type the address by hand.

The log's path filter does not hide `http://127.0.0.1:<port>/` addresses followed by
punctuation.

macOS and Windows: the PyInstaller 6 bootloader does not set library variables on macOS (it uses
`@rpath`) and on Windows it uses `SetDllDirectory`, not the environment; the clean-up still applies
to every strategy. Smoke test E (CI) checks it with a fake `open` on macOS; on Windows
`os.startfile` cannot be simulated and only a manual check covers it.

**One instance per user** (`backend/selecta/instance.py`). In the data folder, `selecta.lock` is
locked by the operating system while the server is alive (`flock` on macOS and Linux,
`msvcrt.locking` on Windows) and `instance.json` contains address, port, PID and version. A second
start finds the lock, waits up to 60 s for the instance to answer on `/api/health`, opens the
browser on it and exits without starting a second server. After an abrupt stop (crash, kill,
power off) the lock disappears with the process: the leftover file does not count and the next
start rewrites `instance.json`. `instance.json` accepts only `http://127.0.0.1:<port>/`
addresses: a tampered file cannot make Selecta open other sites.

**Automatic quit** (`backend/selecta/lifecycle.py`, `frontend/src/lifecycle.ts`):

| Value | Choice | Why |
| --- | --- | --- |
| Page heartbeat | every **10 s** (`POST /api/app/heartbeat`) | low cost; plus a request as soon as the page becomes visible again |
| Goodbye on close | `POST /api/app/bye` with `fetch(keepalive)` on `pagehide` | closing the tab or the browser is recognised immediately |
| Page without heartbeat considered closed | **90 s** | Chrome batches the timers of tabs hidden for more than 5 minutes into one wake-up per minute: with less, a merely hidden tab would stop the server |
| Wait without pages before quitting | **20 s** | a reload or a navigation reopens the page in less than a second |
| No page ever arrived | **5 min** | the browser did not open: time to open the address by hand |

Import, analysis, scenes, AI evaluation and export **keep the server running**: when the work is
done the 20 s wait starts, then it quits. Edge case: if the browser ends without a goodbye
(crash) the quit comes after 90 + 20 s; if the system "freezes" a background tab for a long time,
the server may quit and the page, when visible again, shows "Selecta is not running" with a
button to reload.

**Turning automatic quit off** (in order of precedence): `selecta --keep-running`; the variable
`SELECTA_AUTO_QUIT=0` (or `=1` to turn it on); in `config.toml` `[app] auto_quit = false`
(default `true`). The variables `SELECTA_AUTO_QUIT_PAGE_TIMEOUT`, `SELECTA_AUTO_QUIT_GRACE` and
`SELECTA_AUTO_QUIT_FIRST_PAGE` (seconds, from 0.5 to 86400) change the timings: they exist for
the tests, which reduce them to a few seconds.

**Quit Selecta** (at the bottom of the sidebar). If nothing is running the server stops
immediately; if an import/analysis, an AI evaluation or an export is active the page asks for
confirmation ("Still running: … Quitting now interrupts it."). Stopping first stops the RAW child
process and the running work, then the server (orderly uvicorn shutdown, at most 10 s); the page
shows "Selecta has stopped". An interrupted import resumes at the next start, as after any
interruption.

**Security of the lifecycle commands** (`require_page_of_this_server` in `security.py`).
Heartbeat, goodbye, status and Quit accept only requests that **prove** they come from a page of
this server: `Sec-Fetch-Site: same-origin`, or (browsers without that header) an `Origin` equal to
the server's real address. A request with neither `Origin` nor `Sec-Fetch-Site` is rejected
(unlike the other endpoints). The body must be JSON: from another site `application/json` needs a
CORS preflight that the server never allows. This way another site cannot stop Selecta or keep it
running with fake heartbeats; a manipulated Host is rejected by `TrustedHostMiddleware`. Page
identifiers are random, with a checked format, and at most 64 are kept in memory. Tests:
`tests/test_fase12_avvio.py`.

**Log file** (`backend/selecta/applog.py`): `<data folder>/logs/selecta.log`, rotating
(1 MB × 3). It contains warnings and errors (uvicorn's too) and Selecta's messages (start,
address, stop), never individual HTTP requests. Never keys (secret filter) and never paths: every
word containing `/` or `\` and every quoted text containing one becomes `[PATH]`, tracebacks
included; only `http://…` addresses without a path remain readable. On Windows a start-up error
(for example an invalid `config.toml`) also shows a message box, because there is no terminal.

## Origin check

`security.py` used to compare the `Origin` with the port in `config.toml`. With `--port`, with a
free port chosen at start-up or inside Docker it rejected legitimate requests, and it accepted the
configured port's Origin even when the server was listening on another one. Now:

1. if `Sec-Fetch-Site` is present, it alone decides (`same-origin` or `none`);
2. otherwise the `Origin` must equal `http://<host>:<port>` built from the `Host` header. The name
   is already validated by `TrustedHostMiddleware` (127.0.0.1 or localhost) and the Host's port
   must match the one **the server is really listening on**: `scope["server"]`, taken from the
   connection's socket;
3. without either header the request does not come from a browser (curl, scripts) and is
   accepted.

`testserver` is no longer among the allowed hosts: the tests present themselves as the browser
(`http://127.0.0.1:8000`, `tests/conftest.py`). Test on a real server and on a non-default port:
`test_origin_sulla_porta_reale_non_predefinita`. The cases covered are right port, config port,
other site, `null`, different scheme, localhost vs 127.0.0.1, manipulated Host (name or port),
missing Origin and `Sec-Fetch-Site`.

## Dependency lock files

`requirements/` contains four lock files with exact versions and the **SHA-256 hash of every
wheel**:

| File | Content | Used by |
| --- | --- | --- |
| `runtime.txt` | app dependencies + `[raw]` extra | Docker |
| `dev.txt` | runtime + `[raw]` + `[dev]` (pytest, ruff, httpx2) | CI |
| `build.txt` | runtime + `[raw]` + PyInstaller, `build`, psutil (smoke test) | executables, package |
| `audit.txt` | pip-audit, in a separate environment | CI |

**Tool: `uv pip compile --universal --generate-hashes`** (`scripts/aggiorna_lock.py`). It is the
only widespread tool that resolves **once for all platforms**, writing environment markers: a
single `build.txt` serves the Windows, macOS arm64, macOS Intel and Linux runners. Its
platform-specific entries are `rawpy==0.25.1` only on macOS Intel, `pefile` and `pywin32-ctypes`
only on Windows. pip-tools (`pip-compile`) resolves only for the system it runs on and would need
one lock per system. Poetry and PDM would bring their own format and an extra installer. uv's
output is a normal `requirements.txt` for pip: whoever installs uses
`pip install --require-hashes -r ...` and does not need uv. uv is needed only to update the locks.
The versions locked at the first generation were those already tested in development (fastapi
0.163.1, starlette 1.10.0, uvicorn 0.54.0, pydantic 2.14.3, numpy 2.5.5, opencv-python-headless
5.0.0.93, Pillow 13.0.0, rawpy 0.28.0).

Note on telemetry: fastapi 0.163 depends on `opentelemetry-api`. It is only the interface: it
includes neither an SDK nor an exporter, configures nothing and sends no data. No telemetry.

**Audit:** `scripts/audit_lock.py` passes each lock to `pip-audit --disable-pip --require-hashes`.
pip-audit evaluates the markers of the system it runs on and does not accept the same package
twice, so the script removes the markers and splits the lock into several files: this way the
versions used only on macOS Intel or Windows are checked too. Result on 28/11/2026: no known
vulnerability in any of the four locks.

```bash
pip install uv                                # outside the project, only to update the locks
python scripts/aggiorna_lock.py               # keeps the current versions
python scripts/aggiorna_lock.py --upgrade-package fastapi
python scripts/audit_lock.py requirements/*.txt   # in the environment of requirements/audit.txt
```

## Python package and pipx

```bash
python scripts/build_frontend.py   # npm ci + build, copied to backend/selecta/web (not in the repo)
python -m build                    # dist/selecta_photo-<v>.tar.gz and -py3-none-any.whl
pipx install "dist/selecta_photo-<v>-py3-none-any.whl[raw]"
selecta
```

Wheel and sdist contain the already-built frontend (`selecta/web`), so whoever installs does not
need Node.js. `pipx` installs the dependencies from PyPI with the minimum versions of
`pyproject.toml`: that is the normal behaviour of a package, while the lock serves reproducible
builds. Supported Python versions: 3.12, 3.13 and 3.14. Extras:

- `[raw]`: RAW support (rawpy/LibRaw). Without it, RAW files are reported as "not supported" and
  JPEGs work. On macOS Intel it installs rawpy 0.25.1, which has no wheels for Python 3.14 (see
  below).
- `[dev]`: tests and lint.

Tested locally (28/11/2026): `pipx install` of the wheel with `[raw]` in a clean environment with
Python 3.12. `selecta --version`, `/api/health` with the right version, page served, import of the
9 sample photos without errors with `raw_supported: true`, listening only on `127.0.0.1`. CI
repeats the test (job "package").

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

Then open `http://127.0.0.1:8000` and choose the `/photos` folder in the app.

In the container **automatic quit is off** by default: the browser is not in the container and the
container is stopped with `docker stop`. To turn it on: `-e SELECTA_AUTO_QUIT=1` (the container
stops when the last page closes; with `--rm` it disappears). The Quit button works here too and
stops the container.

- **Three stages**: Node (frontend build), Python (dependencies from the `runtime.txt` lock with
  hashes, then the package), final image `python:3.14.10-slim-bookworm` with only the venv (about
  420 MB). Base images pinned by the digest of the multi-architecture index.
- **Non-root user** (uid 10001). With `--user "$(id -u):$(id -g)"`, which we recommend, the
  container writes as your user on the computer: the data folder and `Selecta_selection` must be
  folders you own. With rootless podman add `--userns=keep-id`.
- **Photos read-only** (`:ro`), **export writable**: `Selecta_selection` is a separate mount inside
  the photos mount. Create it first (`mkdir -p`), because Docker cannot create the mount point
  inside a read-only mount. Mount one shoot folder at a time. With this setup the **XMP files**
  next to the originals cannot be written: for that, mount the photos without `:ro`.
- **SELinux** (Fedora, RHEL and similar): the container is denied access to the mounted folders.
  Add `--security-opt label=disable` to `docker run`. **Never use `:Z` (or `:z`) on the photo
  folder**: it relabels every file in your photo folder on the host, which changes your files and
  can break other programs that read them.
- **Network**: inside the container the server listens on `0.0.0.0` (uvicorn starts it directly;
  the `selecta` command does not allow it), because the container network is isolated. The port
  must **always** be published as `127.0.0.1:PORT:PORT`.
- **Different port**: `-e SELECTA_PORT=9000 -p 127.0.0.1:9000:9000`, i.e. the same number inside
  and outside. The Origin check compares the browser's port with the one the server listens on.
  Current browsers send `Sec-Fetch-Site` and also work with different ports, but a client that
  sends only `Origin` would be rejected.
- No secret in the image: `.dockerignore` excludes `config.toml`, `.env`, `*.db`, `.git`. CI checks
  that the image contains no `config.toml` or database. The key lives only in the `config.toml`
  of the data volume.

**Risk if published differently.** With `-p 8000:8000`, i.e. without `127.0.0.1:`, Docker opens
the port on **all the computer's interfaces** and often **bypasses the firewall**: Docker on
Linux inserts its own iptables rules, which ufw/firewalld do not see. Anyone on the same network
(home, office or hotel Wi-Fi) could then:

- browse the mounted folders;
- read the photo previews;
- start AI evaluations billed to the saved key;
- change the settings.

The Host check only blocks names other than 127.0.0.1 and localhost, not a direct access by IP
with a forged Host. Selecta has no authentication because it is designed for a single local user.
Do not use `--network host` and do not publish the port behind an exposed reverse proxy.

Tested locally with podman 5 (28/11/2026), with photos read-only and `Selecta_selection`
writable:

- import of JPEG and DNG files;
- `hardlink` export with fallback to copying (`fallback_copy: true`: another device);
- port published only on `127.0.0.1`;
- correct Origin 200, other site 403, no Origin 200;
- with different ports inside and outside, Origin without `Sec-Fetch-Site` 403, as expected;
- container user equal to the computer's user.

## Standalone executables (PyInstaller)

They do not need Python. They are built by `.github/workflows/release.yml`, on `v*` tags (with the
Release) or by hand or when the packaging changes (artifacts only).

**Manual runs without a tag** (`workflow_dispatch`): Actions → "Executables and Release" → **Run
workflow** on the branch. It builds and tests the four executables and the Python package and
keeps them as run artifacts (14 days); it does **not** create the Release and does **not** publish
to TestPyPI/PyPI, not even if the manual run starts from a tag (the jobs have
`github.event_name == 'push'`). This way manual tests do not use up test tags.

Archive contents for double-click start: Windows `selecta.exe` (no console) with `_internal`;
macOS **only `Selecta.app`** with `LICENSE.txt` and `THIRD_PARTY_LICENSES.txt` next to it
(outside the bundle); Linux `selecta`, `_internal`, `selecta.desktop` (executable), `selecta.svg`
and `selecta.png`. The tar archives keep permissions and symbolic links; `prepare_release.py`
stops if one of these files is missing (including the `.app` icon), if the executable of the
`.app`, `selecta` or `selecta.desktop` has lost its execute permission, or if the Linux
`selecta.svg`/`selecta.png` differ from `backend/selecta/icons`.

**Icons.** `selecta.svg` and `selecta.png` live in `backend/selecta/icons/`, their single source
in the repository: they are package data, so they are also in the wheel (pip/pipx), and the release
workflow copies them next to the Linux executable. `selecta.ico` and `selecta.icns`, used only by
the executables, live in `packaging/icons/`. Source: `selecta.svg`, an exact copy of the official logo
`logo-dark.svg` (white S on a black square, vector 1254×1254). The sizes are rasterised from the
vector with `scripts/genera_icone.py` (a build-only tool: ImageMagick + Pillow, already a
dependency), and the generated files are in the repository, so CI does not depend on ImageMagick:

| File | Use | Sizes |
| --- | --- | --- |
| `selecta.ico` | icon of `selecta.exe` (`icon` option of the spec) | 16, 24, 32, 48, 64, 128, 256 px |
| `selecta.icns` | icon of `Selecta.app` (`CFBundleIconFile`) | 16–1024 px |
| `selecta.svg`, `selecta.png` | Linux: next to `selecta.desktop` in the archive, and in the wheel | vector; 256 px |

Linux: in a `.desktop` file outside a theme, `Icon=` needs an absolute path, unknown before
extraction. The `.desktop` therefore uses the name `io.github.leofrizzy28.selecta` and the
executable, at every start, copies `selecta.svg` and `selecta.png` into the user's icon theme
(`$XDG_DATA_HOME/icons/hicolor/{scalable,256x256}/apps/`, usually `~/.local/share/icons`), only if
they are missing or different (`backend/selecta/desktop_icon.py`; see
[privacy.md](privacy.md#what-selecta-writes-and-where)). Before the first start the file manager
shows the generic icon; from the first start on, the logo. No command needed. With pip/pipx
nothing is copied at start-up: the same two files are copied from the installed package into the
icon theme only when you add Selecta to the applications menu (Add to menu, Settings or
`selecta --install-launcher`), just before the menu entry is written. The smoke test
checks the icon embedded in `selecta.exe` (every image of the `.ico`), the `.app` icon (equal to
`selecta.icns`) and, on Linux, the files next to the executable and the copy in the theme; the
SHA-256 of the logo is in the build summary (`icon_sha256`). PyInstaller does not cross-compile:
each system is built on its own runner. The values declared for each executable (runner, Python,
minimum macOS, glibc) live in a single file, **`packaging/targets.py`**; the smoke test checks that
the real values of the bundle match and a test checks that the workflow uses the same runners and
Python.

| File | Runner | Requirements | Bundled Python | rawpy / LibRaw |
| --- | --- | --- | --- | --- |
| `selecta-<v>-windows-x64.zip` | `windows-2025` | Windows 10/11 64-bit | 3.14.10 | 0.28.0 / 0.22.2 |
| `selecta-<v>-macos-arm64.tar.gz` | `macos-15` | **macOS 15+** (Apple Silicon) | 3.14.10 | 0.28.0 / 0.22.2 |
| `selecta-<v>-macos-x86_64.tar.gz` | `macos-15-intel` | **macOS 14+** (Intel) | **3.13.17** | **0.25.1 / 0.21.4** |
| `selecta-<v>-linux-x64.tar.gz` | `ubuntu-22.04` | **glibc 2.35+** (Ubuntu 22.04+, Debian 12+, Fedora 36+) | 3.14.10 | 0.28.0 / 0.22.2 |

**Python: same patch, 3.14.10.** `setup-python` receives the exact patch
(`check-latest: false`). Python 3.12 and 3.13 are in "security fixes only" mode: new patches are
released only as source, and setup-python has Windows and macOS builds of 3.12 only up to 3.12.10
and of 3.13 up to 3.13.17 (as of 28/11/2026, actions/python-versions manifest). With 3.12 the
executables would have had different patches (3.12.10 on Windows/macOS, 3.12.16 on Linux). 3.14.10
has builds for every system and is in full maintenance until October 2027. **Declared exception:**
macOS Intel uses **3.13.17**, because rawpy 0.25.1 (the only one with macOS x86_64 wheels) has no
wheels for Python 3.14. The package still supports Python 3.12+; CI runs the whole suite on 3.12
and on 3.14.10, and the Docker image uses 3.14.10 too. The Python version of each binary appears
in `selecta --version` ("selecta 1.0.0rc2 (Python 3.14.10)"), in the workflow's build summary
(job summary and `build-<system>.json`) and in the release notes; the smoke test compares it with
the declared one and the release notes stop if the three main systems do not match.

**Minimum macOS: 15 on Apple Silicon, 14 on Intel.** On Intel it is imposed by numpy 2.5.5 and
opencv-python-headless 5.0.0.93 (`macosx_14_0_x86_64`). On Apple Silicon the arm64 wheel of
**opencv-python-headless 5.0.0.93** (and also 4.13 and 4.14) embeds 99 libraries from a Homebrew
FFmpeg, including **x264, x265, libpostproc, rubberband and vidstab, all GPL**: the arm64
executable would have become a GPL work. The only arm64 wheel without GPL libraries is
**5.1.0.95** (16 libraries), which requires macOS 15. Decision: OpenCV 5.1.0.95 **only on macOS
arm64** (marker in the lock), 5.0.0.93 elsewhere, and therefore **macOS 15 (Sequoia)** as the
minimum for arm64. The local analysis metrics with the two versions match:
`scripts/confronta_metriche_opencv.py` compares them on the sample photos with declared
tolerances (sharpness ±2%, motion and agreement ±0.02, brightness and exposure ±0.002, perceptual
hash ≤ 2 bits, identical classification). Locally on Linux: identical values on all 9 photos; CI
repeats the comparison on macOS arm64 (job "opencv-metrics"). Supporting macOS 13 would require
forcing wheels different from the lock for a macOS version Apple no longer updates. The smoke test
reads the Mach-O load commands (`LC_BUILD_VERSION` / `LC_VERSION_MIN_MACOSX`) of every library in
the bundle (`packaging/binaries.py`, only the slice of the right architecture in "fat" binaries)
and fails if the maximum is not exactly the declared one.

**Format: folder ("onedir"), not a single file.** Each archive contains a folder with `selecta`
(`selecta.exe`), `_internal/`, `LICENSE.txt` and `THIRD_PARTY_LICENSES.txt`. The single file
("onefile") extracts about 260 MB into a temporary folder at every start (slow, especially on
Windows with antivirus software) and creates two processes (bootloader and Python): if the
bootloader is killed, Python and the RAW child process may stay alive. The folder is a single
process and starts immediately; in addition LibRaw stays a separate, replaceable file, as the LGPL
requires. Switching to a single file only needs a change in the spec.

**Linux: tar.gz, not AppImage.** AppImage requires FUSE 2 (`libfuse2`), which Ubuntu 22.04 and
later no longer install by default: for many users it would not start. It is designed for
graphical apps with desktop integration, while Selecta is a server with its interface in the
browser. The tar.gz extracts and runs anywhere the required glibc is present.

**Minimum glibc.** The glibc of a Linux executable depends on the system it is built on: locally,
on Fedora, the same build required glibc 2.38 for the bundled `libstdc++`. It is therefore built on
the oldest available runner, `ubuntu-22.04` (glibc 2.35), and the smoke test checks that the
maximum among the included files is exactly 2.35 (`packaging/binaries.py`). The wheels require at
most glibc 2.28 (manylinux_2_28). Also tested locally with a build in an `ubuntu:22.04` container
and Python 3.14.10: glibc 2.35.

`ubuntu-22.04` is deprecated since 17/09/2026 and will no longer be supported from 17/04/2027
(brownouts from March 2027). Before then the build must move into an `ubuntu:22.04` container (for
example with the Python managed by uv, as in the local test). With `ubuntu-24.04` the minimum
glibc would rise to 2.39.

**macOS Intel.** The `macos-15-intel` runner is currently the only standard Intel runner used; the
runner-images README also lists `macos-26-intel`. **To re-evaluate: the Intel runner may be
retired; check the official GitHub runner-images page
(<https://github.com/actions/runner-images>) before every release.** rawpy publishes no x86_64
wheels since 0.26 (January 2026): on macOS Intel **rawpy 0.25.1 (LibRaw 0.21.4)** is used, locked
with a platform marker, and therefore Python 3.13.17. Consequence: RAW files from cameras newer
than LibRaw 0.21 may not be readable; JPEGs work. universal2 would not help, because the x86_64
part of rawpy is exactly what is missing. Alternatives when the runner or Python 3.13 are no longer
enough: arm64 only, or rawpy built from source.

**User data outside the executable's folder.** Configuration, database and cache live in the
`platformdirs` folder (see above). The smoke test hashes every file of the executable's folder
before and after two complete starts: nothing may change.

### Third-party licences

Every archive contains `THIRD_PARTY_LICENSES.txt`, generated after PyInstaller with
`packaging/third_party_licenses.py --bundle dist/selecta` from **what is really in the bundle**,
separately on each system:

- every native file (`.so`, `.dylib`, `.dll`, `.pyd`, the macOS `Python` binary, the executable)
  is attributed to a component: a Python package (files inside `numpy/`, `cv2/.dylibs/`,
  `pillow.libs/`… or copies with the same name at the root of `_internal`), CPython (libpython,
  `lib-dynload`, standard library `.pyd` modules), the PyInstaller bootloader or a **library copied
  from the system or from the Python installation**: OpenSSL 3, SQLite, zlib, bzip2, xz, libffi,
  libuuid, zstd, GCC runtime (libstdc++, libgcc_s), Microsoft runtime (VC++ and UCRT) —
  `SYSTEM_COMPONENTS`, with the official texts in `packaging/licenses/` (sources and SHA-256 in
  `packaging/licenses/SOURCES.md`);
- **if a file cannot be attributed, the build stops**; at the end of the file there is the
  "file → component" inventory, and the smoke test checks that every native file of the bundle is
  in it;
- for CPython there are its `LICENSE.txt` and the `Doc/license.rst` of the exact version (3.14.10
  and 3.13.17), with the licences of the software compiled into Python (expat, libmpdec, HACL*…);
- the pure Python packages (in the PYZ archive) are those of the runtime lock installed in the
  build environment, with the licence files of their wheels (numpy, Pillow and
  opencv-python-headless describe there the native libraries they embed: OpenBLAS, libjpeg,
  FFmpeg…; for rawpy the native libraries without their own file are listed separately).

Sorted output without dates: same bundle, same file (test
`test_licenze_di_terze_parti_dal_bundle_e_riproducibili`). The classification was tested on the
file lists of the four real bundles of a CI run: the only files that could not be attributed were
`libreadline`/`libtinfo`/`libncurses` and `psutil`, which are now excluded.

**Excluded from the bundle** (`packaging/selecta.spec`): the `readline` module
(`libreadline.so.8` is **GPL-3**; it brings `libtinfo`/`libncurses` along), `curses` and `psutil`
(pulled in by `numpy.testing`, Selecta does not use it). Checked in the local build in
`ubuntu:22.04`: no `readline`, `tinfo` or `psutil` file in the bundle, no library linking to them
(`ldd`), the app starts and passes the smoke test. **GPL scan** (`packaging/binaries.py`,
`GPL_LIBRARIES`): the smoke test of every executable fails if the bundle contains a known GPL
library (x264, x265, libpostproc, rubberband, vidstab, xvid, fdk-aac, fftw, readline,
libbluray…).

**LibRaw** (checked on the official `COPYRIGHT` file): dual licence **LGPL 2.1 or CDDL 1.0**, at
the distributor's choice. Selecta, like rawpy, distributes it under the **LGPL 2.1**. When the
compiled library is included in a binary, the LGPL 2.1 (§4 and §6) requires:

1. the licence text and copyright notices: in `THIRD_PARTY_LICENSES.txt` (LGPL text from the rawpy
   wheel, `LICENSE.LibRaw`, and the notices of `COPYRIGHT`: dcraw, DCB/FBDD, X3F, DNG SDK);
2. that the user can replace the library: in "onedir" LibRaw is a separate file (`libraw_r.*` in
   `_internal`); the rest of Selecta is MIT and can be modified freely;
3. the **corresponding source**, attached or offered "from the same place" the binary is
   downloaded from: the Release job downloads the LibRaw archive **at the exact commit** of rawpy's
   `external/LibRaw` submodule (0.28.0 → `b93f6e45…`, LibRaw 0.22.2; 0.25.1 → `9646d776…`, LibRaw
   0.21.4), verifies its SHA-256 (`LIBRAW_SOURCES`) and attaches it to the Release
   (`libraw-<version>-source-<commit>.tar.gz`, also listed in `SHA256SUMS`).

The rawpy 0.28.0 and 0.25.1 wheels do **not** include LibRaw's GPL "demosaic packs"
(`rawpy.flags`): the script stops if they ever did. Other LGPL libraries included through the
wheels: FFmpeg in opencv-python-headless (licences in its `LICENSE-3RD-PARTY.txt`, copied into the
file). **OpenCV used only for images**: the Linux wheels of opencv-python-headless 5.0.0.93 also
embed OpenSSL 1.1.1k (out of support), which pip-audit does not see. Selecta uses only in-memory
decoding and filters (`imdecode`, `resize`, `GaussianBlur`, `Laplacian`, `Sobel`, `dct`): the test
`test_opencv_usato_solo_per_le_immagini` fails if the code uses any other OpenCV function (video,
network, `imread` from a path or URL, `dnn`…).

### RAW child process in the executables

`multiprocessing.freeze_support()` is the first statement (`packaging/selecta_entry.py` and
`selecta.cli.main`): the child ("spawn") relaunches the same executable, which recognises it. The
spec includes `rawpy` and `selecta.raw_child`, imported by name only in the child, and stops if
rawpy is missing.

| System | Child dies with the server | Memory limit | CPU limit |
| --- | --- | --- | --- |
| Linux | `PR_SET_PDEATHSIG` + guard thread | `RLIMIT_AS` | `RLIMIT_CPU` |
| Windows | **Job Object** (`KILL_ON_JOB_CLOSE`) + guard thread | **Job Object** (`ProcessMemoryLimit`, committed memory) | none (the parent's time limit) |
| macOS | guard thread | **none** enforced by the system: only LibRaw's estimate before development | `RLIMIT_CPU` |

The **guard thread** (`raw_child._watch_parent`) waits for the parent to end on the
multiprocessing "sentinel" (POSIX: the parent's pipe closing; Windows: the parent process handle)
and exits. Honest limit: if LibRaw's native code holds the GIL without releasing it, the thread
waits for that call to finish. On Linux and Windows the system mechanism is there anyway; on macOS
a child that keeps using CPU meanwhile is stopped by `RLIMIT_CPU`, one waiting for I/O finishes the
operation and then exits. On macOS `setrlimit(RLIMIT_AS)` returns no error but the system does not
enforce it: we do not present it as a limit. When the child starts, the log says which protections
are active (`raw.protection_summary`). The Job Object also forbids the child from starting other
processes (`ActiveProcessLimit = 1`). If it cannot be created, Selecta continues without it and
says so in the log.

### HTTPS connection to the providers: certificates and proxies

**Problem seen on Fedora 44 (KDE) with the Linux executable:** the key test in Settings always
failed with "Network error", even with a working network. Reproduced without real keys, with
made-up keys:

| Version | Anthropic | OpenAI | Gemini |
| --- | --- | --- | --- |
| CI executable on Fedora 44 | `network` | `network` | `network` |
| package in a venv (Fedora's Python) | `invalid_key` (401) | `invalid_key` | `invalid_key` |

Cause: the Python bundled in the executable carries the OpenSSL 3.0.2 of the build machine
(Ubuntu 22.04), which looks for CAs in `/usr/lib/ssl/cert.pem` and `/usr/lib/ssl/certs`. On Fedora
those paths do not exist, so no CA is loaded and every HTTPS connection fails with
`SSLCertVerificationError`, which used to be classified as `network`. Setting
`SSL_CERT_FILE=/etc/pki/tls/certs/ca-bundle.crt` could not work: on Fedora 44 that file no longer
exists (the bundle is `/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem`, with the link
`/etc/ssl/certs/ca-certificates.crt`). With a file that exists, the CI executable answers
`invalid_key`. The other hypotheses were ruled out:
- proxy: no `*_PROXY` variable on the machine;
- missing modules: `_ssl` and OpenSSL are in the bundle; the transport is `urllib`, without h2,
  SOCKS or brotli;
- headers: with the same `Authorization: Bearer` header the venv receives 401;
- timeout: the error is immediate.

**How it works now** (`providers/http.py`, no new dependency):
- `ssl_context()` uses OpenSSL's default paths (including `SSL_CERT_FILE` and `SSL_CERT_DIR`) when
  they exist. Otherwise it looks for the system CA bundle in known paths (`CA_FILES`, `CA_DIRS`:
  Debian/Ubuntu, Fedora/RHEL, openSUSE, Alpine/Arch, macOS `/etc/ssl/cert.pem`).
- The system CAs are used, not certifi: CAs added by you or your company are trusted too.
- Windows reads the system certificate store.

**Distinct errors** (Settings, AI evaluation and log), with texts in `frontend/src/texts.ts`:

| Type | When |
| --- | --- |
| `network` | no network, name not resolved (`gaierror`), connection interrupted |
| `certificate` | certificate cannot be verified (`SSLCertVerificationError`): missing CAs, wrong date on the computer, network that inspects HTTPS |
| `proxy` | proxy from `HTTPS_PROXY`/`HTTP_PROXY` down or refusing the tunnel (also 407); SOCKS proxy (`socks5://`), which `urllib` does not support |
| `timeout` | no answer in time (20 s for the test, 120 s for a batch) |
| `invalid_key` | the provider rejects the key (401) |
| `bad_response` | unexpected answer from the provider |

The log records the provider, the type and the exception class, never text, headers, URLs or
keys. Example: `API key test failed: provider=anthropic error=certificate
cause=SSLCertVerificationError`. The same applies to an AI evaluation that stops.

**Diagnosis**: `selecta --check-connection` (or with addresses) says where the CAs come from and,
for each provider, whether the HTTPS connection succeeds or the type of error. It makes a GET
without a key: any HTTP answer means reachable. Exit code 0 if everything answers, 1 otherwise.
The result also goes to `logs/selecta.log`, handy on Windows where the executable has no console.

**Other systems**:
- macOS: the bundled OpenSSL looks for CAs in its build folder. The fallback is
  `/etc/ssl/cert.pem`, the system roots maintained by Apple. CAs added only to the Keychain
  (corporate proxies) are not read: set `SSL_CERT_FILE`.
- Windows: system certificate store, including corporate CAs distributed by policy.
- Proxies on every system: the environment variables apply; on Windows and macOS also the system
  settings read by `urllib`. Not tested: proxies with NTLM or Kerberos authentication and PAC
  files, which `urllib` does not support.

### Smoke test (CI, every executable)

`packaging/smoke_test.py`, the same on the four runners. A failure blocks the Release.

1. Declared values (`--target`): `selecta --version` prints the tag version and the declared
   Python patch; minimum macOS (Mach-O) or maximum glibc equal to the declared ones; licence files
   present.
2. Start A with `--no-browser` on a free port and a temporary data folder. It checks
   `/api/health` with the tag version and the interface page. Then it imports sample JPEGs and DNG
   files: the import must finish without errors and with `raw_supported`, i.e. with rawpy/LibRaw
   included and the child working. Finally it stops with **Quit** (`POST /api/app/quit`; the
   `CTRL_BREAK` signal does not reach a Windows executable without a console): no process of the
   tree may remain (RAW child and multiprocessing resource tracker).
3. Start B: while 400 DNG files are being imported, as soon as the RAW child is alive, the server
   is **killed** (SIGKILL / TerminateProcess). The child must disappear by itself within 15
   seconds.
4. Start C **without arguments** (like a double-click), with `SELECTA_NO_BROWSER=1` (no browser is
   opened in CI) and shortened timings (2 s grace, page expired after 4 s): address from
   `instance.json`, `/api/health`; a second start exits with code 0 leaving the existing instance;
   the fake page sends heartbeats, the server stays up, then it says goodbye and the server quits
   by itself; no process left, `instance.json` deleted.
5. Start D without arguments: while 400 DNG files are being imported, Quit without confirmation
   gets 409; confirmed Quit immediately stops server and RAW child; no process left.
6. Start F (`--check-connection`) against a fake HTTPS server on 127.0.0.1 with the test CA of
   `tests/tls`, without real network:
   - the system CAs are found (never `none`);
   - the untrusted server gives `certificate`;
   - with `SSL_CERT_FILE` pointing to the test CA it answers 200;
   - a proxy that is down gives `proxy`.
   On Linux the same executable also runs in the `fedora:44` container, with the test CA among the
   system ones: this covers the certificate problem described above. The build summary records
   where the CAs come from (`certificates`).
7. The executable's folder (and on macOS `Selecta.app`, whose executable is used for every start,
   RAW child included: `--app`) is identical to before.
8. `--report build-<system>.json`: measured values (Python, rawpy, LibRaw, minimums) for the job
   summary and the release notes.

Tested locally only on Linux: build in an `ubuntu:22.04` container with Python 3.14.10, full smoke
test on Fedora (glibc 2.35 measured = declared). On Windows and macOS only CI tests it.

### Signing: unsigned executables

We have no signing certificate. The executables are **unsigned**; on macOS PyInstaller applies
only the "ad hoc" signature, mandatory on Apple Silicon, which identifies no one. On first start:

- **Windows (SmartScreen)**: "Windows protected your PC" → **More info** → **Run anyway**.
- **macOS (Gatekeeper)**: the first start is blocked. On **macOS 15 Sequoia and later** the old
  "right-click → Open" is no longer enough: open **System Settings → Privacy & Security** and
  choose **Open Anyway** next to the message about Selecta. On macOS 14: right-click (or
  Ctrl-click) on `Selecta.app` → **Open** → **Open**. Alternatively, in Terminal:
  `xattr -dr com.apple.quarantine Selecta.app` (from the extracted folder), with `-r` because the
  quarantine flag is on every file of the bundle.
- **Linux**: no warning.

**Apple notarisation** requires a paid Apple Developer account (99 USD/year) and is postponed. A
Windows certificate (OV/EV) has a similar cost and is postponed too. The instructions are also in
the notes of every Release (`packaging/release_notes.py`).

### Release and package publishing

Workflow `release.yml`, jobs in this order:

1. **`version`**: `packaging/version_check.py` reads the version from `pyproject.toml`,
   normalises it (PEP 440: `1.0.0-rc2` → `1.0.0rc2`), compares it with the tag and says whether it
   is a **pre-release** (aN, bN, rcN, devN). Formats other than `X.Y.Z[rcN]` stop the workflow.
2. **`executable`** (four systems, artifacts `executable-<system>`) and **`package`** (sdist and
   wheel with the frontend, artifact `python-package`). Each artifact contains the files
   **directly** (folder `uscita/`).
3. **`release`** (only on tags, only if the four smoke tests pass): `packaging/prepare_release.py`
   checks that exactly the four archives are there with their build summaries, that each contains
   `LICENSE.txt` and `THIRD_PARTY_LICENSES.txt`, downloads the LibRaw sources (SHA-256), writes
   `SHA256SUMS` and the notes; then `gh release create`, with `--prerelease` for rc tags. Tested
   locally on the real artifacts of a CI run: four archives, licences present, sources downloaded
   with SHA-256 ok, `SHA256SUMS` verified with `sha256sum -c`, notes complete.
4. **`testpypi`** (pre-release tags only) and **`pypi`** (final tags only): **Trusted Publishing**
   with `pypa/gh-action-pypi-publish` (pinned by SHA), `id-token: write` only in the job, no token
   or secret. An rc tag cannot reach PyPI: the job condition, `version_check.py --require-final`
   inside the job, the check on file names and the separate GitHub environment `pypi` (to which
   PyPI binds the trusted publisher).

To verify a download: `sha256sum -c SHA256SUMS --ignore-missing`. Permissions: `contents: read`
for the whole workflow; `contents: write` only for `release`, `id-token: write` only for
`testpypi` and `pypi`.

**Test without releasing.** The version in `pyproject.toml` is **`1.0.0rc2`**, the PEP 440 form of
the test tag **`v1.0.0-rc2`** (`version_check.py` treats them as equal). With that tag the Release
is marked "pre-release", the archives are named `selecta-1.0.0rc2-<system>.*` and the package goes
to **TestPyPI** (job `testpypi`); the `pypi` job does not start and, if it did, would stop at
`version_check.py --require-final`. Checked locally on 01/12/2026: `--tag v1.0.0-rc2` →
`version=1.0.0rc2 prerelease=true`; with `--require-final` → error; `/api/health` and
`selecta --version` show `1.0.0rc2`. After the test, delete the test Release and tag. On TestPyPI
an uploaded version cannot be uploaded again with the same number: for a second test use
`1.0.0rc3` in `pyproject.toml` and the tag `v1.0.0-rc3`.

**Final version** (after testing the rc):

1. in `pyproject.toml` set `version` to **`1.0.0`**, reinstall (`pip install -e .`) and commit
   (tests and CI green);
2. after the merge into `main`, create and push the tag **`v1.0.0`** on that commit
   (`git tag v1.0.0 && git push origin v1.0.0`);
3. with a tag without `rc`/`a`/`b`/`dev`, `version_check.py` gives `prerelease=false`: the GitHub
   Release is a normal one (not a pre-release) and **the `pypi` job runs**, publishing to the real
   PyPI after the manual approval of the `pypi` environment (the `testpypi` job does not start);
4. if the tag and `pyproject.toml` do not match (for example tag `v1.0.0` with the version still
   `1.0.0rc2`) the workflow stops at the first job, before building or publishing anything.

**One-time manual steps** (from the official documentation: docs.pypi.org/trusted-publishers and
the guide "Publishing package distribution releases using GitHub Actions" on
packaging.python.org):

1. **Accounts**: one on <https://pypi.org> and a separate one on <https://test.pypi.org> ("It's not
   the same as a regular PyPI account").
2. **New project → "pending publisher"**: on PyPI, in the account sidebar, "Publishing"
   (<https://pypi.org/manage/account/publishing/>): PyPI project name `selecta-photo`, owner
   `LeoFrizzy28`, repository `selecta-photo`, workflow `release.yml`, environment `pypi`, then
   "Add". Same on TestPyPI (<https://test.pypi.org/manage/account/publishing/>) with environment
   `testpypi`. A pending publisher **does not reserve the name** until it is used for the first
   upload. (For an existing project: "Your projects" → "Manage" → "Publishing".)
3. **GitHub environments**: in the repository, Settings → Environments, create `pypi` and
   `testpypi`. The guide asks for **manual approval** ("required reviewers") for `pypi`; it is not
   needed for `testpypi`. The security model also recommends tag protection rules (`v*`).
4. No tokens: if `PYPI_API_TOKEN` / `TEST_PYPI_API_TOKEN` were ever created, they are obsolete and
   should be revoked.

## What is tested and where

| Check | Locally (Linux) | CI only | Manual check still needed |
| --- | --- | --- | --- |
| Single version, `selecta`, free port, Origin | yes (tests) | also Windows and macOS | |
| Locks with hashes, pip-audit on every platform | yes | yes | |
| sdist + wheel with frontend, clean `pipx install` | yes | yes | |
| Docker (ro + export, port, user) | yes (podman) | yes (docker) | Docker Desktop on macOS/Windows |
| Linux executable + smoke test | yes (`ubuntu:22.04` container, Python 3.14.10, glibc 2.35) | yes (ubuntu-22.04) | an old distribution (Ubuntu 22.04) |
| Windows executable + smoke test, Job Object | no | **yes** | **PC without Python**, SmartScreen, real RAW files |
| macOS arm64 and Intel executables + smoke test (macOS 15 / 14 measured, no GPL) | only the Mach-O parser, with synthetic files | **yes** | Gatekeeper on Sequoia, real macOS 14, real RAW files, Intel Mac |
| Third-party licences and LibRaw sources | generation and download with SHA-256 | present in every archive | a human reading the file |
| Guard thread (macOS), Job Object and memory limit (Windows) | Linux only | **yes** (`tests/test_fase12.py`) | |
| Export to FAT32/exFAT | yes (mounted images) | | real SD card or USB stick, Windows/macOS |
| HTTPS to the providers: system CAs, distinct errors | yes (fake HTTPS server with test CA; reproduction with the CI archive's OpenSSL: `SSLCertVerificationError`, then 401 with a made-up key) | smoke test F on the four systems, on Linux also in `fedora:44` | key test in Settings on Fedora, macOS and Windows; networks with proxies |
| Browser opening with a cleaned environment (KDE) | yes (fake kde-open that fails with `_internal`; reproduction with the CI archive: `xdg-open` code 4) | smoke test E on Linux and macOS | double-click on KDE and GNOME with a real browser; Windows and macOS |
| Start without arguments, single instance, automatic quit, Quit | yes (tests with `python -m selecta`; smoke tests C/D on the Linux executable; `selecta.desktop` with `gio launch`, also from a folder with spaces) | Windows, macOS (`Selecta.app`), Linux: smoke tests C/D and `test_fase12_avvio.py` on the three systems | real double-click on every system, browser opening, closing the tab |
