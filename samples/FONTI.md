# Foto di esempio: provenienza e licenza

Le foto di `samples/photos/` servono ai test (`tests/test_fase12.py`), al test di fumo degli
eseguibili (`packaging/smoke_test.py`) e al README. **Non sono foto dell'utente né del progetto**:
vengono da Wikimedia Commons e sono tutte rilasciate dai loro autori con **CC0 1.0** (dedica al
pubblico dominio, <https://creativecommons.org/publicdomain/zero/1.0/>), verificata il
28/11/2026 sia nei dati strutturati del file (P275 = CC0) sia nel modello della pagina
(`{{self|cc-zero}}`). CC0 non richiede attribuzione: la riportiamo comunque per trasparenza.

Le serie sono scelte perché formano scene vere (stessa fotocamera, scatti a pochi secondi o
minuti di distanza) e non ritraggono persone.

| File | Originale su Wikimedia Commons | Autore | Licenza | SHA-1 dell'originale |
| --- | --- | --- | --- | --- |
| `cigni_01.jpg` | [Cygnus olor Muromets island1.jpg](https://commons.wikimedia.org/wiki/File:Cygnus_olor_Muromets_island1.jpg) | Аимаина хикари | CC0 1.0 | `8f205f01da8c7597ccad0ebc5535ed6a831254db` |
| `cigni_01_mosso.jpg` | derivata da `cigni_01.jpg` (vedi sotto) | Аимаина хикари | CC0 1.0 | `8f205f01da8c7597ccad0ebc5535ed6a831254db` |
| `cigni_02.jpg` | [Cygnus olor Muromets island2.jpg](https://commons.wikimedia.org/wiki/File:Cygnus_olor_Muromets_island2.jpg) | Аимаина хикари | CC0 1.0 | `6a6bafecea526bf91f265f9363a1d74c007bb0c1` |
| `cigni_03.jpg` | [Cygnus olor Muromets island4.jpg](https://commons.wikimedia.org/wiki/File:Cygnus_olor_Muromets_island4.jpg) | Аимаина хикари | CC0 1.0 | `71a4b90f8ed2bcb3a627a5e8e2cab3edd771981b` |
| `cigni_04.jpg` | [Cygnus olor Muromets island5.jpg](https://commons.wikimedia.org/wiki/File:Cygnus_olor_Muromets_island5.jpg) | Аимаина хикари | CC0 1.0 | `af0697333c0b7bcbee80e83f2f29c879fb0c9bd6` |
| `cigni_05.jpg` | [Cygnus olor Muromets island7.jpg](https://commons.wikimedia.org/wiki/File:Cygnus_olor_Muromets_island7.jpg) | Аимаина хикари | CC0 1.0 | `7275794a8ef16806b3bbb333f126079382f6d04f` |
| `gabbiano_01.jpg` | [Wikicommons seagull 4a103 rrt877.jpg](https://commons.wikimedia.org/wiki/File:Wikicommons_seagull_4a103_rrt877.jpg) | RRT877 | CC0 1.0 | `28db46eb04aea3d3bf86e8006ca8d2d9cdda27a1` |
| `gabbiano_02.jpg` | [Seagull 4A103.jpg](https://commons.wikimedia.org/wiki/File:Seagull_4A103.jpg) | RRT877 | CC0 1.0 | `1d470e135d92dfc3ae43d68a080b720235ac7f92` |
| `gabbiano_03.jpg` | [Seagull 4A103 2.jpg](https://commons.wikimedia.org/wiki/File:Seagull_4A103_2.jpg) | RRT877 | CC0 1.0 | `ce594211e4d4f634526ce5c28049d838cf0901bf` |

## Modifiche rispetto agli originali

- Riduzione con Pillow (LANCZOS) a **1600 px** sul lato lungo, JPEG qualità 85, per tenere il
  repository leggero (circa 1,7 MB in tutto).
- EXIF conservati (fotocamera, data e ora di scatto: servono al raggruppamento in scene), tranne
  le **coordinate GPS**, tolte dalle foto dei cigni.
- `cigni_01_mosso.jpg`: `cigni_01.jpg` con un mosso orizzontale simulato (media su 31 pixel,
  OpenCV `filter2D`), per mostrare il rilevamento del mosso. Stessi EXIF dell'originale.

Le modifiche sono rilasciate anch'esse con CC0 1.0. Per aggiungere una foto: solo licenze CC0 o
pubblico dominio verificate sulla pagina d'origine, niente persone riconoscibili, una riga in
questa tabella (il test `test_ogni_foto_di_esempio_ha_provenienza` lo controlla).
