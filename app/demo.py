"""Demo pública en Gradio: el formulario de alta prellenado a partir de 4 documentos.

    make demo                    # http://127.0.0.1:7860

Usa el extractor A (OCR + reglas) en CPU, sin Amazon Bedrock ni GPU, y la misma lectura y
fusión que la API (:func:`docextract.api.servicio.procesar`). Trae personas sintéticas
precargadas y acepta PDFs propios.

**Privacidad.** Los PDFs subidos se leen en memoria y su copia temporal de Gradio se borra
en cuanto se leyó (y, por si algo falla, la caché de Gradio se limpia cada 10 minutos). No se
guardan valores ni nombres de archivo; los logs solo llevan metadatos. Aun así es una demo
pública: el aviso pide no subir documentos reales.

**SEPOMEX.** Si el catálogo está descargado (``make sepomex``), el domicilio se valida contra
él. En el Space no lo está, porque su licencia no permite redistribuirlo: la demo lo dice.

Las funciones de este módulo no importan Gradio (solo :func:`construir` y :func:`main`), así
las pruebas corren sin él.
"""

from __future__ import annotations

import html
import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any

from docextract.api.main import configurar_logs, crear_extractor
from docextract.api.schemas import ExtractResponse
from docextract.api.servicio import (
    ArchivoInvalido,
    ExtractorNoDisponible,
    procesar,
    validar_pdf,
)
from docextract.pipeline import ExtractorDeImagen
from docextract.schemas import FORM_FIELDS, DocType
from docextract.validators.sepomex import SepomexCatalog, SepomexNotAvailableError

ROOT = Path(__file__).resolve().parents[1]
MUESTRAS = ROOT / "data" / "synthetic" / "samples"
ARCHIVOS = {
    DocType.CURP: "curp.pdf",
    DocType.INE: "ine.pdf",
    DocType.CSF: "csf.pdf",
    DocType.COMPROBANTE_DOMICILIO: "comprobante.pdf",
}
MAX_MB = 10.0
MAX_PAGINAS = 5

AVISO = "No subas documentos reales. Demo con datos sintéticos."
DESCRIPCIONES = {
    "train-00000": "Los 4 en PDF digital (capa de texto, sin OCR)",
    "train-00001": "Los 4 como foto de celular",
    "train-00002": "Los 4 escaneados",
    "train-00003": "La INE (foto) con un domicilio distinto al del comprobante",
    "train-00004": "Un apellido con errata en la constancia fiscal",
    "test-00000": "Mixtos, con un diseño de comprobante que el sistema no vio al desarrollarse",
}
CAMPOS = {
    "curp": "CURP",
    "rfc": "RFC",
    "nombre": "Nombre",
    "apellido_paterno": "Apellido paterno",
    "apellido_materno": "Apellido materno",
    "fecha_nacimiento": "Fecha de nacimiento",
    "nacionalidad": "Nacionalidad",
    "calle": "Calle",
    "numero_exterior": "Número exterior",
    "numero_interior": "Número interior",
    "colonia": "Colonia",
    "ciudad": "Ciudad o municipio",
    "estado": "Estado",
    "codigo_postal": "Código postal",
}
DOCUMENTOS = {
    DocType.CURP: "CURP",
    DocType.INE: "INE",
    DocType.CSF: "Constancia fiscal",
    DocType.COMPROBANTE_DOMICILIO: "Comprobante de domicilio",
}
AMARILLO = "background:#fff4ce;color:#3b2f00"
TEXTO_ROJO = "color:#5c0b12"
# La fuente web de Gradio mezcla letras de distinto grosor en las negritas (se ve en
# "TAPIA"); la del sistema trae negritas completas.
FUENTE = "font-family:system-ui,'Segoe UI',Roboto,Arial,sans-serif"
ROJO = f"background:#fde7e9;{TEXTO_ROJO}"
# El tema oscuro de Gradio pinta <b>, <i> y <code> en color claro: sobre los fondos claros
# de arriba no se leerían. Heredan el color del contenedor.
NEGRITA = '<b style="color:inherit">'
CURSIVA = '<i style="color:inherit">'
CODE = '<code style="color:inherit;background:#0000000f">'


# ---------------------------------------------------------------------------
# Estado: el extractor y el catálogo se cargan una vez
# ---------------------------------------------------------------------------
@dataclass
class Motor:
    imagen: ExtractorDeImagen
    catalog: SepomexCatalog | None
    pool: ThreadPoolExecutor


