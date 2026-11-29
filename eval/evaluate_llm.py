"""Compara los extractores de imagen A (OCR + reglas), B (OCR + LLM), C1 (visión en Bedrock)
y C2 (Donut, local).

    uv run python eval/evaluate_llm.py --split test --solo-cache   # make eval: gratis
    uv run python eval/evaluate_llm.py --split test         # make eval-llm: llama a Bedrock
    uv run python eval/evaluate_llm.py --split val          # elegir modelos (desarrollo)
    uv run python eval/evaluate_llm.py --split val --limite 8 --no-save   # piloto barato

Sin ``--solo-cache`` **cuesta dinero** (Amazon Bedrock). Con ``--solo-cache`` B y C1 solo
responden de la caché y nunca llaman a AWS; un extractor al que le falte una respuesta se
omite del reporte (compararlo con menos documentos no sería justo).

**Solo acepta el dataset sintético**: se niega a leer documentos fuera de
``data/synthetic/``. Nunca se usa con ``data/real/``: ``eval_private.py`` no llama a Bedrock.

C2 (Donut) entra si hay pesos en ``models/donut/`` (``make donut-descargar``) y PyTorch
instalado (``uv sync --group donut``); si no, se omite con un aviso. Corre en la GPU local y
su salida se guarda en ``data/cache/donut/``.

Control del gasto:

- ``--presupuesto`` (USD, por defecto 10) es el tope **acumulado** de todas las corridas:
  el gasto se lleva en ``data/cache/llm/gasto.json``. Antes de cada llamada se aparta el
  peor caso; si pasaría el tope, la corrida se detiene.
- Las respuestas se guardan en ``data/cache/llm/`` por hash de la petición: repetir una
  corrida no vuelve a llamar ni a cobrar. El costo reportado por documento es el de la
  llamada original.

Escribe ``reports/comparacion.{md,csv}`` (test) o ``reports/comparacion_val.{md,csv}`` (val)
y el detalle en ``reports/runs/``. Los modelos se eligen en val; test solo reporta.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path

from docextract.comparison import etiqueta, summarize_comparison, to_csv_rows, to_markdown
from docextract.dataset import DocumentTruth
from docextract.evaluation import DocumentEval, evaluate_image_result, load_manifest
from docextract.extractors.bedrock_vlm import LADO, BedrockVlmExtractor
from docextract.extractors.donut import pesos_disponibles
from docextract.extractors.ocr_llm import OcrLlmExtractor
from docextract.extractors.ocr_rules import OcrRulesExtractor
from docextract.llm.bedrock import (
    BedrockClient,
    LlmCache,
    Presupuesto,
    PresupuestoAgotadoError,
    SinCacheError,
    precios,
)
from docextract.llm.prompts import PROMPT_VERSION
from docextract.ocr import OcrCache, OcrConfig, ocr_many

ROOT = Path(__file__).resolve().parents[1]
SINTETICOS = ROOT / "data" / "synthetic"
OCR_CACHE = ROOT / "data" / "cache" / "ocr"
LLM_CACHE = ROOT / "data" / "cache" / "llm"
DONUT_CACHE = ROOT / "data" / "cache" / "donut"
DONUT_PESOS = ROOT / "models" / "donut"
MODELOS_B = ("amazon.nova-micro-v1:0", "amazon.nova-lite-v1:0", "amazon.nova-pro-v1:0")
MODELOS_C1 = ("amazon.nova-lite-v1:0", "amazon.nova-pro-v1:0", "qwen.qwen3-vl-235b-a22b")


def solo_sinteticos(data: Path) -> None:
    """Bedrock solo recibe documentos sintéticos."""
    data = data.resolve()
    if data != SINTETICOS.resolve() and SINTETICOS.resolve() not in data.parents:
        raise SystemExit(f"Solo se evalúan con Bedrock datos de {SINTETICOS}, no {data}.")


class Gasto:
    """Gasto acumulado en Bedrock de todas las corridas (no se versiona)."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def leer(self) -> float:
        if not self.path.exists():
            return 0.0
        return float(json.loads(self.path.read_text(encoding="utf-8"))["gastado_usd"])

    def guardar(self, gastado: float) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"gastado_usd": round(gastado, 6), "actualizado_utc": datetime.now(UTC).isoformat()}
        self.path.write_text(json.dumps(data) + "\n", encoding="utf-8")


