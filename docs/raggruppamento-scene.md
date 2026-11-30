# Raggruppamento per scene (Fase 5)

Gli scatti simili si raccolgono in **scene** (gruppi). Il raggruppamento usa solo dati già
calcolati: l'orario EXIF letto all'importazione e le metriche della Fase 4 (hash percettivo,
istogramma, nitidezza). Non rilegge mai gli originali né le anteprime.

## Regola

Le foto si ordinano per orario (quelle senza EXIF vengono dopo, in ordine di nome) e ognuna si
confronta con la precedente. Due foto consecutive stanno nella stessa scena se:

- **entrambe hanno l'orario**: distano al massimo `time_gap_seconds` **e**, se ci sono i dati
  visivi, si somigliano (hash percettivo vicino **oppure** istogrammi simili). Senza dati visivi
  (analisi non ancora fatta) basta l'orario;
- **una delle due non ha l'orario**: decide solo l'aspetto; senza dati visivi restano separate.

La **foto consigliata** di ogni scena è, provvisoriamente, la più nitida (nitidezza della Fase 4,
già normalizzata nel contrasto); a parità o senza metriche, la prima in ordine di orario.

## Soglie (`config.toml`, sezione `[grouping]`)

| Chiave | Predefinito | Significato |
| --- | --- | --- |
| `time_gap_seconds` | 10.0 | Distanza massima nel tempo tra due scatti consecutivi della stessa scena (minimo 1: l'orario EXIF si legge al secondo) |
| `phash_max_distance` | 20 | Distanza di Hamming massima (su 64 bit) tra gli hash percettivi |
| `histogram_min_similarity` | 0.85 | Somiglianza minima (0-1) tra gli istogrammi di luminosità (intersezione) |

Se il file esiste già senza questa sezione, le chiavi mancanti si aggiungono alla prima lettura
senza toccare i valori e i commenti dell'utente. Per una raffica veloce di soggetti in movimento
si può alzare `phash_max_distance`; per scene lente (paesaggi) conviene alzare `time_gap_seconds`.
I valori predefiniti sono una prima stima: vanno tarati con una uscita vera (prova C4).

## Cache e modifiche manuali

I gruppi stanno nelle tabelle `groups` e `group_photos`. Si ricalcolano da soli solo quando
cambiano i dati (foto o metriche) o le soglie: l'impronta è in `sessions.groups_key`. Dopo la
prima **unione o divisione manuale** (`sessions.groups_manual`) o se esistono decisioni sui
gruppi, il ricalcolo automatico si ferma: il lavoro dell'utente non si perde. Le foto arrivate
dopo ricevono un gruppo proprio.

## API

| Endpoint | Scopo |
| --- | --- |
| `GET /api/sessions/{id}/groups` | Scene in ordine di orario: `id`, `index`, `start`, `end`, `count`, `recommended_photo`, `photo_ids` |
| `POST /api/sessions/{id}/groups/merge` | Corpo `{"group_ids": [..]}` (almeno due diversi): li unisce nel gruppo con id più basso |
| `POST /api/sessions/{id}/groups/{gid}/split` | Corpo `{"photo_ids": [..]}`: le foto indicate (del gruppo, non tutte) diventano un nuovo gruppo |

Unione e divisione rispondono con l'elenco aggiornato. Tutto il router richiede
`require_same_origin` (richieste cross-site = 403). Id fuori intervallo = 422; gruppi o foto di
un'altra sessione = 404/400.
