"""Evalúa el formulario fusionado por persona: los 4 documentos de cada una, de punta a punta.

    uv run python eval/evaluate_fusion.py                 # test (make eval): gratis
    uv run python eval/evaluate_fusion.py --split val --umbrales   # calibrar needs_review

Cada documento va por la ruta que le toca: capa de texto (digitales) o el extractor de
imagen (escaneos y fotos). Se compara una configuración por extractor de imagen: A (OCR +
reglas, el de la API), B con Nova Pro, C1 con Qwen3-VL y C2 (Donut, si hay pesos). B y C1
salen **solo de la caché** (nunca llama a AWS); C2, de su caché o de la GPU local.

Mide, contra ``ground_truth.json`` de cada persona:

- campos correctos y **formularios 100% correctos**;
- **revisión**: de los campos mal leídos, cuántos quedan marcados ``needs_review`` (los que
  no, son errores que llegarían a la FEA sin que nadie los mire) y, de los bien leídos,
  cuántos se marcan sin necesidad;
- **advertencias de cruce**: si aparecen las inconsistencias que el generador inyectó a
  propósito y cuántas personas reciben una advertencia que no corresponde.

``hoy`` es la fecha de referencia del generador (``dataset.json``), para que la antigüedad
de los comprobantes no dependa del día en que se corre.

Escribe ``reports/fusion.{md,csv}`` (test) o ``reports/fusion_val.{md,csv}`` (val).
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from evaluate_llm import (
    DONUT_PESOS,
    LLM_CACHE,
    OCR_CACHE,
    SINTETICOS,
    cargar_donut,
    solo_sinteticos,
)

from docextract.comparison import etiqueta
from docextract.config import ValidationConfig
from docextract.dataset import DatasetInfo, PersonTruth
from docextract.evaluation import field_matches
from docextract.extractors.bedrock_vlm import BedrockVlmExtractor
from docextract.extractors.ocr_llm import OcrLlmExtractor
from docextract.extractors.ocr_rules import OcrRulesExtractor
from docextract.fuse import fusionar
from docextract.llm.bedrock import BedrockClient, LlmCache, SinCacheError
from docextract.ocr import OcrCache, OcrConfig
from docextract.pipeline import leer_documento
from docextract.router import RouteKind
from docextract.schemas import FORM_FIELDS, ExtractionResult, PrefilledForm, WarningCode
from docextract.validators import SepomexCatalog

ROOT = Path(__file__).resolve().parents[1]
MODELO_B = "amazon.nova-pro-v1:0"
MODELO_C1 = "qwen.qwen3-vl-235b-a22b"
CRUCE = {
    WarningCode.NOMBRE_NO_COINCIDE,
    WarningCode.DOMICILIO_NO_COINCIDE,
    WarningCode.RFC_NO_COINCIDE_CON_CURP,
    WarningCode.CURP_DATOS_NO_COINCIDEN,
    WarningCode.CURP_NACIDO_EN_EXTRANJERO,
    WarningCode.COMPROBANTE_ANTIGUO,
}
"""Advertencias que comparan documentos o reglas de negocio: las que el generador inyecta."""
UMBRALES = (0.0, 0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.92, 0.95, 0.97, 0.99, 1.0)


@dataclass
class Persona:
    truth: PersonTruth
    form: PrefilledForm
    latencia_ms: float = 0.0
    costo_usd: float = 0.0


@dataclass
class Resumen:
    nombre: str
    personas: int = 0
    formularios_ok: int = 0
    campos: int = 0
    campos_ok: int = 0
    errores: int = 0
    errores_marcados: int = 0
    ok_marcados: int = 0
    sin_errores_ocultos: int = 0
    esperadas: int = 0
    esperadas_detectadas: int = 0
    personas_limpias: int = 0
    limpias_con_falsa: int = 0
    falsas: Counter = field(default_factory=Counter)
    por_campo: Counter = field(default_factory=Counter)
    latencias: list[float] = field(default_factory=list)
    costo_usd: float = 0.0


def _valor(form: PrefilledForm, campo: str) -> str | None:
    value = getattr(form, campo).value
    return value.isoformat() if isinstance(value, date) else value


def _codigos(form: PrefilledForm) -> set[WarningCode]:
    codigos = {w.code for w in form.warnings}
    for campo in FORM_FIELDS:
        codigos |= {w.code for w in getattr(form, campo).warnings}
    return codigos


def resumir(nombre: str, personas: list[Persona], umbral: float | None = None) -> Resumen:
    """``umbral`` recalcula ``needs_review`` con otro umbral de confianza (calibración)."""
    r = Resumen(nombre)
    for p in personas:
        r.personas += 1
        todos_ok, oculto = True, False
        for campo in FORM_FIELDS:
            f = getattr(p.form, campo)
            ok = field_matches(campo, _valor(p.form, campo), p.truth.form[campo])
            marcado = f.needs_review
            if umbral is not None:
                otras = [w for w in f.warnings if w.code is not WarningCode.CONFIANZA_BAJA]
                marcado = bool(otras) or (f.value is not None and f.confidence < umbral)
            r.campos += 1
            r.campos_ok += ok
            r.por_campo[campo] += ok
            if ok:
                r.ok_marcados += marcado
            else:
                todos_ok = False
                r.errores += 1
                r.errores_marcados += marcado
                oculto |= not marcado
        r.formularios_ok += todos_ok
        r.sin_errores_ocultos += not oculto
        codigos = _codigos(p.form)
        esperadas = {w.code for w in p.truth.expected_warnings}
        r.esperadas += len(esperadas)
        r.esperadas_detectadas += len(esperadas & codigos)
        falsas = (codigos & CRUCE) - esperadas
        if not esperadas:
            r.personas_limpias += 1
            r.limpias_con_falsa += bool(falsas)
        r.falsas.update(falsas)
        r.latencias.append(p.latencia_ms)
        r.costo_usd += p.costo_usd
    return r


def _pct(a: int, b: int) -> str:
    return f"{100 * a / b:.1f}%" if b else "-"


def _p50(valores: list[float]) -> str:
    if not valores:
        return "-"
    valores = sorted(valores)
    return f"{valores[len(valores) // 2] / 1000:.1f} s"


def a_markdown(resumenes: list[Resumen], *, split: str, nota: str) -> str:
    lineas = [
        f"# Formulario fusionado por persona, split {split}",
        "",
        "Generado por `eval/evaluate_fusion.py` (`make eval`). No editar a mano. Cada persona "
        "sube sus 4 documentos; los digitales van por la capa de texto y los escaneos y "
        "fotos por el extractor de imagen de cada fila.",
        "",
        nota,
        "",
        "## Resumen",
        "",
        "| Extractor de imagen | Personas | Formularios 100% correctos | Campos correctos "
        "| Errores marcados para revisión | Formularios sin errores ocultos "
        "| Campos correctos marcados | Latencia p50 (suma de 4) | Costo por persona |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in resumenes:
        lineas.append(
            f"| {etiqueta(r.nombre)} | {r.personas} | {_pct(r.formularios_ok, r.personas)} "
            f"| {_pct(r.campos_ok, r.campos)} "
            f"| {_pct(r.errores_marcados, r.errores)} ({r.errores_marcados} de {r.errores}) "
            f"| {_pct(r.sin_errores_ocultos, r.personas)} "
            f"| {_pct(r.ok_marcados, r.campos_ok)} | {_p50(r.latencias)} "
            f"| ${r.costo_usd / max(r.personas, 1):.5f} |"
        )
    lineas += [
        "",
        "- **Errores marcados para revisión:** de los campos que quedaron mal, cuántos tienen "
        "`needs_review`. Un error sin marcar llega a la FEA sin que nadie lo mire.",
        "- **Formularios sin errores ocultos:** todos sus errores (si tiene) están marcados.",
        "- **Campos correctos marcados:** revisiones de más; cuestan tiempo, no exactitud.",
        "",
        "## Advertencias de cruce entre documentos",
        "",
        "El generador inyecta inconsistencias a propósito (domicilio de la INE distinto, "
        "comprobante antiguo, errata en un apellido, nacido en el extranjero, RFC distinto de "
        "la CURP por reglas del SAT). Una advertencia de cruce en una persona sin "
        "inconsistencias es una falsa alarma.",
        "",
        "| Extractor de imagen | Inconsistencias detectadas | Personas sin inconsistencias "
        "con alguna falsa alarma | Falsas alarmas más comunes |",
        "|---|---:|---:|---|",
    ]
    for r in resumenes:
        comunes = ", ".join(f"{c.value} ({n})" for c, n in r.falsas.most_common(3)) or "-"
        lineas.append(
            f"| {etiqueta(r.nombre)} "
            f"| {_pct(r.esperadas_detectadas, r.esperadas)} "
            f"({r.esperadas_detectadas} de {r.esperadas}) "
            f"| {_pct(r.limpias_con_falsa, r.personas_limpias)} "
            f"({r.limpias_con_falsa} de {r.personas_limpias}) | {comunes} |"
        )
    lineas += [
        "",
        "## Exactitud por campo",
        "",
        "| Campo | " + " | ".join(etiqueta(r.nombre) for r in resumenes) + " |",
        "|---|" + "---:|" * len(resumenes),
    ]
    for campo in FORM_FIELDS:
        celdas = " | ".join(_pct(r.por_campo[campo], r.personas) for r in resumenes)
        lineas.append(f"| {campo} | {celdas} |")
    return "\n".join(lineas) + "\n"


def a_csv(resumenes: list[Resumen], split: str) -> list[dict[str, object]]:
    filas = []
    for r in resumenes:
        filas.append(
            {
                "split": split,
                "extractor": r.nombre,
                "personas": r.personas,
                "formularios_100": round(r.formularios_ok / max(r.personas, 1), 4),
                "campos_correctos": round(r.campos_ok / max(r.campos, 1), 4),
                "errores": r.errores,
                "errores_marcados": r.errores_marcados,
                "sin_errores_ocultos": round(r.sin_errores_ocultos / max(r.personas, 1), 4),
                "correctos_marcados": round(r.ok_marcados / max(r.campos_ok, 1), 4),
                "inconsistencias": r.esperadas,
                "inconsistencias_detectadas": r.esperadas_detectadas,
                "limpias_con_falsa_alarma": r.limpias_con_falsa,
                "personas_limpias": r.personas_limpias,
                "costo_por_persona_usd": round(r.costo_usd / max(r.personas, 1), 6),
            }
        )
    return filas


def cargar_personas(data: Path, split: str) -> list[PersonTruth]:
    carpetas = sorted((data / split).glob("*/ground_truth.json"))
    return [PersonTruth.model_validate_json(p.read_text(encoding="utf-8")) for p in carpetas]


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data", type=Path, default=SINTETICOS)
    parser.add_argument("--split", default="test", choices=("val", "test"))
    parser.add_argument("--out", type=Path, default=ROOT / "reports")
    parser.add_argument("--sin-donut", action="store_true", help="no evalúa C2")
    parser.add_argument("--umbrales", action="store_true", help="barrido del umbral de revisión")
    parser.add_argument("--no-save", action="store_true", help="solo imprime")
    parser.add_argument("--errores", type=int, default=0, help="muestra N campos con error (A)")
    args = parser.parse_args(argv)

    solo_sinteticos(args.data)
    info_path = args.data / "dataset.json"
    if not info_path.exists():
        print(f"No hay dataset en {args.data}. Genéralo con `make synth`.", file=sys.stderr)
        return 1
    hoy = DatasetInfo.model_validate_json(info_path.read_text(encoding="utf-8")).reference_date
    personas = cargar_personas(args.data, args.split)
    catalog = SepomexCatalog.load_default()
    config = ValidationConfig()

    ocr_config, ocr_cache = OcrConfig(), OcrCache(OCR_CACHE)
    bedrock = BedrockClient(cache=LlmCache(LLM_CACHE), solo_cache=True)
    extractores = [
        OcrRulesExtractor(config=ocr_config, cache=ocr_cache),
        OcrLlmExtractor(MODELO_B, bedrock=bedrock, ocr_cache=ocr_cache),
        BedrockVlmExtractor(MODELO_C1, bedrock=bedrock),
    ]
    avisos: list[str] = []
    donut = None if args.sin_donut else cargar_donut(DONUT_PESOS, False, avisos)
    if donut is not None:
        extractores.append(donut)

    # La ruta de texto no depende del extractor de imagen: se lee una vez.
    documentos = [(p, d) for p in personas for d in p.documents]
    pdfs = {d.pdf: (args.data / d.pdf).read_bytes() for _, d in documentos}
    texto = {d.pdf: leer_documento(pdfs[d.pdf], d.doc_type, None) for _, d in documentos}

    def leer(extractor, d) -> ExtractionResult:
        leido = texto[d.pdf]
        if leido.ruta is RouteKind.TEXT:
            return leido.result
        return leer_documento(pdfs[d.pdf], d.doc_type, extractor).result

    resumenes, porextractor = [], {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for extractor in extractores:
            try:
                resultados = list(pool.map(lambda d, x=extractor: leer(x, d[1]), documentos))
            except SinCacheError:
                avisos.append(
                    f"{etiqueta(extractor.name)}: omitido, le faltan respuestas en la caché "
                    "(`make eval-llm`)."
                )
                continue
            por_persona: dict[str, list[ExtractionResult]] = {}
            for (p, _), result in zip(documentos, resultados, strict=True):
                por_persona.setdefault(p.persona_id, []).append(result)
            evaluadas = []
            for p in personas:
                docs = por_persona[p.persona_id]
                form = fusionar(docs, hoy=hoy, catalog=catalog, config=config)
                evaluadas.append(
                    Persona(
                        p,
                        form,
                        latencia_ms=sum(r.latency_ms or 0.0 for r in docs),
                        costo_usd=sum(r.usage.estimated_cost_usd for r in docs if r.usage),
                    )
                )
            porextractor[extractor.name] = evaluadas
            resumenes.append(resumir(extractor.name, evaluadas))

    for aviso in avisos:
        print(f"Aviso: {aviso}", file=sys.stderr)

    if args.umbrales:
        print(f"Barrido del umbral de revisión ({args.split}); actual {config.review_threshold}")
        for nombre, evaluadas in porextractor.items():
            print(f"\n{etiqueta(nombre)}")
            print("  umbral  errores marcados  sin errores ocultos  correctos marcados")
            for umbral in UMBRALES:
                r = resumir(nombre, evaluadas, umbral)
                print(
                    f"  {umbral:5.2f}   {_pct(r.errores_marcados, r.errores):>8} "
                    f"({r.errores_marcados:3}/{r.errores:3})   "
                    f"{_pct(r.sin_errores_ocultos, r.personas):>8}           "
                    f"{_pct(r.ok_marcados, r.campos_ok):>8}"
                )

    if args.errores and porextractor:
        mostrados = 0
        for p in next(iter(porextractor.values())):
            for campo in FORM_FIELDS:
                valor = _valor(p.form, campo)
                if mostrados < args.errores and not field_matches(
                    campo, valor, p.truth.form[campo]
                ):
                    f = getattr(p.form, campo)
                    codigos = [w.code.value for w in f.warnings]
                    # Datos sintéticos: se pueden mostrar.
                    print(
                        f"  {p.truth.persona_id} {campo}: {valor!r} vs {p.truth.form[campo]!r} "
                        f"({f.source_doc.value if f.source_doc else '-'}, {codigos})"
                    )
                    mostrados += 1

    nota = (
        f"Fecha de referencia para la antigüedad del comprobante: {hoy.isoformat()} "
        f"(la del generador). Umbral de revisión: confianza < {config.review_threshold}. "
        "B y C1 salen de la caché de `make eval-llm`; su costo es el de esa corrida."
    )
    if donut is not None:
        nota += f" C2: Donut, época {donut.meta.get('epoca')}, en la GPU local."
    if avisos:
        nota += "\n\n" + "\n".join(f"- {a}" for a in avisos)
    markdown = a_markdown(resumenes, split=args.split, nota=nota)
    print(markdown)
    if args.no_save:
        return 0
    sufijo = "" if args.split == "test" else f"_{args.split}"
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"fusion{sufijo}.md").write_text(markdown, encoding="utf-8")
    filas = a_csv(resumenes, args.split)
    with (args.out / f"fusion{sufijo}.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(filas[0]))
        writer.writeheader()
        writer.writerows(filas)
    print(f"Escrito: {args.out / f'fusion{sufijo}.md'} y .csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