def cargar_donut(model_dir: Path, fp16: bool, avisos: list[str]):
    """El extractor C2, o ``None`` con un aviso si faltan los pesos o PyTorch."""
    if not pesos_disponibles(model_dir):
        avisos.append(
            "C2 (Donut): omitido, no hay pesos en models/donut/ (`make donut-descargar`)."
        )
        return None
    try:
        from docextract.extractors.donut import DonutExtractor

        return DonutExtractor(model_dir, fp16=fp16, cache_dir=DONUT_CACHE)
    except ImportError:
        avisos.append("C2 (Donut): omitido, falta PyTorch (`uv sync --group donut`).")
        return None


def dispositivo(donut) -> str:
    if donut.device == "cpu":
        return "CPU (float32)"
    nombre = donut._torch.cuda.get_device_name(0)
    return f"{nombre} ({'float16' if donut.fp16 else 'float32'})"


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data", type=Path, default=SINTETICOS)
    parser.add_argument("--split", default="test", choices=("val", "test"))
    parser.add_argument("--out", type=Path, default=ROOT / "reports")
    parser.add_argument("--modelos-b", nargs="*", default=list(MODELOS_B))
    parser.add_argument("--modelos-c1", nargs="*", default=list(MODELOS_C1))
    parser.add_argument("--lado", type=int, default=LADO, help="píxeles del lado mayor (C1)")
    parser.add_argument("--presupuesto", type=float, default=10.0, help="tope acumulado, USD")
    parser.add_argument("--workers", type=int, default=4, help="llamadas en paralelo")
    parser.add_argument("--limite", type=int, default=0, help="solo los primeros N documentos")
    parser.add_argument("--no-save", action="store_true", help="solo imprime el resumen")
    parser.add_argument("--errores", type=int, default=0, help="muestra N campos con error")
    parser.add_argument(
        "--solo-cache", action="store_true", help="B y C1 solo de la caché: no llama a AWS"
    )
    parser.add_argument("--donut", type=Path, default=DONUT_PESOS, help="pesos de C2")
    parser.add_argument("--sin-donut", action="store_true", help="no evalúa C2")
    parser.add_argument("--donut-fp16", action="store_true", help="C2 en float16 (GPU)")
    args = parser.parse_args(argv)

    solo_sinteticos(args.data)
    if not (args.data / args.split / "manifest.jsonl").exists():
        print(f"No hay dataset en {args.data}. Genéralo con `make synth`.", file=sys.stderr)
        return 1
    documents = [d for d in load_manifest(args.data, args.split) if d.image]
    if args.limite:
        documents = documents[: args.limite]

    # OCR (extractor A y entrada del B), con la misma caché que make eval.
    ocr_config, ocr_cache = OcrConfig(), OcrCache(OCR_CACHE)
    ocr_many([args.data / d.pdf for d in documents], ocr_cache, ocr_config, workers=4)

    gasto = Gasto(LLM_CACHE / "gasto.json")
    presupuesto = Presupuesto(args.presupuesto, gastado_usd=gasto.leer())
    inicial = presupuesto.gastado_usd
    bedrock = BedrockClient(
        presupuesto=presupuesto, cache=LlmCache(LLM_CACHE), solo_cache=args.solo_cache
    )
    extractores = [OcrRulesExtractor(config=ocr_config, cache=ocr_cache)]
    extractores += [
        OcrLlmExtractor(m, bedrock=bedrock, ocr_cache=ocr_cache) for m in args.modelos_b
    ]
    extractores += [
        BedrockVlmExtractor(m, bedrock=bedrock, lado=args.lado) for m in args.modelos_c1
    ]
    avisos: list[str] = []
    donut = None if args.sin_donut else cargar_donut(args.donut, args.donut_fp16, avisos)
    if donut is not None:
        extractores.append(donut)

    def evaluar(extractor, truth: DocumentTruth) -> DocumentEval:
        pdf = (args.data / truth.pdf).read_bytes()
        out = extractor.extract_pdf(pdf, truth.doc_type)
        valida = getattr(out, "valida", True)
        return evaluate_image_result(truth, out.result, respuesta_valida=valida)

    print(
        f"{len(documents)} documentos x {len(extractores)} extractores, split {args.split}. "
        f"Gastado antes: ${inicial:.4f} de ${args.presupuesto:.2f}."
    )
    evals: list[DocumentEval] = []
    detenido = None
    sin_cache: dict[str, int] = {}
    pool = ThreadPoolExecutor(max_workers=args.workers)
    try:
        futures = {pool.submit(evaluar, x, d): x.name for x in extractores for d in documents}
        for i, future in enumerate(as_completed(futures), 1):
            try:
                evals.append(future.result())
            except SinCacheError:
                sin_cache[futures[future]] = sin_cache.get(futures[future], 0) + 1
            except PresupuestoAgotadoError as error:
                detenido = str(error)
                break
            if i % 50 == 0 or i == len(futures):
                print(f"  {i}/{len(futures)}  ${presupuesto.gastado_usd:.4f}", end="\r")
    except BaseException:
        # Un error inesperado no debe dejar corriendo (y cobrando) lo que falta.
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
        gasto.guardar(presupuesto.gastado_usd)
    print()
    print(
        f"Gasto de esta corrida: ${presupuesto.gastado_usd - inicial:.4f} USD "
        f"(acumulado ${presupuesto.gastado_usd:.4f} de ${args.presupuesto:.2f})."
    )
    if detenido:
        print(f"Corrida detenida por el tope: {detenido}", file=sys.stderr)
        return 2

    for name, faltan in sin_cache.items():
        avisos.append(
            f"{etiqueta(name)}: omitido, a {faltan} de {len(documents)} documentos les falta la "
            "respuesta en la caché (`make eval-llm` la completa, con costo)."
        )
    evals = [e for e in evals if e.extractor not in sin_cache]
    extractores = [x for x in extractores if x.name not in sin_cache]
    for aviso in avisos:
        print(f"Aviso: {aviso}", file=sys.stderr)

    orden = {x.name: i for i, x in enumerate(extractores)}
    docs = {d.pdf: i for i, d in enumerate(documents)}
    evals.sort(key=lambda e: (orden[e.extractor], docs[e.truth.pdf]))
    summary = summarize_comparison(evals)
    nota = f"Imagen para C1: JPEG en color, {args.lado} px de lado mayor. Prompt v{PROMPT_VERSION}."
    if donut is not None:
        meta = donut.meta
        nota += (
            f" C2: Donut ajustado en Kaggle (época {meta.get('epoca')}, entrada "
            f"{meta['tamano'][0]}x{meta['tamano'][1]}), inferencia en {dispositivo(donut)}; "
            "costo $0 (no cuenta la electricidad ni el entrenamiento)."
        )
    if args.solo_cache:
        nota += " B y C1 salen de la caché (`make eval`): su costo es el de la corrida original."
    if avisos:
        nota += "\n\n" + "\n".join(f"- {a}" for a in avisos)
    markdown = to_markdown(
        summary, title=f"Comparación de extractores de imagen, split {args.split}", nota=nota
    )
    print(markdown)

    if args.errores:
        shown = 0
        for e in evals:
            for name, f in e.fields.items():
                if not f.match and shown < args.errores:
                    # Datos sintéticos: se pueden mostrar.
                    ident = (
                        f"{e.extractor} {e.truth.persona_id} {e.truth.doc_type} {e.truth.modality}"
                    )
                    print(f"  {ident} {name}: {f.predicted!r} vs {f.truth!r}")
                    shown += 1

    if args.no_save or args.limite:
        return 0
    sufijo = "" if args.split == "test" else f"_{args.split}"
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"comparacion{sufijo}.md").write_text(markdown, encoding="utf-8")
    rows = to_csv_rows(summary, split=args.split)
    with (args.out / f"comparacion{sufijo}.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    now = datetime.now(UTC)
    run = {
        "fecha_utc": now.isoformat(timespec="seconds"),
        "split": args.split,
        "extractores": [x.name for x in extractores],
        "lado_c1": args.lado,
        "prompt": PROMPT_VERSION,
        "solo_cache": args.solo_cache,
        "donut": None if donut is None else {**donut.meta, "dispositivo": dispositivo(donut)},
        "avisos": avisos,
        "ocr": ocr_config.key(),
        "precios": {k: precios()[k] for k in ("fuente", "fecha", "region")},
        "gasto_corrida_usd": round(presupuesto.gastado_usd - inicial, 6),
        "resumen": summary,
    }
    runs = args.out / "runs"
    runs.mkdir(exist_ok=True)
    path = runs / f"{now:%Y%m%dT%H%M%SZ}_comparacion_{args.split}.json"
    path.write_text(json.dumps(run, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Escrito: {args.out / f'comparacion{sufijo}.md'}, .csv y {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
