# Scene grouping

Similar shots are gathered into **scenes** (groups). Grouping uses only data already computed:
the EXIF capture time read at import and the metrics of the local analysis (perceptual hash,
histogram, sharpness). It never reads the originals or the previews again.

## Rule

Photos are sorted by capture time (those without EXIF come after, sorted by name) and each one is
compared with the previous one. Two consecutive photos belong to the same scene if:

- **both have a capture time**: they are at most `time_gap_seconds` apart **and**, if visual data
  is available, they look alike (close perceptual hash **or** similar histograms). Without visual
  data (analysis not done yet) the time alone decides;
- **one of them has no capture time**: only the appearance decides; without visual data they stay
  separate.

The **recommended photo** of each scene is, provisionally, the sharpest one (sharpness from the
local analysis, already normalised for contrast); on a tie or without metrics, the first in time
order.

## Thresholds (`config.toml`, section `[grouping]`)

| Key | Default | Meaning |
| --- | --- | --- |
| `time_gap_seconds` | 10.0 | Maximum time between two consecutive shots of the same scene (minimum 1: EXIF time has one-second resolution) |
| `phash_max_distance` | 20 | Maximum Hamming distance (out of 64 bits) between perceptual hashes |
| `histogram_min_similarity` | 0.85 | Minimum similarity (0-1) between brightness histograms (intersection) |

If the file already exists without this section, the missing keys are added on first read
without touching your values and comments. For a fast burst of moving subjects you can raise
`phash_max_distance`; for slow scenes (landscapes) raise `time_gap_seconds`. The defaults are a
first estimate and may need tuning on your own shoots.

## Cache and manual changes

Groups are stored in the `groups` and `group_photos` tables. They are recomputed automatically
only when the data (photos or metrics) or the thresholds change: the fingerprint is in
`sessions.groups_key`. After the first **manual merge or split** (`sessions.groups_manual`), or
if decisions exist on the groups, automatic recomputation stops: your work is never lost. Photos
added later get a group of their own.

## API

| Endpoint | Purpose |
| --- | --- |
| `GET /api/sessions/{id}/groups` | Scenes in time order: `id`, `index`, `start`, `end`, `count`, `recommended_photo`, `photo_ids` |
| `POST /api/sessions/{id}/groups/merge` | Body `{"group_ids": [..]}` (at least two different ones): merges them into the group with the lowest id |
| `POST /api/sessions/{id}/groups/{gid}/split` | Body `{"photo_ids": [..]}`: the given photos (of the group, not all of them) become a new group |

Merge and split answer with the updated list. The whole router requires `require_same_origin`
(cross-site requests = 403). Ids out of range = 422; groups or photos of another session =
404/400.
