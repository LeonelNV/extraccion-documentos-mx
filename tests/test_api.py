"""API: contrato de /extract y /health con las muestras sintéticas versionadas.

Los PDFs digitales van por la capa de texto (sin OCR); los escaneos y fotos, por un
extractor falso inyectado, así las pruebas no dependen de Tesseract ni de AWS.
"""

import json
import logging
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from docextract.api.main import Ajustes, configurar_logs, crear_app, crear_extractor
from docextract.evaluation import field_matches
from docextract.schemas import FORM_FIELDS, DocType, ExtractedField, ExtractionResult

ROOT = Path(__file__).resolve().parents[1]
MUESTRAS = ROOT / "data" / "synthetic" / "samples" / "train"
DIGITAL = MUESTRAS / "train-00000"  # los 4 documentos con capa de texto
FOTOS = MUESTRAS / "train-00001"  # los 4 documentos como foto
ARCHIVOS = {
    "curp": "curp.pdf",
    "ine": "ine.pdf",
    "csf": "csf.pdf",
    "comprobante_domicilio": "comprobante.pdf",
}
HOY = date(2026, 11, 1)


class ExtractorFalso:
    """Devuelve un campo por documento y registra qué le llegó."""

    name = "falso"

    def __init__(self) -> None:
        self.llamadas: list[DocType] = []

    def extract_pdf(self, pdf: bytes, doc_type: DocType):
        self.llamadas.append(doc_type)
        result = ExtractionResult(
            doc_type=doc_type,
            extractor=self.name,
            fields={"nombre": ExtractedField(value="ANA", confidence=0.85)},
            latency_ms=5.0,
        )
        return type("Salida", (), {"result": result})()


def cliente(ajustes: Ajustes | None = None, extractor=None) -> TestClient:
    app = crear_app(
        ajustes or Ajustes(),
        extractor=extractor or ExtractorFalso(),
        cargar_sepomex=False,
        hoy=HOY,
    )
    return TestClient(app)


def subir(carpeta: Path, campos=tuple(ARCHIVOS)) -> dict:
    return {
        c: (f"documento{i}.pdf", (carpeta / ARCHIVOS[c]).read_bytes(), "application/pdf")
        for i, c in enumerate(campos)
    }


def test_health():
    with cliente() as c:
        r = c.get("/health")
    assert r.status_code == 200
    assert r.json() == {
        "status": "ok",
        "version": r.json()["version"],
        "extractor_imagen": "falso",
        "sepomex": False,
    }


def test_extract_cuatro_digitales_sin_ocr():
    verdad = json.loads((DIGITAL / "ground_truth.json").read_text(encoding="utf-8"))["form"]
    extractor = ExtractorFalso()
    with cliente(extractor=extractor) as c:
        r = c.post("/extract", files=subir(DIGITAL))
    assert r.status_code == 200, r.text
    body = r.json()
    assert extractor.llamadas == []  # todo por la capa de texto
    for campo in FORM_FIELDS:
        assert field_matches(campo, body[campo]["value"], verdad[campo]), campo
        assert set(body[campo]) == {
            "value",
            "confidence",
            "source_doc",
            "needs_review",
            "warnings",
        }
    assert body["curp"]["source_doc"] == "curp"
    assert body["rfc"]["source_doc"] == "csf"
    assert {d["doc_type"]: d["ruta"] for d in body["documentos"]} == {
        "curp": "texto",
        "ine": "texto",
        "csf": "texto",
        "comprobante_domicilio": "texto",
    }


def test_escaneos_y_fotos_van_al_extractor_de_imagen():
    extractor = ExtractorFalso()
    with cliente(extractor=extractor) as c:
        r = c.post("/extract", files=subir(FOTOS, ("ine", "comprobante_domicilio")))
    assert r.status_code == 200, r.text
    assert sorted(extractor.llamadas) == sorted([DocType.INE, DocType.COMPROBANTE_DOMICILIO])
    body = r.json()
    assert body["nombre"]["value"] == "ANA"
    assert body["nombre"]["needs_review"]  # 0.85 < 0.9
    faltantes = {w["docs"][0] for w in body["warnings"] if w["code"] == "DOCUMENTO_FALTANTE"}
    assert faltantes == {"curp", "csf"}
    assert all(d["ruta"] == "imagen" for d in body["documentos"])


def test_sin_documentos():
    with cliente() as c:
        r = c.post("/extract")
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "SIN_DOCUMENTOS"


