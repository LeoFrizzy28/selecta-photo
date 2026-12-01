# Exporting the selected photos

`POST /api/sessions/{id}/export` copies (or hard-links) the kept photos into the
`Selecta_selection` subfolder of the imported folder. Together with the XMP files
([xmp-and-learning.md](xmp-and-learning.md)) it is the only place where Selecta writes into your
photo folder. Code: `backend/selecta/export.py`; the folder name is defined once, in
`backend/selecta/scanner.py` (`EXPORT_DIR_NAME`).

> Earlier test builds used a folder named Selecta_selezione; Selecta still ignores it when
> scanning and never modifies it.

## Which photos

A photo is kept if you kept it (`keep`) or, when you made no correction, if it is the AI's pick of
its group (without AI evaluation: the photo recommended by the local analysis). A `reject`
correction removes it. **"Your pick" replaces the AI's pick**: if you keep at least one photo in
a group, only the photos you kept are exported (the AI's pick stays only if you confirm it by
hand). A group can have several kept photos (all chosen by hand). A group you have not reviewed
exports the AI's pick. The rule lives in `decisions.review_state` and is the same for export,
statistics and the session list.

**Decisions** are stored in the `decisions` table: one row per photo and source.
`source = 'user'` is your correction; `source = 'ai'` is a snapshot of what the AI (or the local
analysis) had chosen, saved the first time you correct that group. `group_id` is informational
only: decisions follow the photo and survive merges and splits. While decisions exist, groups are
no longer recomputed automatically.

## Request

```json
{ "mode": "copy" | "hardlink", "structure": "single" | "scenes", "text_list": false, "csv": false, "raw_only": false }
```

Missing fields use the values of `[export]` in `config.toml`. No path ever comes from the
request.

## Safety rules

- **Destination**: `<session folder from the database>/Selecta_selection`. If it exists and is a
  symbolic link (or a Windows junction) → 409 `destination_is_symlink`. The folder is opened with
  `O_NOFOLLOW` and every operation uses that descriptor (`dir_fd`): a swap after the check cannot
  lead outside. Where `dir_fd` is not available (Windows), paths are used: the folder stays open
  with a handle without `FILE_SHARE_DELETE` (while the export runs it cannot be renamed, moved or
  replaced, not even through its parent folders) and before every operation Selecta checks that
  the path still leads to the same folder (device, inode, resolved path, no link or junction). If
  it changed, the export stops: 409 `destination_changed`, nothing written outside. This branch is
  tested on Linux by forcing it; it has not been tested on a real Windows machine.
- **Sources**: regular files, not symbolic links; the resolved path must be inside the session
  folder and outside `Selecta_selection`; opened read-only with `O_NOFOLLOW` and `O_NONBLOCK` (a
  FIFO put in place of the photo does not block the export: it is rejected as `source_changed`)
  and identity check (device and inode). Otherwise the file is skipped and listed in `rejected`
  with a fixed reason (`source_is_symlink`, `source_outside_folder`, `source_missing`, ...).
- **Names**: only the original base name (names with separators, control characters such as
  newline and tab, `.`/`..`, longer than 255 bytes or with the temporary-file prefix are rejected:
  `unsafe_name`). With the per-scene structure the subfolders are `scene-001`, `scene-002`, ...
  (prefix in `[export] scene_folder_prefix`, only letters, digits, `-`, `_`): never text from the
  user or the AI. A prefix already saved in your `config.toml` (for example `scena`, the default
  of earlier test builds) keeps working.
- **No overwriting**: exclusive creation (`O_EXCL`, `os.link` that fails if the name exists),
  never "check then write". Name already present: identical (size and SHA-256) → skipped;
  different → `name_1.jpg`, `name_2.jpg`, ... (up to `max_name_suffix`). Running the export again
  creates no duplicates (a suffixed file already written is also recognised as identical).
- **Atomic copy**: the data is written to a temporary file in the same folder
  (`.selecta-tmp-…`), `fsync`ed, then published with `os.link` only when the copy is complete. On
  error the temporary file is removed: no partial file ever has the final name. The copy keeps the
  original's modification time. Only if `os.link` reports that the file system has no hard links
  (FAT/exFAT: `EPERM`, `EOPNOTSUPP`, `ENOSYS`; on Windows errors 1 and 50) does publishing fall
  back to check + `os.rename`, with a minimal race window (on Windows `os.rename` never
  overwrites); any other error fails that file (`write_failed`). After a crash or power loss a
  temporary file `.selecta-tmp-<16 hex digits>` may remain: the next export removes it (only
  regular files with that exact name, in `Selecta_selection` and in the `scene-NNN` subfolders).
  For this reason only one export at a time runs per folder, even across sessions.
- **Hard links**: `os.link(..., follow_symlinks=False)` to the originals; after linking, Selecta
  checks that the created name really is that inode (otherwise it is removed and rejected). If
  linking fails (other disk, file system without links, permissions) Selecta falls back to
  copying and the response has `fallback_copy: true` and `fallback_copy_files: n`.

### Hard links: what to know

- A hard link **is not a copy**: it is the same file under a second name. It takes no extra
  space, but if a program modifies it *in place* (some metadata editors, tools that rewrite EXIF
  in the same file) the original changes too. Lightroom, darktable and other non-destructive
  editors do not touch the file (edits go to a catalog or an XMP). When in doubt use copying,
  which is the default.
