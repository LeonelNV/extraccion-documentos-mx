"""API HTTP de extracción para la FEA.

    make api                     # http://127.0.0.1:8000/docs
    uvicorn docextract.api.main:app

- ``POST /extract``: hasta 4 PDFs en ``multipart/form-data``, uno por campo (``curp``,
  ``ine``, ``csf``, ``comprobante_domicilio``; todos opcionales). Devuelve el formulario
  prellenado (:class:`ExtractResponse`).
- ``GET /health``: estado, versión y configuración.

**Sin persistencia.** Los PDFs se leen en memoria (Starlette pasa a un temporal los
archivos de más de 1 MB y lo borra al terminar la petición), los extractores corren sin
caché y los logs solo llevan tipos de documento, rutas, tiempos y códigos de advertencia:
nunca valores extraídos ni nombres de archivo. Las bibliotecas que en DEBUG registran el
contenido de los PDFs (pdfminer) quedan en WARNING.

Configuración por variables de entorno:

- ``DOCEXTRACT_EXTRACTOR``: extractor de escaneos y fotos. ``ocr_reglas`` (A, por omisión:
  local y sin costo), ``bedrock_vlm`` (C1 con Qwen3-VL en Amazon Bedrock: el más exacto,
  cuesta ~0.002 USD por documento y necesita credenciales de AWS; ``bedrock_vlm:<modelo>``
  elige otro modelo) o ``donut`` (C2, necesita ``uv sync --group donut`` y los pesos).
- ``DOCEXTRACT_MAX_MB`` (10): tamaño máximo por PDF.
- ``DOCEXTRACT_MAX_PAGINAS`` (5): páginas máximas por PDF.
- ``DOCEXTRACT_REVIEW_THRESHOLD`` (0.9): confianza bajo la cual un campo pide revisión.
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, File, HTTPException, UploadFile

from docextract import __version__
from docextract.api.schemas import (
    ErrorDetail,
    ErrorResponse,
    ExtractResponse,
    HealthResponse,
)
from docextract.api.servicio import (
    ArchivoInvalido,
    ExtractorNoDisponible,
    procesar,
    validar_pdf,
)
from docextract.pipeline import ExtractorDeImagen
from docextract.schemas import DocType
from docextract.validators.sepomex import SepomexCatalog, SepomexNotAvailableError

__all__ = ["Ajustes", "app", "crear_app"]

log = logging.getLogger("docextract.api")
SILENCIAR = ("pdfminer", "pdfplumber", "PIL", "multipart", "python_multipart")
"""Bibliotecas que en DEBUG escriben en el log el contenido que leen (pdfminer registra cada
cadena de texto del PDF, CURP incluida). La API las deja en WARNING aunque el log esté en
DEBUG."""
ROOT = Path(__file__).resolve().parents[3]
MODELO_C1 = "qwen.qwen3-vl-235b-a22b"
"""Modelo de ``bedrock_vlm`` sin ``:<modelo>``: el elegido en val (``make eval-llm``)."""
Pdf = Annotated[UploadFile | None, File(description="PDF, opcional.")]


@dataclass(frozen=True)
class Ajustes:
    extractor: str = "ocr_reglas"
    max_mb: float = 10.0
    max_paginas: int = 5
    review_threshold: float = 0.9

    @classmethod
    def desde_entorno(cls) -> Ajustes:
        return cls(
            extractor=os.environ.get("DOCEXTRACT_EXTRACTOR", cls.extractor),
            max_mb=float(os.environ.get("DOCEXTRACT_MAX_MB", cls.max_mb)),
            max_paginas=int(os.environ.get("DOCEXTRACT_MAX_PAGINAS", cls.max_paginas)),
            review_threshold=float(
                os.environ.get("DOCEXTRACT_REVIEW_THRESHOLD", cls.review_threshold)
            ),
        )


def crear_extractor(nombre: str) -> ExtractorDeImagen:
    """El extractor de imagen, siempre **sin caché**: nada de lo leído se guarda en disco."""
    familia, _, modelo = nombre.partition(":")
    if familia == "ocr_reglas":
        from docextract.extractors.ocr_rules import OcrRulesExtractor

        return OcrRulesExtractor()
    if familia == "bedrock_vlm":
        from docextract.extractors.bedrock_vlm import BedrockVlmExtractor

        return BedrockVlmExtractor(modelo or MODELO_C1)
    if familia == "donut":
        from docextract.extractors.donut import DonutExtractor

        return DonutExtractor(Path(modelo) if modelo else ROOT / "models" / "donut")
    raise ValueError(f"DOCEXTRACT_EXTRACTOR desconocido: {nombre!r}")


def configurar_logs() -> bool:
    """Manda los logs de ``docextract`` a stderr si nadie configuró el logging.

    uvicorn solo configura sus propios loggers: sin esto, la línea de metadatos de cada
    petición se pierde. Si la raíz ya tiene handlers (pytest, gunicorn, otra configuración),
    no toca nada. Devuelve si configuró.
    """
    propio = logging.getLogger("docextract")
    if logging.getLogger().handlers or propio.handlers:
        return False
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s %(message)s"))
    propio.addHandler(handler)
    propio.setLevel(logging.INFO)
    return True


def _error(status: int, code: str, message: str, campo: str | None = None) -> HTTPException:
    detalle = ErrorDetail(code=code, message=message, campo=campo).model_dump()
    return HTTPException(status_code=status, detail=detalle)


def crear_app(
    ajustes: Ajustes | None = None,
    *,
    extractor: ExtractorDeImagen | None = None,
    catalog: SepomexCatalog | None = None,
    cargar_sepomex: bool = True,
    hoy: date | None = None,
) -> FastAPI:
    """La aplicación. Las pruebas inyectan el extractor, el catálogo y la fecha.

    Sin ``catalog``, carga el de ``make sepomex`` (si ``cargar_sepomex``); si no está, la API
    funciona sin validar el domicilio contra SEPOMEX y ``/health`` lo dice.
    """
    ajustes = ajustes or Ajustes.desde_entorno()
    estado: dict[str, object] = {}
    for nombre in SILENCIAR:
        logging.getLogger(nombre).setLevel(logging.WARNING)

    @asynccontextmanager
    async def ciclo(_: FastAPI) -> AsyncIterator[None]:
        configurar_logs()
        estado["extractor"] = extractor or crear_extractor(ajustes.extractor)
        estado["catalog"] = catalog
        if catalog is None and cargar_sepomex:
            try:
                estado["catalog"] = SepomexCatalog.load_default()
            except SepomexNotAvailableError:
                log.warning("Sin catálogo de SEPOMEX (make sepomex): no se valida el domicilio")
        estado["pool"] = ThreadPoolExecutor(max_workers=4, thread_name_prefix="documento")
        yield
        estado["pool"].shutdown(wait=True)  # type: ignore[attr-defined]

    app = FastAPI(
        title="docextract: extracción de documentos para la FEA",
        version=__version__,
        description=(
            "Recibe CURP, INE, constancia de situación fiscal y comprobante de domicilio "
            "(PDF) y devuelve el formulario de alta prellenado, con la fuente, la confianza "
            "y las advertencias de cada campo. No guarda los documentos ni los datos."
        ),
        lifespan=ciclo,
        responses={
            400: {"model": ErrorResponse},
            413: {"model": ErrorResponse},
            415: {"model": ErrorResponse},
            422: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
        },
    )

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        nombre = getattr(estado.get("extractor"), "name", ajustes.extractor)
        return HealthResponse(
            version=__version__,
            extractor_imagen=nombre,
            sepomex=estado.get("catalog") is not None,
        )

    @app.post("/extract", response_model=ExtractResponse)
    def extract(
        curp: Pdf = None,
        ine: Pdf = None,
        csf: Pdf = None,
        comprobante_domicilio: Pdf = None,
    ) -> ExtractResponse:
        recibidos = {
            DocType.CURP: curp,
            DocType.INE: ine,
            DocType.CSF: csf,
            DocType.COMPROBANTE_DOMICILIO: comprobante_domicilio,
        }
        try:
            pdfs = {
                doc: _leer_archivo(archivo, doc.value, ajustes)
                for doc, archivo in recibidos.items()
                if archivo is not None
            }
            if not pdfs:
                raise _error(400, "SIN_DOCUMENTOS", "Sube al menos un PDF.")
            return procesar(
                pdfs,
                imagen=estado["extractor"],  # type: ignore[arg-type]
                hoy=hoy or date.today(),
                catalog=estado["catalog"],  # type: ignore[arg-type]
                review_threshold=ajustes.review_threshold,
                pool=estado["pool"],  # type: ignore[arg-type]
            )
        except ArchivoInvalido as error:
            raise _error(error.status, error.code, error.message, error.campo) from None
        except ExtractorNoDisponible as error:
            raise _error(
                503,
                "EXTRACTOR_NO_DISPONIBLE",
                "El extractor de imagen no respondió; intenta de nuevo más tarde.",
                error.campo,
            ) from None

    return app


def _leer_archivo(archivo: UploadFile, campo: str, ajustes: Ajustes) -> bytes:
    """Lee a lo más el límite + 1 byte, así un archivo enorme no se carga entero."""
    datos = archivo.file.read(int(ajustes.max_mb * 1024 * 1024) + 1)
    validar_pdf(datos, campo, max_mb=ajustes.max_mb, max_paginas=ajustes.max_paginas)
    return datos


app = crear_app()
