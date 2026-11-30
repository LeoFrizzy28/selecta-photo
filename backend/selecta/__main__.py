"""`python -m selecta`: come il comando `selecta` (stesse opzioni)."""

from .cli import main

# Protetto: il processo figlio dei RAW (Fase 11) parte con «spawn» e non deve avviare un server.
if __name__ == "__main__":
    main()
