"""rawpy simulato che fa la parte di un figlio compromesso (per esempio da un exploit di LibRaw).

Adattato dalle prove del controllo C3 della Fase 11 (`modulo_malevolo.py`). Invece della
risposta prevista manda al padre, sulla connessione del figlio, una risposta ostile e poi esce.
Modalità (variabile d'ambiente `MALEVOLO_MODE`):
- `pickle`: un pickle che esegue codice quando viene letto con `pickle.loads` (scrive il pid di
  chi lo esegue nel file `MALEVOLO_MARK`);
- `grande`: una risposta di `MALEVOLO_MB` MB (predefinito 400);
- `rotto`: pochi byte senza l'intestazione prevista;
- `ok`: si comporta come `finto_rawpy` (per provare che dopo un errore riparte un figlio nuovo).
"""

from __future__ import annotations

import gc
import os
import pickle
from multiprocessing.connection import Connection

import finto_rawpy
from finto_rawpy import ThumbFormat  # noqa: F401  (usato dal figlio)


class Evil:
    def __reduce__(self):
        mark = os.environ.get("MALEVOLO_MARK", "")
        code = f"open({mark!r}, 'w').write(str(__import__('os').getpid()))"
        return (exec, (code,))


def imread(path):
    mode = os.environ.get("MALEVOLO_MODE", "pickle")
    if mode == "ok":
        return finto_rawpy.imread(path)
    for conn in [o for o in gc.get_objects() if isinstance(o, Connection)]:
        if mode == "pickle":
            conn.send_bytes(pickle.dumps({"thumb": None, "flip": 0, "x": Evil()}))
        elif mode == "grande":
            mb = int(os.environ.get("MALEVOLO_MB", "400"))
            conn.send({"thumb": b"\0" * (mb * 1024 * 1024), "flip": 0})
        else:
            conn.send_bytes(b"rotto")
    os._exit(0)
