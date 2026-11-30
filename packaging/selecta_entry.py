"""Punto d'ingresso dell'eseguibile PyInstaller (Fase 12).

`freeze_support()` va chiamato per primo: il processo figlio dei RAW parte con «spawn», cioè
rilancia questo stesso eseguibile con argomenti di multiprocessing; freeze_support lo riconosce,
esegue il figlio ed esce senza avviare un secondo server.
"""

import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from selecta.cli import main

    main()
