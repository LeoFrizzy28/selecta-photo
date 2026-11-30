# Soglie dell'analisi locale (Fase 4)

L'analisi locale calcola, senza AI e senza rete, quattro metriche tecniche su ogni anteprima:
nitidezza, mosso, esposizione e duplicati. Le soglie stanno in `config.toml`, sezione
`[metrics]`, nella cartella dati dell'utente (mai nel repository).

- Al primo avvio Selecta crea `config.toml` con tutti i valori predefiniti.
- Se il file esiste già (fasi 1-3) e manca la sezione `[metrics]`, o mancano alcune chiavi,
  Selecta le aggiunge alla prima lettura con il valore predefinito. Le chiavi che hai già
  scritto, i commenti e il resto del file restano identici. Il file resta con permessi 0600 e
  viene scritto in modo atomico.
- Dopo una modifica riavvia il server.

Ci sono due tipi di chiavi:

- **Soglie** (si applicano alla lettura): cambiarle e riavviare riclassifica subito le foto.
- **Parametri di misura** (si applicano all'analisi): cambiano i numeri salvati. Valgono per le
  foto analizzate dopo la modifica; quelle già analizzate tengono i valori precedenti.

Tutte le misure si fanno su un'immagine in grigi ridotta a `analysis_size` px di lato lungo,
quindi non dipendono dalla dimensione dell'anteprima.

## Nitidezza («Blurry»)

Prima della misura il contrasto viene normalizzato: i livelli tra il 1° e il 99° percentile
vengono portati su tutta la scala 0-255. Così una foto a fuoco ma scura o sottoesposta non
risulta sfocata. La nitidezza è la varianza del Laplaciano calcolata zona per zona (griglia
8x8), facendo la media delle zone migliori: conta il soggetto a fuoco, non il cielo vuoto o lo
sfondo sfocato di un ritratto.

| Chiave | Predefinito | Tipo | Significato |
| --- | --- | --- | --- |
| `analysis_size` | 512 | misura | Lato lungo (px) dell'immagine su cui si calcolano tutte le metriche (64-4096). |
| `blur_threshold` | 50.0 | soglia | Sotto questo valore la foto è «Blurry». Alzalo per essere più severo. Valori tipici: foto a fuoco 100-800, sfocate sotto 40. |
| `sharpness_center_only` | false | misura | Se true misura solo la zona centrale (utile con soggetti sempre al centro). |
| `sharpness_center_fraction` | 0.5 | misura | Quota del lato usata per la zona centrale (0-1). |
| `sharpness_top_fraction` | 0.15 | misura | Quota delle zone più nitide su cui si fa la media (0-1). 1 = tutta la foto. |
| `contrast_max_gain` | 10.0 | misura | Guadagno massimo della normalizzazione del contrasto (1-100). Limita l'amplificazione del rumore nelle immagini quasi piatte (nebbia, muro bianco). |

## Mosso («Motion blur»)

Il mosso si misura sul dettaglio fine (immagine meno la sua versione sfocata), in una griglia
di 4x4 zone. In ogni zona si confronta l'energia dei bordi nella direzione più debole con
quella nella direzione più forte (rapporto 0-1). Il mosso cancella i bordi lungo la direzione
del movimento, e in tutte le zone con la stessa direzione. La sfocatura di fuoco cancella il
dettaglio in tutte le direzioni e non conta come mosso. Una foto mossa riceve solo «Motion
blur», non anche «Blurry».

| Chiave | Predefinito | Tipo | Significato |
| --- | --- | --- | --- |
| `motion_ratio_threshold` | 0.25 | soglia | Rapporto mediano min/max sotto cui la foto è mossa. Alzalo per segnalare anche il mosso leggero, con più falsi positivi (linee sottili parallele, facciate). |
| `motion_direction_agreement` | 0.8 | soglia | Accordo minimo tra le zone sulla direzione del mosso (media circolare degli angoli, 0-1). |
| `motion_min_detail` | 4.0 | misura | Energia minima del dettaglio fine perché una zona conti: cielo e sfondi lisci restano fuori. |
| `motion_min_tiles` | 4 | misura | Numero minimo di zone valide (1-16) per giudicare il mosso; con meno zone la foto non viene giudicata. |

## Esposizione («Clipped», «Crushed shadows»)

Si legge dall'istogramma salvato, quindi tutte queste chiavi sono soglie: valgono subito dopo
il riavvio.

| Chiave | Predefinito | Tipo | Significato |
| --- | --- | --- | --- |
| `highlight_level` | 250 | soglia | Luminosità (0-255) da cui un pixel conta come bruciato. |
| `shadow_level` | 25 | soglia | Luminosità (0-255) fino a cui un pixel conta come ombra chiusa. 25 corrisponde a circa il 10% della scala: un'ombra così scura, in un JPEG a 8 bit, ha perso quasi tutto il dettaglio recuperabile. Con il vecchio valore 5 le foto molto sottoesposte (tutto tra 0 e 30) non venivano segnalate. |
| `clipped_fraction` | 0.08 | soglia | Oltre questa quota di pixel bruciati (0-1) la foto è «Clipped». |
| `crushed_fraction` | 0.35 | soglia | Oltre questa quota di ombre chiuse (0-1) la foto ha «Crushed shadows». Abbassarla segnala anche le foto notturne e le scene con molto nero voluto. |

## Duplicati («Duplicate»)

Due foto sono vicine se l'hash percettivo a 64 bit dista al massimo `duplicate_max_distance`
bit e le miniature 64x64 in grigi non differiscono in nessun punto di oltre
`duplicate_max_pixel_diff` livelli. I gruppi seguono il complete-linkage: una foto entra in un
gruppo solo se è vicina a tutte le altre foto del gruppo. Scatti simili ma diversi (soggetto
spostato, versione sfocata o mossa della stessa scena) non sono duplicati.

| Chiave | Predefinito | Tipo | Significato |
| --- | --- | --- | --- |
| `duplicate_max_distance` | 4 | soglia | Distanza di Hamming massima tra gli hash (0-64). |
| `duplicate_max_pixel_diff` | 12 | soglia | Differenza massima (0-255) tra le miniature 64x64. Le ricompressioni JPEG della stessa foto differiscono di 1-3 livelli. |
