# Ein Image für api, worker, voice und migrate.
FROM python:3.12-slim-bookworm AS base

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    COFON_ROOT=/app COFON_MODEL_DIR=/models

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libgomp1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install ".[voice]"

# Stimme beim Bauen laden, damit im Betrieb nichts nachgeladen wird.
# Weitere Stimmen hier ergänzen; zur Laufzeit ist der Container schreibgeschützt.
ARG TTS_VOICES="de_DE-thorsten-medium"
RUN python -m piper.download_voices $TTS_VOICES --download-dir /models

COPY packages ./packages
COPY tenants ./tenants

RUN useradd --system --uid 10001 cofon
USER cofon

ENTRYPOINT ["cofon"]
CMD ["serve", "api"]
