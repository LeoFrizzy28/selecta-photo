# Sample photos: origin and licence

The photos in `samples/photos/` are used by the tests (`tests/test_fase12.py`) and by the smoke
test of the executables (`packaging/smoke_test.py`); you can also use them to try Selecta (the
README points to them). **They are not photos of the user
or of the project**: they come from Wikimedia Commons and were all released by their authors under
**CC0 1.0** (public domain dedication, <https://creativecommons.org/publicdomain/zero/1.0/>),
verified on 28/11/2026 both in the file's structured data (P275 = CC0) and in the page template
(`{{self|cc-zero}}`). CC0 does not require attribution: we give it anyway for transparency.

The series were chosen because they form real scenes (same camera, shots a few seconds or minutes
apart) and show no people.

| File | Original on Wikimedia Commons | Author | Licence | SHA-1 of the original |
| --- | --- | --- | --- | --- |
| `cigni_01.jpg` | [Cygnus olor Muromets island1.jpg](https://commons.wikimedia.org/wiki/File:Cygnus_olor_Muromets_island1.jpg) | Аимаина хикари | CC0 1.0 | `8f205f01da8c7597ccad0ebc5535ed6a831254db` |
| `cigni_01_mosso.jpg` | derived from `cigni_01.jpg` (see below) | Аимаина хикари | CC0 1.0 | `8f205f01da8c7597ccad0ebc5535ed6a831254db` |
| `cigni_02.jpg` | [Cygnus olor Muromets island2.jpg](https://commons.wikimedia.org/wiki/File:Cygnus_olor_Muromets_island2.jpg) | Аимаина хикари | CC0 1.0 | `6a6bafecea526bf91f265f9363a1d74c007bb0c1` |
| `cigni_03.jpg` | [Cygnus olor Muromets island4.jpg](https://commons.wikimedia.org/wiki/File:Cygnus_olor_Muromets_island4.jpg) | Аимаина хикари | CC0 1.0 | `71a4b90f8ed2bcb3a627a5e8e2cab3edd771981b` |
| `cigni_04.jpg` | [Cygnus olor Muromets island5.jpg](https://commons.wikimedia.org/wiki/File:Cygnus_olor_Muromets_island5.jpg) | Аимаина хикари | CC0 1.0 | `af0697333c0b7bcbee80e83f2f29c879fb0c9bd6` |
| `cigni_05.jpg` | [Cygnus olor Muromets island7.jpg](https://commons.wikimedia.org/wiki/File:Cygnus_olor_Muromets_island7.jpg) | Аимаина хикари | CC0 1.0 | `7275794a8ef16806b3bbb333f126079382f6d04f` |
| `gabbiano_01.jpg` | [Wikicommons seagull 4a103 rrt877.jpg](https://commons.wikimedia.org/wiki/File:Wikicommons_seagull_4a103_rrt877.jpg) | RRT877 | CC0 1.0 | `28db46eb04aea3d3bf86e8006ca8d2d9cdda27a1` |
| `gabbiano_02.jpg` | [Seagull 4A103.jpg](https://commons.wikimedia.org/wiki/File:Seagull_4A103.jpg) | RRT877 | CC0 1.0 | `1d470e135d92dfc3ae43d68a080b720235ac7f92` |
| `gabbiano_03.jpg` | [Seagull 4A103 2.jpg](https://commons.wikimedia.org/wiki/File:Seagull_4A103_2.jpg) | RRT877 | CC0 1.0 | `ce594211e4d4f634526ce5c28049d838cf0901bf` |

## Changes from the originals

- Scaled with Pillow (LANCZOS) to **1600 px** on the long side, JPEG quality 85, to keep the
  repository light (about 1.7 MB in total).
- EXIF kept (camera, capture date and time: needed for scene grouping), except the **GPS
  coordinates**, removed from the swan photos.
- `cigni_01_mosso.jpg`: `cigni_01.jpg` with simulated horizontal motion blur (average over 31
  pixels, OpenCV `filter2D`), to demonstrate motion-blur detection. Same EXIF as the original.

The changes are also released under CC0 1.0. To add a photo: only CC0 or public domain licences
verified on the source page, no recognisable people, one row in this table (the test
`test_ogni_foto_di_esempio_ha_provenienza` checks it).
