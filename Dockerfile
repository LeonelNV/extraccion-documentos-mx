# API de extracción (docextract) con el extractor A: OCR (Tesseract) + reglas.
#
#   make tessdata sepomex    # una vez: modelos de Tesseract y catálogo de SEPOMEX
#   make docker              # docker build -t docextract-api .
#   make docker-run          # http://127.0.0.1:8000/docs
#
# La imagen no lleva PyTorch (C2) ni credenciales de AWS (C1). Para usar C1, pasa
# DOCEXTRACT_EXTRACTOR=bedrock_vlm y un rol o credenciales de AWS al contenedor.

FROM python:3.12-slim-trixie

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    DOCEXTRACT_TESSDATA=/app/models/tessdata \
    DOCEXTRACT_SEPOMEX=/app/data/sepomex/CPdescargatxt.zip \
    PATH="/app/.venv/bin:$PATH"

# Solo el binario de Tesseract; los modelos de español van fijados por SHA-256 (make tessdata).
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependencias primero (capa que cambia poco), sin los grupos de desarrollo ni de Donut.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-default-groups --no-install-project

COPY src ./src
RUN uv sync --locked --no-default-groups

COPY models/tessdata ./models/tessdata
COPY data/sepomex ./data/sepomex

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin docextract
USER docextract

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"]

CMD ["uvicorn", "docextract.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