@pytest.mark.parametrize(
    ("contenido", "ajustes", "status", "codigo"),
    [
        (b"no soy un pdf", Ajustes(), 415, "NO_ES_PDF"),
        (b"%PDF-1.7 roto", Ajustes(), 422, "PDF_ILEGIBLE"),
        (None, Ajustes(max_mb=0.001), 413, "ARCHIVO_DEMASIADO_GRANDE"),
        (None, Ajustes(max_paginas=0), 422, "DEMASIADAS_PAGINAS"),
    ],
)
def test_errores_de_archivo(contenido, ajustes, status, codigo):
    pdf = contenido if contenido is not None else (DIGITAL / "curp.pdf").read_bytes()
    with cliente(ajustes) as c:
        r = c.post("/extract", files={"ine": ("mi-ine.pdf", pdf, "application/pdf")})
    assert r.status_code == status
    detalle = r.json()["detail"]
    assert detalle["code"] == codigo
    assert detalle["campo"] == "ine"
    assert "mi-ine" not in r.text  # no repite el nombre del archivo


def test_logs_sin_datos_personales(caplog):
    verdad = json.loads((DIGITAL / "ground_truth.json").read_text(encoding="utf-8"))["form"]
    with caplog.at_level(logging.DEBUG), cliente() as c:
        r = c.post("/extract", files=subir(DIGITAL))
    assert r.status_code == 200
    registro = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "extract docs=" in registro
    for campo in ("curp", "rfc", "nombre", "apellido_paterno", "calle", "codigo_postal"):
        if verdad[campo]:
            assert verdad[campo] not in registro, campo
    assert "documento0.pdf" not in registro


def test_no_escribe_archivos(tmp_path, monkeypatch):
    """Los extractores de la API corren sin caché: nada queda en disco."""
    monkeypatch.chdir(tmp_path)
    with cliente() as c:
        assert c.post("/extract", files=subir(DIGITAL)).status_code == 200
    assert list(tmp_path.iterdir()) == []


def test_extractor_desconocido():
    with pytest.raises(ValueError, match="desconocido"):
        crear_extractor("magia")


def test_extractor_por_omision_es_a_sin_cache():
    extractor = crear_extractor("ocr_reglas")
    assert extractor.name == "ocr_reglas"
    assert extractor.cache is None


def test_openapi_documenta_el_contrato():
    with cliente() as c:
        esquema = c.get("/openapi.json").json()
    respuesta = esquema["components"]["schemas"]["ExtractResponse"]["properties"]
    assert set(FORM_FIELDS) <= set(respuesta)
    assert {"warnings", "documentos"} <= set(respuesta)
    formulario = esquema["paths"]["/extract"]["post"]["requestBody"]["content"]
    assert "multipart/form-data" in formulario


def test_bedrock_vlm_sin_modelo_usa_qwen():
    """El modelo elegido en val; crearlo no llama a AWS (el cliente es perezoso)."""
    extractor = crear_extractor("bedrock_vlm")
    assert extractor.name.endswith("/qwen.qwen3-vl-235b-a22b")
    assert extractor.bedrock.cache is None


class ExtractorCaido(ExtractorFalso):
    def extract_pdf(self, pdf: bytes, doc_type: DocType):
        raise RuntimeError("ThrottlingException con datos que no deben salir: RIMG660611")


def test_extractor_caido_es_503_sin_detalles(caplog):
    with caplog.at_level(logging.DEBUG), cliente(extractor=ExtractorCaido()) as c:
        r = c.post("/extract", files=subir(FOTOS, ("ine",)))
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "EXTRACTOR_NO_DISPONIBLE"
    assert r.json()["detail"]["campo"] == "ine"
    registro = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "RuntimeError en test_api.py:" in registro  # tipo y lugar, sin el mensaje
    assert "RIMG660611" not in registro + r.text


def test_configurar_logs_solo_sin_configuracion_previa(monkeypatch):
    """Con uvicorn la raíz no tiene handlers: la línea por petición debe salir igual."""
    propio = logging.getLogger("docextract")
    monkeypatch.setattr(propio, "handlers", [])
    monkeypatch.setattr(propio, "level", logging.NOTSET)
    monkeypatch.setattr(logging.getLogger(), "handlers", [logging.NullHandler()])
    assert not configurar_logs()  # ya hay configuración: no se toca
    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    assert configurar_logs()
    assert len(propio.handlers) == 1
    assert propio.level == logging.INFO
