"""Procesar los documentos de una persona: lo que comparten la API y la demo de Gradio.

Recibe PDFs ya leídos (bytes), los valida, los lee en paralelo (capa de texto o extractor de
imagen), los fusiona y devuelve la respuesta del contrato. No sabe de HTTP: los errores son
excepciones con un código estable que cada interfaz traduce.

Los logs solo llevan metadatos (tipos de documento, rutas, códigos de advertencia, tiempos)
y, si un extractor falla, el tipo de la excepción y el lugar del código donde ocurrió:
nunca su mensaje, que podría traer contenido del documento.
"""

from __future__ import annotations

import logging
import time
import traceback
from collections.abc import Mapping
from concurrent.futures import Executor, Future
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from docextract.api.schemas import DocumentoProcesado, ExtractResponse
from docextract.config import ValidationConfig
from docextract.fuse import fusionar
from docextract.pipeline import DocumentoLeido, ExtractorDeImagen, leer_documento
from docextract.router import InvalidPdfError, RouteKind
from docextract.schemas import FORM_FIELDS, DocType
from docextract.validators.sepomex import SepomexCatalog

__all__ = [
    "MAGIA_PDF",
    "ArchivoInvalido",
    "ExtractorNoDisponible",
    "procesar",
    "validar_pdf",
]

log = logging.getLogger("docextract.api")
MAGIA_PDF = b"%PDF-"


@dataclass
class ArchivoInvalido(ValueError):
    """Un archivo que no se puede procesar. ``status`` es el código HTTP que le toca."""

    status: int
    code: str
    message: str
    campo: str

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


@dataclass
class ExtractorNoDisponible(RuntimeError):
    """El extractor de imagen falló (Bedrock sin permisos o con throttling, Donut sin GPU)."""

    campo: str

    def __str__(self) -> str:
        return f"El extractor de imagen falló con {self.campo}."


def validar_pdf(datos: bytes, campo: str, *, max_mb: float, max_paginas: int) -> None:
    """Revisa tamaño, firma de PDF y número de páginas. Lanza :class:`ArchivoInvalido`."""
    if len(datos) > max_mb * 1024 * 1024:
        raise ArchivoInvalido(
            413, "ARCHIVO_DEMASIADO_GRANDE", f"El PDF pasa del máximo de {max_mb:g} MB.", campo
        )
    if not datos.startswith(MAGIA_PDF):
        raise ArchivoInvalido(415, "NO_ES_PDF", "El archivo no es un PDF.", campo)
    try:
        paginas = _contar_paginas(datos)
    except Exception:  # pypdfium2 lanza PdfiumError con PDFs dañados
        raise ArchivoInvalido(422, "PDF_ILEGIBLE", "No se pudo leer el PDF.", campo) from None
    if paginas > max_paginas:
        raise ArchivoInvalido(
            422, "DEMASIADAS_PAGINAS", f"El PDF tiene más de {max_paginas} páginas.", campo
        )


def procesar(
    pdfs: Mapping[DocType, bytes],
    *,
    imagen: ExtractorDeImagen,
    hoy: date,
    catalog: SepomexCatalog | None = None,
    review_threshold: float = 0.9,
    pool: Executor | None = None,
) -> ExtractResponse:
    """Lee y fusiona los documentos de una persona. Con ``pool``, los lee en paralelo.

    Lanza :class:`ArchivoInvalido` (``PDF_ILEGIBLE``) o :class:`ExtractorNoDisponible`.
    """
    inicio = time.perf_counter()
    leidos: dict[DocType, DocumentoLeido] = {}
    futuros: dict[DocType, Future[DocumentoLeido]] = {}
    if pool is not None:
        futuros = {doc: pool.submit(leer_documento, pdf, doc, imagen) for doc, pdf in pdfs.items()}
    for doc, pdf in pdfs.items():
        try:
            leidos[doc] = (
                futuros[doc].result() if doc in futuros else leer_documento(pdf, doc, imagen)
            )
        except InvalidPdfError:
            raise ArchivoInvalido(
                422, "PDF_ILEGIBLE", "No se pudo leer el PDF.", doc.value
            ) from None
        except Exception as error:
            log.error(
                "extractor %s fallo en %s: %s en %s",
                getattr(imagen, "name", "?"),
                doc.value,
                type(error).__name__,
                _lugar(error),
            )
            raise ExtractorNoDisponible(doc.value) from None

    form = fusionar(
        [d.result for d in leidos.values()],
        hoy=hoy,
        catalog=catalog,
        config=ValidationConfig(review_threshold=review_threshold),
    )
    documentos = tuple(
        DocumentoProcesado(
            doc_type=doc,
            ruta="texto" if d.ruta is RouteKind.TEXT else "imagen",
            extractor=d.result.extractor,
            latency_ms=d.result.latency_ms,
        )
        for doc, d in leidos.items()
    )
    # Solo metadatos: nunca valores extraídos.
    log.info(
        "extract docs=%s rutas=%s advertencias=%s revisar=%d ms=%.0f",
        [d.value for d in leidos],
        [x.ruta for x in documentos],
        sorted({w.code.value for w in form.warnings}),
        sum(getattr(form, c).needs_review for c in FORM_FIELDS),
        (time.perf_counter() - inicio) * 1000,
    )
    campos = {nombre: getattr(form, nombre) for nombre in type(form).model_fields}
    return ExtractResponse(**campos, documentos=documentos)


def _lugar(error: BaseException) -> str:
    """``archivo.py:línea`` del último marco de la traza: dónde falló, sin el mensaje."""
    marcos = traceback.extract_tb(error.__traceback__)
    if not marcos:
        return "?"
    return f"{Path(marcos[-1].filename).name}:{marcos[-1].lineno}"


def _contar_paginas(pdf: bytes) -> int:
    import pypdfium2

    documento = pypdfium2.PdfDocument(pdf)
    try:
        return len(documento)
    finally:
        documento.close()
