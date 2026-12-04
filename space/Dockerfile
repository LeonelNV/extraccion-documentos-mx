# Demo de Gradio para un Space de Hugging Face (SDK docker). La arma `make space` en
# dist/space/ con solo lo necesario; `make space-docker` la construye y la corre en local.
#
# Hugging Face corre el contenedor con el uid 1000 y espera la app en el puerto 7860.
# Sin catálogo de SEPOMEX (su licencia no permite redistribuirlo) ni Bedrock ni GPU.

FROM python:3.12-slim-trixie

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv

# Solo el binario de Tesseract; los modelos de español vienen en el paquete (make tessdata).
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 1000 user
USER user

ENV HOME=/home/user \
    PATH="/home/user/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    DOCEXTRACT_TESSDATA=/home/user/app/models/tessdata \
    GRADIO_SERVER_NAME=0.0.0.0 \
    GRADIO_SERVER_PORT=7860 \
    GRADIO_ANALYTICS_ENABLED=False

WORKDIR /home/user/app

# Dependencias primero (capa que cambia poco): el paquete y Gradio, sin desarrollo ni Donut.
COPY --chown=user pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-default-groups --group demo --no-install-project

COPY --chown=user src ./src
RUN uv sync --locked --no-default-groups --group demo

COPY --chown=user models/tessdata ./models/tessdata
COPY --chown=user data/synthetic/samples ./data/synthetic/samples
COPY --chown=user app ./app

EXPOSE 7860
CMD ["python", "app/demo.py"]
