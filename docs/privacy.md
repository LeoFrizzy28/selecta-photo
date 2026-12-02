# Privacy

Selecta runs on your own computer. The server listens only on `127.0.0.1`, so other devices on
your network cannot reach it, and the interface is a page in your own browser. There is no
account, no telemetry, no analytics, no crash reporting and no update check.

## What leaves your computer

Only when you start an **AI evaluation** with a cloud provider, and only to **the provider you
chose** in Settings (Anthropic, OpenAI or Google Gemini):

- **reduced previews** of the candidate photos, about **1024 px** on the long side, JPEG. The
  originals (JPEG or RAW) are never sent, and nor are full-size images;
- the **prompt text**: the genre profile, the rigor level and the photos numbered 1…n. It never
  contains file names, folder names or paths;
- if taste learning is on (the default), short **text examples** of your past corrections: the
  AI's score, defects and note, and whether you kept or rejected the photo. Never photos, file
  names or paths. Notes written by a local model (Ollama) are never sent to a cloud provider. See
  [xmp-and-learning.md](xmp-and-learning.md#taste-learning);
- your **API key**, in the request header that authenticates you to that provider.

What the provider does with this data is governed by that provider's terms and privacy policy,
not by Selecta. Before evaluating, the interface shows a cost estimate; nothing is sent until you
press "Continue".

With **Ollama** the same previews and text go to the Ollama address you configured. The default
is `http://127.0.0.1:11434`, on your own computer. An address on another machine must be
confirmed explicitly, because the previews would then travel over your network.

Other network connections:

- **Testing the key** in Settings sends one small request to the chosen provider.
- `selecta --check-connection` makes a plain HTTPS GET, **without any key**, to the providers'
  addresses (or to the addresses you give it) to diagnose network, certificate or proxy problems.

Without a provider, Selecta works fully offline: local analysis, scene grouping, review, export
and XMP files need no network.

## Where your API key is stored

- Only in `config.toml`, in your user data folder (see below), with permissions restricted to
  your user (0600 on Linux and macOS), written atomically.
- Never in the repository, the database, the logs, API responses, error messages, exported files,
  XMP files or the statistics report.
- With Docker, `config.toml` lives in the data volume you mount; the image contains no
  configuration.

If you think your key has been exposed, revoke it on the provider's website and enter a new one.

## What the logs contain

`selecta.log`, in the `logs` subfolder of the data folder, rotating (1 MB × 3 files):

- start, address and stop messages, warnings and errors (including the web server's);
- for a failed provider request: the provider, the error type and the exception class, for
  example `API key test failed: provider=anthropic error=certificate
  cause=SSLCertVerificationError`.

It never contains:

- API keys (a secret filter removes them);
- paths of photos or folders: every word containing `/` or `\`, and every quoted text containing
  one, is replaced by `[PATH]`, tracebacks included;
- individual HTTP requests, or the text, headers or URLs of requests to the providers;
- the provider's error responses.

The log stays on your computer; Selecta never sends it anywhere.

## What Selecta writes, and where

### The data folder

| System | Default location |
| --- | --- |
| Windows | `%LOCALAPPDATA%\Selecta` |
| macOS | `~/Library/Application Support/Selecta` |
| Linux | `~/.local/share/Selecta` (or `$XDG_DATA_HOME/Selecta`) |

You can choose another folder with `--data-dir` or the `SELECTA_DATA_DIR` variable. It contains:

- `config.toml`: settings, thresholds and your API key;
- `selecta.db`: sessions, photo metadata (capture date, camera, lens, exposure), analysis
  results, groups, your decisions, AI results and the AI request log (tokens and cost);
- `cache/previews/`: the reduced previews (about 1024 px);
- `logs/selecta.log`: the log described above;
- `instance.json` and `selecta.lock`: address and process id of the running instance;
- optionally, files you add yourself: `profiles/*.toml` and `pricing.toml`.

**Deleting a session** removes its database rows and the cached previews no other session uses.
It never touches your photo folder. To remove everything Selecta stores, delete the data folder.

### Your photo folder

Selecta **never modifies, moves, renames or uploads your original photos**. In your photo folder it
writes only in `Selecta_selection` and XMP files, and only when you ask it to:

- **Export** writes copies (or hard links) of the kept photos into the `Selecta_selection`
  subfolder, optionally with a text list and a CSV file. See [export.md](export.md).
- **"Write XMP files"** writes small `.xmp` sidecar files (stars and a colour label) next to the
  photos of the session and next to the exported copies. An XMP file written by another program is
  never overwritten. See [xmp-and-learning.md](xmp-and-learning.md).

Both write through a hidden temporary file (`.selecta-tmp-…`) in the same folder, renamed when
complete. Deleting a session does not remove `Selecta_selection` or the XMP files: they are yours.

### Outside the data folder: Linux icon and menu entry

On Windows, macOS and in Docker, Selecta writes nothing outside the data folder and your photo
folder. On Linux it writes **exactly these files** in your home, and nothing else:

| File | When | How to remove it |
| --- | --- | --- |
| `~/.local/share/icons/hicolor/scalable/apps/io.github.leofrizzy28.selecta.svg` | at every start of the standalone executable (only if missing or different); with pip/pipx only with `--install-launcher` / Add to menu | delete it by hand |
| `~/.local/share/icons/hicolor/256x256/apps/io.github.leofrizzy28.selecta.png` | same | delete it by hand |
| `~/.local/share/applications/selecta.desktop` | **only with your consent**: "Add to menu", Settings → General → Applications menu → Add, or `selecta --install-launcher` | Settings → General → Applications menu → Remove, `selecta --uninstall-launcher`, or delete it by hand |

(`~/.local/share` is replaced by `$XDG_DATA_HOME` when that variable is set to an absolute path.)

#### The icon

The **standalone Linux executable** (not Docker) installs its icon into your icon theme so that
`selecta.desktop` and the file manager show the Selecta logo. At **every start**
(`backend/selecta/desktop_icon.py`) it copies two files from the extracted archive. With the
**pip/pipx package** nothing is copied at start-up: the same two files, shipped inside the package,
are copied only when you add Selecta to the applications menu (`--install-launcher`, "Add to menu"
or Settings), just before the menu entry is written:

- `selecta.svg` → `~/.local/share/icons/hicolor/scalable/apps/io.github.leofrizzy28.selecta.svg`
- `selecta.png` → `~/.local/share/icons/hicolor/256x256/apps/io.github.leofrizzy28.selecta.png`

(`~/.local/share` is replaced by `$XDG_DATA_HOME` when that variable is set to an absolute path.)
A file is written only if it is missing or different from the one in the archive (or package), through a
temporary file in the same folder that is then renamed. If the copy fails, a warning is logged and
Selecta starts anyway. These two files are not removed automatically; you can delete them by hand
at any time.

#### The applications menu entry

Written only after you agree (`backend/selecta/launcher.py`). It is a standard desktop entry with
`Name=Selecta`, the icon name above, `Exec=` with the **absolute path** of the `selecta` you are
running (the standalone executable next to `_internal`, or the pip/pipx script), and the line
`X-Selecta-Launcher=true` that marks it as created by Selecta. The path is computed by the server
itself, never taken from the page. Selecta refuses to write the entry, and writes nothing, if
that executable (or any folder containing it) sits in a shared temporary folder such as `/tmp`,
`/var/tmp` or `/dev/shm` (folders with the sticky bit), belongs to another user (not you and not
root), or can be written by your group or by other users: anyone who could replace the file would
otherwise run their own program every time you click the menu entry. In that case move Selecta
to your home folder (for example `~/Applications`) and try again. A path containing `%` is also
refused, because some desktops do not load such an entry; rename the folder without `%`. The file
is written through a temporary file in the same folder
that is then renamed, with permissions 0644; if `selecta.desktop` there is a symbolic link Selecta
refuses and changes nothing. After writing or removing it, Selecta runs `update-desktop-database`
on that folder and `kbuildsycoca6` (or `kbuildsycoca5`) if they are installed, so the menu updates
at once; if they are missing or fail, nothing else happens. These are your system's own tools:
they refresh their usual caches (`mimeinfo.cache` in the applications folder, KDE's `ksycoca` in
`~/.cache`), exactly as when any other application is installed.

Your answer is saved in `config.toml` as `[app] launcher = "unasked" | "accepted" | "declined"`
(no other data). At start-up, if you accepted, Selecta checks the entry: if it still carries the
marker but points to an old path (you moved the folder), it is rewritten; if you deleted it,
Selecta does not recreate it and stops asking. Selecta removes or overwrites only an entry with
`X-Selecta-Launcher=true`: an entry you wrote yourself is left untouched. The log records only
"launcher installed", "launcher removed" or "launcher updated", without paths.

Apart from this, Selecta may start programs on your computer when you ask for it: your default
browser at start-up, your file manager with "Open folder", and a system notification if the browser
cannot be opened. These programs are looked up only in the absolute folders of your `PATH`
(never in the current folder). While a browser or notification program starts, its error output
goes to a temporary file named `selecta-browser-…` in your system's temporary folder (for example
`/tmp`), created readable only by you; Selecta reads its first line for the log and deletes the
file right after.

## Known limitations

- The local server listens only on `127.0.0.1`, but it **does not authenticate** who calls it.
  On a computer shared with other people, another local user account can reach it while it runs
  and use Selecta **as you, on any folder you can read**. They could:
  - browse your folders, create sessions and see the previews of any of your photos;
  - export selections and write XMP files in your photo folders;
  - delete your sessions;
  - start an AI evaluation that uses your paid API key;
  - add or remove the applications menu entry, or close the app.

  They can never read the key itself: no API returns it.
- For this reason, **do not use Selecta on a shared computer** (one where other people have their
  own user account and can log in at the same time, for example over SSH).
- A per-instance access token is planned for a future version.