@cache
def motor() -> Motor:
    try:
        catalog: SepomexCatalog | None = SepomexCatalog.load_default()
    except SepomexNotAvailableError:
        catalog = None
    # 2 hilos: el Space gratis tiene 2 vCPU y el OCR usa CPU.
    return Motor(crear_extractor("ocr_reglas"), catalog, ThreadPoolExecutor(max_workers=2))


# ---------------------------------------------------------------------------
# Muestras
# ---------------------------------------------------------------------------
def muestras() -> list[tuple[str, str]]:
    """(etiqueta, persona_id) de las personas sintéticas versionadas, en orden de la demo."""
    disponibles = {p.name for p in MUESTRAS.glob("*/*-0*") if (p / "ground_truth.json").exists()}
    return [(f"{pid}: {desc}", pid) for pid, desc in DESCRIPCIONES.items() if pid in disponibles]


def carpeta_muestra(persona_id: str) -> Path:
    if persona_id not in DESCRIPCIONES:
        raise ValueError(f"Muestra desconocida: {persona_id!r}")
    return MUESTRAS / persona_id.split("-")[0] / persona_id


@cache
def fecha_de_referencia() -> date:
    """La "fecha de hoy" de las muestras: el comprobante se generó con fecha relativa a ella."""
    datos = json.loads((MUESTRAS / "dataset.json").read_text(encoding="utf-8"))
    return date.fromisoformat(datos["reference_date"])


def modalidades(persona_id: str) -> dict[str, str]:
    """Cómo se generó cada documento de la muestra (digital, escaneo, foto)."""
    carpeta = carpeta_muestra(persona_id)
    resultado = {}
    for linea in (carpeta.parent / "manifest.jsonl").read_text(encoding="utf-8").splitlines():
        doc = json.loads(linea)
        if doc["persona_id"] == persona_id:
            resultado[doc["doc_type"]] = doc["modality"]
    return resultado


def vista_previa(persona_id: str, ancho: int = 700) -> list[tuple[Any, str]]:
    """Primera página de cada documento de la muestra, para la galería."""
    import pypdfium2

    imagenes = []
    for doc, archivo in ARCHIVOS.items():
        pdf = pypdfium2.PdfDocument((carpeta_muestra(persona_id) / archivo).read_bytes())
        try:
            pagina = pdf[0]
            imagen = pagina.render(scale=ancho / pagina.get_size()[0]).to_pil()
        finally:
            pdf.close()
        imagenes.append((imagen, DOCUMENTOS[doc]))
    return imagenes


def procesar_muestra(persona_id: str) -> ExtractResponse:
    carpeta = carpeta_muestra(persona_id)
    pdfs = {doc: (carpeta / archivo).read_bytes() for doc, archivo in ARCHIVOS.items()}
    m = motor()
    return procesar(
        pdfs, imagen=m.imagen, hoy=fecha_de_referencia(), catalog=m.catalog, pool=m.pool
    )


# ---------------------------------------------------------------------------
# PDFs subidos
# ---------------------------------------------------------------------------
def leer_y_borrar(ruta: str | None, campo: str, carpeta_temporal: Path) -> bytes | None:
    """Lee el PDF subido y borra la copia temporal de Gradio.

    Solo borra dentro de ``carpeta_temporal`` (la de subidas de Gradio): nunca un archivo
    del repo ni uno que el usuario tenga en otra parte.
    """
    if not ruta:
        return None
    archivo = Path(ruta).resolve()
    try:
        with archivo.open("rb") as f:
            datos = f.read(int(MAX_MB * 1024 * 1024) + 1)
    finally:
        if archivo.is_relative_to(carpeta_temporal.resolve()):
            archivo.unlink(missing_ok=True)
    validar_pdf(datos, campo, max_mb=MAX_MB, max_paginas=MAX_PAGINAS)
    return datos


def procesar_subidos(rutas: dict[DocType, str | None], carpeta_temporal: Path) -> ExtractResponse:
    """Lanza :class:`ArchivoInvalido` si falta todo o un archivo no sirve."""
    pdfs: dict[DocType, bytes] = {}
    errores: list[ArchivoInvalido] = []
    for doc, ruta in rutas.items():
        try:
            datos = leer_y_borrar(ruta, doc.value, carpeta_temporal)
        except ArchivoInvalido as error:
            errores.append(error)  # se siguen leyendo (y borrando) los demás
            continue
        if datos is not None:
            pdfs[doc] = datos
    if errores:
        raise errores[0]
    if not pdfs:
        raise ArchivoInvalido(400, "SIN_DOCUMENTOS", "Sube al menos un PDF.", "")
    m = motor()
    return procesar(pdfs, imagen=m.imagen, hoy=date.today(), catalog=m.catalog, pool=m.pool)


