"""Esquemas HTTP de la API.

Envuelven los esquemas de dominio (:mod:`docextract.schemas`) para que los extractores
no dependan de la capa de API.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from docextract.schemas import DocType, PrefilledForm


class DocumentoProcesado(BaseModel):
    """Cómo se leyó cada documento recibido. No lleva valores extraídos."""

    model_config = ConfigDict(frozen=True)

    doc_type: DocType
    ruta: Literal["texto", "imagen"] = Field(
        description="texto: capa de texto del PDF, sin ML. imagen: escaneo o foto."
    )
    extractor: str = Field(description="Quién leyó los campos, p. ej. 'texto_reglas'.")
    latency_ms: float | None = None


class ExtractResponse(PrefilledForm):
    """Respuesta de ``POST /extract``: el formulario prellenado y las advertencias globales."""

    documentos: tuple[DocumentoProcesado, ...] = Field(
        default=(), description="Los documentos recibidos y la ruta por la que se leyeron."
    )


class ErrorDetail(BaseModel):
    """Cuerpo de los errores 4xx: un código estable y un mensaje sin datos personales."""

    code: str = Field(description="p. ej. NO_ES_PDF, ARCHIVO_DEMASIADO_GRANDE.")
    message: str
    campo: str | None = Field(default=None, description="El campo del formulario multipart.")


class ErrorResponse(BaseModel):
    detail: ErrorDetail


class HealthResponse(BaseModel):
    """Respuesta de ``GET /health``."""

    status: Literal["ok"] = "ok"
    version: str
    extractor_imagen: str = Field(description="Extractor de los escaneos y fotos.")
    sepomex: bool = Field(description="Si el domicilio se valida contra el catálogo de SEPOMEX.")
