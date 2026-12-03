"""Un documento de punta a punta: el router decide la ruta y sale un ``ExtractionResult``.

- **Capa de texto** (CURP y CSF descargadas de RENAPO y del SAT, casi siempre): parser de
  reglas, sin ML (:func:`docextract.parsers.extract_text_route`).
- **Imagen** (escaneos y fotos): el extractor de imagen que se configure: A (OCR + reglas,
  el de la API por omisión), B, C1 o C2.

La API y la evaluación de la fusión usan esta función, así que leen igual.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Protocol

from docextract.parsers import extract_text_route
from docextract.router import RouteKind
from docextract.schemas import DocType, ExtractionResult

__all__ = ["DocumentoLeido", "ExtractorDeImagen", "leer_documento"]


class ExtractorDeImagen(Protocol):
    """Lo que tienen en común A, B, C1 y C2: ``extract_pdf(...).result``."""

    name: str

    def extract_pdf(self, pdf: bytes, doc_type: DocType) -> Any: ...


@dataclass(frozen=True)
class DocumentoLeido:
    doc_type: DocType
    """El tipo del campo donde se subió (el clasificador solo lo verifica)."""
    ruta: RouteKind
    result: ExtractionResult


def leer_documento(
    pdf: bytes, doc_type: DocType, imagen: ExtractorDeImagen | None
) -> DocumentoLeido:
    """Lee un PDF. Sin ``imagen``, un documento sin capa de texto queda sin campos.

    Lanza :class:`docextract.router.InvalidPdfError` si el archivo no es un PDF legible.
    """
    start = time.perf_counter()
    texto = extract_text_route(pdf, doc_type)
    if texto.route.kind is RouteKind.TEXT and texto.result is not None:
        latencia = (time.perf_counter() - start) * 1000
        result = texto.result.model_copy(update={"latency_ms": latencia})
        return DocumentoLeido(doc_type, RouteKind.TEXT, result)

    result = None
    if imagen is not None:
        result = imagen.extract_pdf(pdf, doc_type).result
    if result is None:
        result = ExtractionResult(doc_type=doc_type, extractor=imagen.name if imagen else "ninguno")
    return DocumentoLeido(doc_type, texto.route.kind, result)