# ---------------------------------------------------------------------------
# Presentación
# ---------------------------------------------------------------------------
def _e(texto: object) -> str:
    return html.escape(str(texto))


def formulario_html(resp: ExtractResponse) -> str:
    """El paso 2 de la guía de integración: campos a revisar resaltados, fuente y advertencias."""
    revisar = sum(getattr(resp, c).needs_review for c in FORM_FIELDS)
    partes = [
        f"<p>{NEGRITA}{len(FORM_FIELDS) - revisar} de {len(FORM_FIELDS)} campos listos</b>; "
        f"{revisar} para revisar (resaltados en amarillo).</p>"
    ]
    if resp.warnings:
        partes.append(
            f'<div style="{ROJO};{FUENTE};padding:8px 12px;border-radius:6px;margin:8px 0">'
        )
        partes.append(f"{NEGRITA}Advertencias generales</b><ul style='margin:4px 0'>")
        partes += [
            f'<li style="{TEXTO_ROJO}">{CODE}{_e(w.code)}</code>: {_e(w.message)}</li>'
            for w in resp.warnings
        ]
        partes.append("</ul></div>")

    partes.append(
        f'<table style="width:100%;border-collapse:collapse;{FUENTE}">'
        "<thead><tr>"
        + "".join(
            f'<th style="text-align:left;padding:6px;border-bottom:2px solid #8888">{t}</th>'
            for t in ("Campo", "Valor", "Tomado de", "Advertencias")
        )
        + "</tr></thead><tbody>"
    )
    for campo in FORM_FIELDS:
        f = getattr(resp, campo)
        # El color va en cada celda: el tema oscuro de Gradio les pone el suyo a <td>.
        celda = "padding:6px;border-bottom:1px solid #8884" + (
            f";{AMARILLO}" if f.needs_review else ""
        )
        if f.value is None:
            valor = f"{CURSIVA}no encontrado</i>"
        elif f.value == "":
            valor = f"{CURSIVA}(no tiene)</i>"
        else:
            valor = f"{NEGRITA}{_e(f.value)}</b>"
        fuente = DOCUMENTOS[f.source_doc] if f.source_doc else "-"
        avisos = "<br>".join(f"{CODE}{_e(w.code)}</code> {_e(w.message)}" for w in f.warnings)
        marca = "⚠ " if f.needs_review else "✓ "
        partes.append(
            "<tr>"
            f'<td style="{celda}">{marca}{CAMPOS[campo]}</td>'
            f'<td style="{celda}">{valor}</td>'
            f'<td style="{celda}">{fuente}</td>'
            f'<td style="{celda};font-size:0.9em">{avisos}</td>'
            "</tr>"
        )
    partes.append("</tbody></table>")
    return "".join(partes)


def documentos_md(resp: ExtractResponse, modos: dict[str, str] | None = None) -> str:
    """Cómo se leyó cada documento: capa de texto o OCR, y cuánto tardó."""
    filas = ["| Documento | Cómo se leyó | Tiempo |", "|---|---|---:|"]
    for d in resp.documentos:
        ruta = "capa de texto del PDF" if d.ruta == "texto" else "OCR (escaneo o foto)"
        if modos and d.doc_type.value in modos:
            ruta += f" · generado como {modos[d.doc_type.value]}"
        tiempo = _duracion(d.latency_ms)
        filas.append(f"| {DOCUMENTOS[d.doc_type]} | {ruta} | {tiempo} |")
    return "\n".join(filas)


def _duracion(ms: float | None) -> str:
    """ "40 ms" o "2.3 s": con décimas de segundo, lo rápido salía como "0.0 s"."""
    if ms is None:
        return "-"
    return f"{ms:.0f} ms" if ms < 1000 else f"{ms / 1000:.1f} s"


def error_html(error: ArchivoInvalido | ExtractorNoDisponible) -> str:
    if isinstance(error, ArchivoInvalido):
        doc = next((DOCUMENTOS[d] for d in DocType if d.value == error.campo), "")
        texto = f"{doc}: {error.message}" if doc else error.message
        codigo = error.code
    else:
        texto, codigo = "El OCR falló con uno de los documentos; intenta de nuevo.", "OCR_FALLO"
    return (
        f'<div style="{ROJO};padding:8px 12px;border-radius:6px">'
        f"{CODE}{_e(codigo)}</code> {_e(texto)}</div>"
    )


def nota_sepomex(catalog: SepomexCatalog | None) -> str:
    if catalog is not None:
        return "El domicilio se valida contra el catálogo de códigos postales de SEPOMEX."
    return (
        "En esta demo el domicilio **no se valida contra el catálogo de SEPOMEX**: su licencia "
        "no permite redistribuirlo. En el repositorio, `make sepomex` lo descarga."
    )