- Hard links work only on the **same disk** and on file systems that support them (ext4, btrfs,
  APFS, NTFS). On **FAT32 and exFAT** (memory cards, many USB sticks and external disks) and
  towards another disk they do not exist: Selecta falls back to copying and says so
  (`fallback_copy`).
- Tested on real file systems (64 MB images mounted with udisks on Fedora): with
  `--mode hardlink` both **exFAT** and **FAT32** answer `fallback_copy: true`, the exported files
  are identical to the originals (`cmp`), no `.selecta-tmp-…` files remain, and a second export
  recognises the file already present (`skipped_identical`) without overwriting. Same result in
  Docker, where `Selecta_selection` is a separate mount (another device). Script to repeat the
  test: `scripts/prova_esportazione.py`. Not yet tested on a real SD card or USB stick, nor on
  Windows or macOS.
- **Originals**: never moved, renamed, opened for writing or modified (tested with hash, mtime
  and size before and after).
- **List and CSV** (`Selecta_favorites.txt`, `Selecta_favorites.csv`): written in
  `Selecta_selection` with the same rules (identical → skipped, different → suffix). The CSV is
  UTF-8 with BOM, quotes commas and quotation marks, and is protected against formula injection:
  cells starting with `=`, `+`, `-`, `@` (also the full-width variants and after leading spaces),
  tab, CR or LF are prefixed with an apostrophe. Both files list the name under which the file
  really sits in `Selecta_selection` (with the `_1` suffix, if any; with the per-scene structure
  `scene-001/name.jpg`), never absolute paths.
- **Concurrency**: one export at a time per session and per folder: 409 `export_running` if the
  running operation belongs to the same session, 409 `folder_busy` if it belongs to another
  session on the same folder or on a parent or child folder (without paths). Deleting a session
  reserves it until the commit: an export starting at that moment receives 409.

## RAW files and RAW+JPEG pairs

- For a RAW photo the **RAW** is exported (copied or hard-linked), with the same safety rules as
  every other file (no overwriting, `_1` suffix on conflict, hard link with fallback to copying,
  symbolic links rejected, originals never modified).
- For a **RAW+JPEG pair** the companion JPEG is exported too, in the same folder (also with the
  per-scene structure). **The RAW and the JPEG always keep the same name** in
  `Selecta_selection` as well (Lightroom and darktable recognise the pair by name): on a conflict
  on either of them, the first free `_n` suffix is chosen for **both** (`IMG_1_1.CR2` and
  `IMG_1_1.jpg`); a file already present and identical counts as free, so running again creates
  no duplicates. A companion already exported is reused only with the same suffix as the RAW. The
  XMP files of the copies follow the final name of the RAW (`IMG_1_1.CR2.xmp`). The "RAW only"
  option on the Export page (shown only when the kept photos include pairs; default: both files).
  Request: `"raw_only": true`; preview: `GET …/export/preview?raw_only=true`.
- The companion JPEG goes through the same checks: if it was replaced by a link, has disappeared
  or is outside the folder, it is rejected (an entry in `rejected` with `"companion": true`) and
  the RAW is exported anyway.
- **One photo per pair**: `approved`, the TXT list, the CSV and the statistics count the pair
  once (the list shows the RAW's name). The response also has `companions` (companion JPEGs
  exported) and `raw_only`; the preview has `pairs` (kept photos with a companion) and
  `raw_only`. `files` and `written` count files.

See [raw.md](raw.md).

## Response

`ok`, `mode`, `structure`, `approved`, `written`, `linked`, `copied`, `skipped_identical`,
`renamed`, `fallback_copy`, `fallback_copy_files`, `failed` (per-file errors, fixed `reason`),
`rejected`, `lists`. A write error on one file does not stop the others: it goes to `failed` and
`ok` is `false`; running again completes the work. With no kept photos: 409 `nothing_to_export`
and the folder is not created.

`GET /api/sessions/{id}/export/preview?mode=...` reports how many files, how many bytes, whether
the folder already exists and how many files are on another disk (hard link not possible). It
writes nothing.

## Open folder

`POST /api/sessions/{id}/export/open` receives no path: it only opens the session's
`Selecta_selection` (xdg-open / open / `os.startfile`, launched as an argument list, never
through a shell). If the program is missing it answers `{"opened": false, "path": ...}` without an
error. 409 if the folder is missing or is a link.

## Deleting a session

`DELETE /api/sessions/{id}` deletes database rows (cascading) and the cached previews that no
other session uses; every file to delete must be in `<app data>/cache/previews`, be a regular
file and not a link. It never opens your photo folder: `Selecta_selection` and the XMP files stay
where they are. 409 if an import, local analysis, AI evaluation or export is running.

## Statistics

`GET /api/sessions/{id}/stats` (also the "JSON Report"): total, kept and rejected photos;
rejected photos by reason (each rejected photo has exactly one reason, in this order: `user`,
`blur` = blurry or motion-blurred, `clipped`, `duplicate`, `ai` = not chosen in its group);
requests, tokens and spend from the `ai_requests` table; time = from the creation of the session
to the last recorded activity (import, end of analysis or evaluation, AI request, correction,
export). `ai.local` is true if all requests went to Ollama; with no requests (evaluation entirely
from the cache) it follows the session's provider. The report contains only the folder name,
never absolute paths or keys.

## config.toml

```toml
[export]
mode = "copy"                # copy | hardlink (value proposed by the Export screen)
structure = "single"         # single | scenes
scene_folder_prefix = "scene"
max_name_suffix = 1000
hash_chunk_kb = 1024
max_decisions_per_request = 5000
```
