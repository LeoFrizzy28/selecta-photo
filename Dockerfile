# syntax=docker/dockerfile:1
# Immagine di Selecta (Fase 12), in tre fasi: frontend, dipendenze Python, immagine finale.
#
#   docker build -t selecta .
#   mkdir -p "$HOME/.selecta-docker" "$HOME/Foto/uscita/Selecta_selezione"
#   docker run --rm --user "$(id -u):$(id -g)" \
#     -p 127.0.0.1:8000:8000 \
#     -v "$HOME/.selecta-docker:/data" \
#     -v "$HOME/Foto/uscita:/photos:ro" \
#     -v "$HOME/Foto/uscita/Selecta_selezione:/photos/Selecta_selezione" \
#     selecta
#
# Poi http://127.0.0.1:8000 e, nell'app, la cartella /photos. Il server ascolta su 0.0.0.0 SOLO
# dentro il container; la porta va pubblicata sempre come 127.0.0.1:PORTA: con «-p 8000:8000»
# chiunque sulla rete locale raggiungerebbe l'app (docs/distribuzione.md, «Docker»).
# Immagini di base fissate per digest (indice multi-architettura); aggiornarle con cura.
# Python 3.14.10, la stessa patch degli eseguibili (packaging/targets.py).

FROM docker.io/library/node:24-bookworm-slim@sha256:873f586f3794f52281bd039bf02c048a0be08fde619338f9941bad1eb6b34530 AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM docker.io/library/python:3.14.10-slim-bookworm@sha256:e60ad028afdcdd14772a3d46decf0eaf616720f9102aeb4397a2045ff6718c3d AS python
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
RUN python -m venv /opt/venv
# Dipendenze dal lock file, con verifica delle hash (supporto RAW incluso).
COPY requirements/runtime.txt /tmp/runtime.txt
RUN /opt/venv/bin/pip install --require-hashes -r /tmp/runtime.txt
COPY pyproject.toml README.md LICENSE /src/
COPY backend/ /src/backend/
COPY --from=frontend /src/frontend/dist/ /src/backend/selecta/web/
RUN /opt/venv/bin/pip install --no-deps /src \
    && test -f /opt/venv/lib/python3.14/site-packages/selecta/web/index.html

FROM docker.io/library/python:3.14.10-slim-bookworm@sha256:e60ad028afdcdd14772a3d46decf0eaf616720f9102aeb4397a2045ff6718c3d
LABEL org.opencontainers.image.title="Selecta" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.source="https://github.com/LeoFrizzy28/Selecta-V0.1"
COPY --from=python /opt/venv /opt/venv
# Utente senza privilegi. Con --user "$(id -u):$(id -g)" (consigliato) il container scrive come
# l'utente del computer: cartella dati e Selecta_selezione vanno montate da cartelle sue.
RUN useradd --system --uid 10001 --home-dir /data --no-create-home selecta \
    && mkdir -p /data /photos && chown 10001:10001 /data
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SELECTA_DATA_DIR=/data \
    SELECTA_PORT=8000
USER 10001
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ['SELECTA_PORT'], timeout=4)"
# Chiusura automatica (Fase 12) spenta: il browser non è nel container. -e SELECTA_AUTO_QUIT=1
# la attiva (il container si ferma quando l'ultima pagina si chiude).
# Dentro il container serve 0.0.0.0 (la rete del container è isolata); il comando `selecta`
# non ha questa possibilità. Se cambi SELECTA_PORT pubblica la stessa porta (-p 127.0.0.1:N:N):
# il controllo Origin confronta la porta del browser con quella su cui il server ascolta.
CMD ["sh", "-c", "exec uvicorn --factory selecta.app:create_app --host 0.0.0.0 --port \"$SELECTA_PORT\" --no-server-header --no-proxy-headers"]
