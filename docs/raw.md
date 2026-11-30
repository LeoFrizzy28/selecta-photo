# RAW files

Selecta handles RAW files **without developing them at full resolution**: to view, analyse and
evaluate a photo a preview of about 1024 px is enough, and almost every camera already stores one
inside the RAW. Code: `backend/selecta/raw.py` (server process) and
`backend/selecta/raw_child.py` (child process).

## Formats

CR2, CR3 (Canon), NEF, NRW (Nikon), ARW, SRF, SR2 (Sony), RAF (Fujifilm), ORF (Olympus/OM
System), RW2 (Panasonic), PEF (Pentax), DNG (Adobe, Leica, DJI, smartphones…). The extension is
compared case-insensitively (`photo.CR2`, `photo.cr2`, `photo.Cr2`). The scan still ignores
`Selecta_selezione`, hidden files, symbolic links and anything that is not a regular file (FIFOs,
devices).

## Optional dependency: rawpy

```bash
pip install "selecta-photo[raw]"     # from a source checkout: pip install -e ".[raw]" (or ".[dev,raw]")
```

The standalone executables and the Docker image already include RAW support.

**Why rawpy.** It is the Python interface to [LibRaw](https://www.libraw.org/), the free library
used by many raw developers to read the RAW files of almost every camera. A home-made extractor
would only work for TIFF-based formats (CR2, NEF, ARW, DNG, PEF…), not for CR3 (an ISO/MP4
container) or RAF, and would need updating for every new camera. rawpy wheels include a compiled
LibRaw: no compiler is needed.

**Python versions** (rawpy 0.28.0, LibRaw 0.22): wheels are available for **3.12, 3.13 and 3.14**
on Linux x86_64 (manylinux 2.28), Windows x86_64 and macOS arm64. CI installs the extra and runs
the RAW tests with the real LibRaw.

**macOS Intel:** since 0.26 (January 2026) rawpy no longer publishes wheels for macOS x86_64. On
that system only, the lock file and `pyproject.toml` use **rawpy 0.25.1 (LibRaw 0.21.4)**, through
a platform marker; everywhere else it is 0.28.0 (LibRaw 0.22.2). With LibRaw 0.21 some cameras
released after LibRaw 0.21 may not be readable (the file is reported as "RAW unreadable"; JPEGs
work). The RAW tests also pass with rawpy 0.25.1. rawpy 0.25.1 has no wheels for Python 3.14, so
the Intel Mac executable uses Python 3.13, and a pip/pipx install with `[raw]` on an Intel Mac
needs Python 3.12 or 3.13. The Intel macOS runner on GitHub may be retired: check the official
runner-images page before each release ([distribution.md](distribution.md)).

**Without rawpy** RAW files are still listed but appear among the skipped files with a message
saying that the optional RAW support is needed (code `raw_unsupported`; install it as shown
above). JPEGs work as before, including those that have a RAW with the same name (without rawpy no
pairs are formed). After installing rawpy just import the folder again: the JPEG imported on its
own becomes the companion of its RAW (one photo per pair).

**Lazy import.** The server never imports rawpy: it only checks that it is installed
(`importlib.util.find_spec`). rawpy is imported in the child process. With "spawn" the child
imports the `selecta` package and `selecta.raw_child` (standard library and Pillow); if the main
process is a script (tests, `scripts/misura_raw.py`) the child re-imports that too, and therefore
also loads the script's modules (for example `selecta.config`, `selecta.imaging`, `selecta.raw`).
Started with `python -m selecta`, the child loads neither the server nor the providers.

## Preview

1. **Embedded preview** (`rawpy.extract_thumb()`), if its long side is at least
   `[raw] min_preview_px` (800 px). It is the image the camera already developed: colours and lens
   corrections like the camera JPEG, and it takes a few hundredths of a second.
2. **Fallback**: if the embedded preview is missing, too small or larger than `max_preview_mb`,
   the child develops the RAW at **half resolution** (`postprocess(half_size=True)`: one pixel per
   2×2 square of the sensor, without interpolation), scales it to 1024 px and encodes it as JPEG.
   Before developing (`rawpy.imread` reads only the header) it checks that the half-resolution
   image fits `max_preview_mb` and that **LibRaw's estimated memory** fits `max_child_mb`: the
   whole raw buffer `raw_width × raw_height × 2` bytes (including the part outside the active
   area) plus the working image `iwidth × iheight × 8` bytes. A DNG declaring a huge sensor with a
   small active area is rejected this way (`raw_too_large`) before allocating. **Never full
   resolution development** (tests `test_criterio_2_*`). The fallback has no lens corrections or
   camera style (framing and colours may differ slightly from the embedded preview).
3. If developing fails but there was a small preview, that one is used (better than nothing).

The resulting JPEG (embedded or developed) is opened with Pillow **in draft mode** (decoding
already reduced by 1/2, 1/4 or 1/8) and becomes the cached preview just like for JPEGs
(`imaging.preview_from`). Pillow's limits against decompression bombs (`Image.MAX_IMAGE_PIXELS`)
stay active: Selecta never changes them. The RAW orientation (LibRaw's `sizes.flip`) is applied to
the embedded preview when it has no EXIF orientation of its own.

**Only the cached preview goes to the AI** (about 1024 px), as for JPEGs: the RAW is never sent
(test `test_nessun_raw_inviato_all_ai`).

## Isolation: child process

LibRaw is native code (C++) that parses complex binary files: a damaged or crafted file could
crash it, send it into an infinite loop or make it allocate a lot of memory. The child process
**isolates the server from crashes and hangs but is not a sandbox**: it has the same privileges as
the server (same user, can read the same files, including `config.toml`). Therefore:

- reading happens in a **child process** started with `multiprocessing` in **"spawn"** mode (a new
  process, not a copy of the server), **one file at a time** (lock);
- each request has a time limit (`[raw] timeout_seconds`, 30 s): if the child does not answer it
  is killed; if it dies (crash) a new one is started for the next file;
- in both cases the photo is reported as **"Preview unavailable"** (`raw_preview_unavailable`)
  among the skipped files, the import continues with the other files and the server never
  answers 500;
- **the child's own limits**, set at start-up before importing rawpy, which hold even if the
  server dies:
  - Linux: `prctl(PR_SET_PDEATHSIG, SIGKILL)`, the child dies with the server (even if the server
    is killed with SIGKILL or crashes); right after, it checks that the parent is still the
    expected one. **This does not exist on macOS and Windows**: on Windows the parent puts the
    child in a **Job Object** with "kill on job close", and the system terminates it when the
    server dies, even if killed (`winjob.py`); on every system a **guard thread** in the child
    waits for the parent to end on the multiprocessing "sentinel" and exits. On macOS the guard
    thread is the only mechanism: if LibRaw holds the GIL inside a native call, the thread waits
    for that call to finish, and a child that keeps using CPU meanwhile is stopped by
    `RLIMIT_CPU`;
  - Linux and macOS: `RLIMIT_CPU` per request (CPU time already used + 2 × `timeout_seconds`),
    `RLIMIT_CORE` at 0 (no core file); Linux: `RLIMIT_AS` = `[raw] max_child_mb` (macOS does not
    enforce it);
  - in the child numpy uses a single OpenBLAS thread: with one thread per core the address space
    would grow by about 44 MB per core and exceed the limit on machines with many cores;
  - Windows: no `rlimit`; the Job Object applies `ProcessMemoryLimit` = `[raw] max_child_mb`
    (*committed* memory, not address space like `RLIMIT_AS`: beyond the limit allocations fail
    and the photo is reported as "too large"), `ActiveProcessLimit` = 1 (the child cannot start
    other processes) and no error dialogs. No CPU limit: the parent's time limit remains. If the
    Job Object cannot be created (for example a parent job that does not allow nested jobs)
    Selecta continues without it and says so in the log;
  - when the first child starts, the server logs which protections are actually active, for
    example `RAW reader started (dies with server: guard thread; memory limit: NONE (RLIMIT_AS not
    enforced on macOS, ...))`: no system claims a limit it does not apply. Where a limit is not
    supported the child continues without it, without errors;
- **protocol**: the parent sends a JSON request (`send_bytes`); the child answers with a fixed
  header (`raw_child.REPLY`: signature, outcome, orientation, type, length) followed by the JPEG
  bytes. The parent reads it with `recv_bytes(max_preview_mb + margin)`: a larger answer is
  rejected from the header without reading it. Never pickle on data from the child. An answer
  that is too large, malformed or of an unexpected type: the parent closes the connection, kills
  the child, the photo is reported as "Preview unavailable" and the next file starts a new child;
- answers contain only fixed codes, never exception messages or paths; **the child's stdout and
  stderr go to `os.devnull`** (at descriptor level, with `dup2` on 1 and 2, and also
  `sys.stdout`/`sys.stderr`; the channel with the server is a separate Pipe), because LibRaw
  prints messages such as `<path>: Unexpected end of file` on its own: the server logs contain no
  paths;
- before passing the file to the child the server checks that it is a regular file (not a link,
  not a FIFO), not empty (`raw_empty`), within `max_file_mb` (`raw_too_large`) and that the
  resolved path is **inside the session folder** (as for export);
- **no race between check and open**: the child opens the RAW only once starting from the session
  folder, component by component (`dir_fd`, `O_NOFOLLOW | O_NONBLOCK`: no link followed, not even
  in intermediate folders, no blocking on a FIFO), checks with `fstat` that it is the same regular
  file the server saw (device and inode) and passes **that descriptor** to LibRaw
  (`/proc/self/fd/N` on Linux, `/dev/fd/N` on macOS). `rawpy.imread` with a file object is not
  used: it would read the whole RAW into memory. On Windows (no `dir_fd`) the file stays open
  while it is read and, without `FILE_SHARE_DELETE`, cannot be renamed or replaced; intermediate
  folders are checked only with the server's resolved path. Remaining limit on every system: the
  folders *above* the session folder are not protected (as for export);
- a file that LibRaw does not recognise (truncated, fake extension, text) is `raw_unreadable`;
- at the end of every import the child stops. When the **server stops** (Ctrl+C) the child is
  stopped *before* waiting for the running job (`terminate`, then `kill`): a stuck child no
  longer makes it wait `timeout_seconds`; the photo being read is redone when the import resumes.

Technical note: with "spawn" the child re-imports the parent's main module only if it is a
script; with `python -m selecta` and with the tests this does not happen (`__main__.py` is
protected by `if __name__ == "__main__"` anyway). The PyInstaller executables call
`multiprocessing.freeze_support()` as their first statement (`packaging/selecta_entry.py` and
`selecta.cli.main`): the child relaunches the same executable, which recognises it and runs only
the child. The CI smoke test checks this on every system by importing DNG files with the
executable.

## Metadata

Capture date, camera, lens, shutter speed, aperture and ISO, from these sources in this order
(missing fields are filled from the next sources):

1. **EXIF of the embedded preview**, read with the same code as for JPEGs
   (`imaging.meta_from_exif`). Note: LibRaw replaces the EXIF of the preview it extracts with its
   own (normalised make and model, for example "Nikon Z 6", date, ISO, shutter speed, aperture; no
   lens).
2. **Fallback: the RAW's TIFF/EXIF header** (CR2, NEF, ARW, DNG, PEF, ORF, RW2…), read in the
   server process with Pillow's TIFF parser (pure Python, no native code), limited to the first
   4 MB. Origin recorded as `raw_header` when the date comes from it.
3. **Fallback: the file's modification date**, flagged (`photos.meta_source = 'file_date'`): the
   interface shows the date with an asterisk and the note "Date from the file (no capture date in
   the metadata)".

A date before 1990 is not plausible for a RAW and is discarded (LibRaw writes date 0, i.e. 1970,
when the RAW has none).

## RAW+JPEG pairs

A RAW and a JPEG with **the same name** (without extension and case-insensitive: `IMG_1.CR2` and
`img_1.jpg`) **in the same folder** are **a single photo**: the RAW is the main file
(`photos.path`), the JPEG is the companion (`photos.companion_path`). The grid shows it once, with
the "RAW+JPEG" badge (just "RAW" for a RAW on its own).

**Preview and local analysis from the companion JPEG**, if present: it is an image already
developed by the camera, usually larger than the embedded preview, with full EXIF, and it does not
need the child process (faster and safer). Sharpness, exposure and grouping therefore reflect
what the camera produced. If the companion JPEG cannot be read, the RAW preview is used.

**Ambiguous cases are never merged silently.** Several RAW files with the same name and different
extensions in the same folder (`DUP.CR2` and `DUP.DNG`), or several JPEGs with the same name next
to a RAW (`photo.jpg` and `photo.JPEG`): each file stays a separate photo and the import reports
it with a notice ("N RAW files were not paired", code `raw_not_paired`; table `import_errors` with
`kind = 'notice'`: notices do not remove photos).

**Counts.** A pair is one photo everywhere: import total, folder estimate in New Session, grid,
statistics, list and CSV of the selected photos.

**JPEGs in MPO format.** Many `.JPG` files (DJI drones, some cameras) are "MPO": a JPEG with a
second frame. They are accepted (the first frame is used).

## Export and XMP

See [export.md](export.md#raw-files-and-rawjpeg-pairs) and
[xmp-and-learning.md](xmp-and-learning.md#raw). In short: the RAW is exported and, for pairs,
the JPEG too ("RAW only" option); the XMP always refers to the RAW (`photo.CR2.xmp` with
`naming = "full"`), never to the companion JPEG.

## config.toml

```toml
[raw]
max_file_mb = 1024      # a larger RAW is not opened (raw_too_large)
max_preview_mb = 64     # embedded preview and half-resolution image, in MB
min_preview_px = 800    # smaller embedded preview (long side) -> half_size development
timeout_seconds = 30    # time limit per file in the child process (child CPU: twice as much)
max_child_mb = 2048     # child memory (RLIMIT_AS, Linux; 1536-16384) and LibRaw estimate
```

**Why 2048 MB.** Measured with LibRaw 0.22 on real Canon EOS 77D CR2 and DJI DNG files: the child
starts at about 340 MB of address space (Python, Pillow, numpy, rawpy) and reaches about 545 MB
with the half_size development of a 24 MP CR2 (12 OpenMP threads). With 64 and 128 OpenMP threads
(machines with many cores) the peak rises to about 960 and 1470 MB. A 100 MP RAW needs about 1 GB
according to LibRaw's estimate. 2048 leaves room for all these cases and still stops a file that
asks for several GB. The minimum accepted is **1536**: 780–1260 MB of child address space
(numpy and libraries) were measured before reading any file, and a lower limit would make valid
RAW files fail too. Maximum 16384. On Windows the Job Object applies it as committed memory; on
macOS the system does not enforce `RLIMIT_AS` and only LibRaw's estimate before development
remains.

Exceeding the limit in the child becomes `MemoryError` → `raw_too_large`, or the death of the
child → "Preview unavailable": in both cases the import continues and the server does not go
down.

The section is added automatically to existing `config.toml` files.

## Database (schema 11)

- `photos.kind`: `'jpeg'` | `'raw'`; `photos.companion_path`: companion JPEG (or NULL);
  `photos.meta_source`: `'exif'` | `'raw_header'` | `'file_date'`; `photos.preview_source`:
  `'jpeg'` | `'companion'` | `'embedded'` | `'developed'`.
- `import_errors.kind`: `'error'` (skipped file) | `'notice'`.
- Index on `photos.file_hash`: a RAW already imported in another session reuses its preview and
  metadata without starting the child.

Rows from older databases become JPEGs (`kind = 'jpeg'`).

## Timing and testing with real RAW files

```bash
python scripts/misura_raw.py <folder_of_RAWs>                     # mean and maximum time
python scripts/misura_raw.py <folder> --min-preview 5000          # force the half_size fallback
python scripts/misura_raw.py <folder> --salva <output_folder>     # previews to look at
python scripts/misura_raw.py --sintetici 20                       # without real RAW files
```

The script uses the same code as the app (child process included), opens the RAW files read-only
and writes the previews to a temporary folder. The first file includes the start-up of the child
process.

**Manual check**: a folder with RAW files from at least two brands (ideally with some RAW+JPEG
pairs and a CR3 or RAF), imported from the interface; check that the previews are right (colours,
portrait/landscape orientation), that pairs appear once with "RAW+JPEG", then export (with and
without "RAW only") and write the XMP files; open `photo.CR2.xmp` in darktable.
