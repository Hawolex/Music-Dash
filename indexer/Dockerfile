# indexer: keeps the catalogue database in sync with the music folder.
# Build context is the repo root (see compose.yml) so the shared SQL in db/sql
# is baked into the image.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

WORKDIR /srv
COPY indexer/requirements.txt .
RUN pip install -r requirements.txt

COPY db/sql ./sql
COPY indexer/indexer ./indexer

ENV MD_SQL_DIR=/srv/sql
# Read-only access to the library is all it needs; compose sets the uid.
USER 1000:1000

HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
  CMD python -m indexer health
CMD ["python", "-m", "indexer", "run"]
