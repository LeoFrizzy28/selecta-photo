# Local analysis thresholds

The local analysis computes four technical metrics on every preview, without AI and without
network: sharpness, motion blur, exposure and duplicates. The thresholds are in `config.toml`,
section `[metrics]`, in your user data folder (never in the repository).

- On first start Selecta creates `config.toml` with all the default values.
- If the file already exists and the `[metrics]` section or some keys are missing, Selecta adds
  them on first read with the default value. The keys you already wrote, the comments and the
  rest of the file stay identical. The file keeps permissions 0600 and is written atomically.
- After a change, restart the server.

There are two kinds of keys:

- **Thresholds** (applied when reading): change them and restart, and photos are reclassified
  immediately.
- **Measurement parameters** (applied during analysis): they change the stored numbers. They
  apply to photos analysed after the change; photos already analysed keep their previous values.

Every measurement is made on a greyscale image scaled to `analysis_size` px on the long side, so
it does not depend on the size of the preview.

## Sharpness ("Blurry")

Before measuring, contrast is normalised: levels between the 1st and the 99th percentile are
stretched to the full 0-255 range. This way a photo that is in focus but dark or underexposed is
not reported as blurry. Sharpness is the variance of the Laplacian computed tile by tile (8x8
grid), averaging the best tiles: what counts is the subject in focus, not the empty sky or the
blurred background of a portrait.

| Key | Default | Type | Meaning |
| --- | --- | --- | --- |
| `analysis_size` | 512 | measurement | Long side (px) of the image on which all metrics are computed (64-4096). |
| `blur_threshold` | 50.0 | threshold | Below this value the photo is "Blurry". Raise it to be stricter. Typical values: sharp photos 100-800, blurry below 40. |
| `sharpness_center_only` | false | measurement | If true, measure only the central area (useful when subjects are always in the centre). |
| `sharpness_center_fraction` | 0.5 | measurement | Share of the side used for the central area (0-1). |
| `sharpness_top_fraction` | 0.15 | measurement | Share of the sharpest tiles that are averaged (0-1). 1 = the whole photo. |
| `contrast_max_gain` | 10.0 | measurement | Maximum gain of the contrast normalisation (1-100). Limits noise amplification in almost flat images (fog, white wall). |

## Motion blur ("Motion blur")

Motion blur is measured on the fine detail (the image minus its blurred version), on a grid of
4x4 tiles. In each tile the edge energy in the weakest direction is compared with the one in the
strongest direction (ratio 0-1). Motion blur erases edges along the direction of movement, in
every tile with the same direction. Focus blur erases detail in all directions and does not count
as motion blur. A motion-blurred photo only gets "Motion blur", not also "Blurry".

| Key | Default | Type | Meaning |
| --- | --- | --- | --- |
| `motion_ratio_threshold` | 0.25 | threshold | Median min/max ratio below which the photo is motion-blurred. Raise it to flag slight motion blur too, with more false positives (thin parallel lines, façades). |
| `motion_direction_agreement` | 0.8 | threshold | Minimum agreement between tiles on the direction of the blur (circular mean of the angles, 0-1). |
| `motion_min_detail` | 4.0 | measurement | Minimum fine-detail energy for a tile to count: sky and smooth backgrounds are left out. |
| `motion_min_tiles` | 4 | measurement | Minimum number of valid tiles (1-16) to judge motion blur; with fewer tiles the photo is not judged. |

## Exposure ("Clipped", "Crushed shadows")

Read from the stored histogram, so all these keys are thresholds: they apply right after a
restart.

| Key | Default | Type | Meaning |
| --- | --- | --- | --- |
| `highlight_level` | 250 | threshold | Brightness (0-255) from which a pixel counts as clipped. |
| `shadow_level` | 25 | threshold | Brightness (0-255) up to which a pixel counts as a crushed shadow. 25 is about 10% of the range: a shadow this dark, in an 8-bit JPEG, has lost almost all recoverable detail. With the old value 5, very underexposed photos (everything between 0 and 30) were not flagged. |
| `clipped_fraction` | 0.08 | threshold | Above this share of clipped pixels (0-1) the photo is "Clipped". |
| `crushed_fraction` | 0.35 | threshold | Above this share of crushed shadows (0-1) the photo has "Crushed shadows". Lowering it also flags night photos and scenes with a lot of intentional black. |

## Duplicates ("Duplicate")

Two photos are close if their 64-bit perceptual hashes differ by at most
`duplicate_max_distance` bits and their 64x64 greyscale thumbnails differ at no point by more
than `duplicate_max_pixel_diff` levels. Groups follow complete linkage: a photo joins a group only
if it is close to every other photo of the group. Similar but different shots (subject moved, a
blurred or motion-blurred version of the same scene) are not duplicates.

| Key | Default | Type | Meaning |
| --- | --- | --- | --- |
| `duplicate_max_distance` | 4 | threshold | Maximum Hamming distance between the hashes (0-64). |
| `duplicate_max_pixel_diff` | 12 | threshold | Maximum difference (0-255) between the 64x64 thumbnails. JPEG recompressions of the same photo differ by 1-3 levels. |
