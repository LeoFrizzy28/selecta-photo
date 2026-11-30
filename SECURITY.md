# Sicurezza

## Versioni supportate

Ricevono correzioni di sicurezza solo l'**ultima versione** pubblicata nelle Releases e il ramo
`main`.

## Come segnalare una vulnerabilità

**Non aprire una issue pubblica.** Usa la segnalazione privata di GitHub: scheda
**Security** del repository → **Report a vulnerability** («Privately report a security
vulnerability»). Solo i maintainer vedono la segnalazione.

Includi, se possibile:

- versione di Selecta (`selecta --version`) e sistema operativo;
- come installi l'app (eseguibile, pipx, Docker, sorgenti);
- passi per riprodurre il problema e impatto (per esempio: lettura di file fuori dalla cartella
  scelta, chiave API esposta, richiesta cross-site accettata, server raggiungibile dalla rete);
- una prova di concetto minima.

**Non inviare mai la tua chiave API, il tuo `config.toml` o foto personali.** Se pensi che la
tua chiave sia stata esposta, revocala subito dalla pagina del provider.

Cosa aspettarti: conferma di ricezione entro 7 giorni, una prima valutazione entro 30, e un
aggiornamento quando la correzione è pronta. Pubblicheremo un avviso (GitHub Security Advisory)
con il credito a chi ha segnalato, se lo desidera.

## Modello di sicurezza in breve

- Il server ascolta solo su `127.0.0.1`. Controllo dell'Host contro il DNS rebinding e
  controllo dell'Origin/`Sec-Fetch-Site` contro le richieste cross-site.
- La chiave API sta solo nel `config.toml` della cartella dati dell'utente, con permessi
  ristretti. Non compare in log, risposte o messaggi di errore.
- I file originali non vengono mai modificati né inviati: ai provider vanno solo anteprime
  ridotte.
- I RAW si leggono in un processo figlio separato, con limiti propri. **Non è una sandbox**: ha
  gli stessi permessi dell'app (`docs/raw.md`).
- Nessuna autenticazione: l'app è pensata per un solo utente sul proprio computer. Esporla in
  rete (per esempio pubblicando la porta Docker senza `127.0.0.1:`) non è supportato
  (`docs/distribuzione.md`).
- Gli eseguibili non sono firmati: scaricali solo dalle Releases di questo repository e
  verificali con `SHA256SUMS`.
