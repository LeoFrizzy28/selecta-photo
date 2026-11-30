# Certificati di prova (solo test)

CA e certificato per `127.0.0.1` / `localhost` usati dai test HTTPS locali
(`tests/test_fase12_rete.py`) e dall'avvio F del test di fumo (`packaging/smoke_test.py`).
Nessuna rete vera.

- `ca.pem`: CA di prova «Selecta test CA (not trusted anywhere)», EC P-256, valida 100 anni.
  La sua chiave privata è stata scartata alla creazione: non può firmare altro.
- `server.pem`, `server.key`: certificato del finto server (SAN `IP:127.0.0.1`,
  `DNS:localhost`) e la sua chiave. Chiave di prova, nota a tutti: non vale nulla fuori dai test
  (eccezione dichiarata in `.gitleaks.toml`).

Creati con OpenSSL 3 (`openssl req -x509 …` per la CA, `openssl x509 -req …` per il server, con
`basicConstraints`, `keyUsage`, `subjectKeyIdentifier` e `authorityKeyIdentifier`, richiesti
dalla verifica rigorosa di Python 3.13+).
