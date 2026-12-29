# web (Crate): read-only browser for the Music Dash catalogue.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

# ffmpeg converts Apple Lossless (ALAC) to FLAC for browsers that cannot play ALAC.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY fetch_assets.py .
RUN python fetch_assets.py /srv/static/vendor

COPY app ./app
COPY static ./static

# World-writable (sticky) so the cache volume works for any PUID set in compose.
RUN mkdir -p /cache /podcasts /uploads && chmod 1777 /cache /podcasts /uploads
# Runs as the library owner's uid (overridable with PUID/PGID in compose) so the
# read-only music mount is readable.
USER 1000:1000

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--workers", "2"]