# ---------------------------------------------------------------------------
# Interfaz
# ---------------------------------------------------------------------------
def construir() -> Any:
    import gradio as gr
    from gradio.utils import get_upload_folder

    m = motor()
    opciones = muestras()
    carpeta_temporal = Path(get_upload_folder())

    def ver_muestra(persona_id: str):
        try:
            resp = procesar_muestra(persona_id)
        except ExtractorNoDisponible as error:
            return error_html(error), "", None, vista_previa(persona_id)
        return (
            formulario_html(resp),
            documentos_md(resp, modalidades(persona_id)),
            resp.model_dump(mode="json"),
            vista_previa(persona_id),
        )

    def ver_subidos(curp: str | None, ine: str | None, csf: str | None, comp: str | None):
        rutas = {
            DocType.CURP: curp,
            DocType.INE: ine,
            DocType.CSF: csf,
            DocType.COMPROBANTE_DOMICILIO: comp,
        }
        try:
            resp = procesar_subidos(rutas, carpeta_temporal)
        except (ArchivoInvalido, ExtractorNoDisponible) as error:
            return error_html(error), "", None, None, None, None, None
        # Los componentes de archivo se vacían: su copia temporal ya se borró.
        return formulario_html(resp), documentos_md(resp), resp.model_dump(mode="json"), *[None] * 4

    with gr.Blocks(
        title="Extracción de documentos mexicanos",
        delete_cache=(600, 600),
        analytics_enabled=False,  # Gradio no manda telemetría
    ) as demo:
        gr.Markdown(
            "# Extracción de documentos oficiales mexicanos\n"
            "Sube CURP, INE, constancia de situación fiscal y comprobante de domicilio, y el "
            "sistema prellena el formulario de alta: dice de qué documento salió cada dato y "
            "resalta lo que hay que revisar. "
            "[Código y resultados](https://github.com/LeonelNV/extraccion-documentos-mx)."
        )
        gr.HTML(
            f'<div style="{ROJO};padding:10px 14px;border-radius:6px;font-size:1.1em">'
            f"⚠ {NEGRITA}{AVISO}</b> Las personas, CURP, RFC y domicilios de las muestras son "
            "ficticios.</div>"
        )
        gr.Markdown(
            "Escaneos y fotos se leen con **OCR (Tesseract) + reglas**, en CPU; los PDFs "
            "digitales, por su capa de texto. " + nota_sepomex(m.catalog)
        )
        with gr.Tab("Muestras sintéticas"):
            persona = gr.Radio(
                choices=opciones,
                value=opciones[0][1] if opciones else None,
                label="Persona ficticia",
            )
            boton_muestra = gr.Button("Prellenar el formulario", variant="primary")
            galeria = gr.Gallery(
                label="Documentos de la muestra",
                columns=4,
                height=320,
                object_fit="contain",  # la página completa, sin recortar
            )
        with gr.Tab("Tus PDFs (sintéticos)"):
            gr.Markdown(
                "Hasta 4 PDFs, de 10 MB y 5 páginas como máximo. Se leen en memoria y la "
                "copia temporal se borra al terminar. **No subas documentos reales.**"
            )
            with gr.Row():
                archivos = [
                    gr.File(label=DOCUMENTOS[doc], file_types=[".pdf"], type="filepath")
                    for doc in ARCHIVOS
                ]
            boton_subidos = gr.Button("Prellenar con mis PDFs", variant="primary")

        gr.Markdown("## Formulario prellenado")
        formulario = gr.HTML()
        documentos = gr.Markdown()
        with gr.Accordion("Respuesta JSON (el contrato de la API)", open=False):
            crudo = gr.JSON()

        boton_muestra.click(
            ver_muestra,
            inputs=persona,
            outputs=[formulario, documentos, crudo, galeria],
            concurrency_limit=1,
        )
        boton_subidos.click(
            ver_subidos,
            inputs=archivos,
            outputs=[formulario, documentos, crudo, *archivos],
            concurrency_limit=1,
        )
    return demo


def main() -> None:
    configurar_logs()
    demo = construir()
    demo.queue(default_concurrency_limit=1)
    demo.launch(
        server_name=os.environ.get("GRADIO_SERVER_NAME", "127.0.0.1"),
        server_port=int(os.environ.get("GRADIO_SERVER_PORT", "7860")),
        max_file_size=f"{MAX_MB:g}mb",
    )


if __name__ == "__main__":
    main()
