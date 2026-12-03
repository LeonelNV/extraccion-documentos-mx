"""Prepara train y val del dataset sintético para entrenar Donut en Kaggle.

    uv run python training/preparar_donut.py            # make donut-datos

Por cada documento de train y val (digitales, escaneos y fotos):

- rasteriza la página 1 del PDF como JPEG con la misma función que usa la inferencia
  (``pdf_a_imagenes``, lado mayor ``donut_formato.LADO``);
- escribe la secuencia objetivo con los campos impresos del ground truth que evalúan todos
  los extractores (los del parser de reglas), en el formato de ``docextract.donut_formato``.

**test nunca se exporta**: así es imposible entrenar o elegir el modelo con él.

Escribe ``data/donut/datos/`` y el zip que se sube a Kaggle,
``data/donut/donut-fea-sinteticos.zip``::

    config.json            campos por tipo, tokens especiales, caracteres, conteos, commit
    donut_formato.py       el formato (el notebook lo importa desde aquí)
    LEEME.md
    train/metadata.jsonl   una línea por documento: imagen, tipo, modalidad, campos, secuencia
    train/*.jpg
    val/...
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from docextract import donut_formato
from docextract.dataset import DocumentTruth
from docextract.evaluation import load_manifest
from docextract.extractors.bedrock_vlm import pdf_a_imagenes
from docextract.parsers import PARSERS

ROOT = Path(__file__).resolve().parents[1]
SINTETICOS = ROOT / "data" / "synthetic"
SALIDA = ROOT / "data" / "donut"
NOMBRE_ZIP = "donut-fea-sinteticos.zip"
SPLITS = ("train", "val")

LEEME = """\
# Donut FEA: datos sintéticos (train y val)

Documentos **sintéticos** (CURP, INE, CSF y comprobante de domicilio) generados por
`make synth` del repositorio extraccion-documentos-mx. Ningún dato es real. El split test no
se incluye: se evalúa solo en local.

Lo genera `make donut-datos`; el formato de `secuencia` está en `donut_formato.py`.
"""


def campos_por_tipo() -> dict[str, list[str]]:
    return {doc_type.value: list(parser.fields) for doc_type, parser in PARSERS.items()}


def muestra(truth: DocumentTruth, campos: dict[str, list[str]]) -> dict[str, object]:
    nombres = campos[truth.doc_type.value]
    valores = {k: truth.fields[k] for k in nombres if k in truth.fields}
    return {
        "doc_type": truth.doc_type.value,
        "modalidad": truth.modality.value,
        "plantilla": truth.template,
        "plantilla_vista": truth.template_seen_in_train,
        "campos": valores,
        "secuencia": donut_formato.a_secuencia(valores, nombres),
    }


def _rasterizar(trabajo: tuple[Path, Path]) -> None:
    pdf, destino = trabajo
    (jpeg,) = pdf_a_imagenes(pdf.read_bytes(), lado=donut_formato.LADO, max_paginas=1)
    destino.write_bytes(jpeg)


def _commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.stdout.strip()


def preparar(
    data: Path,
    salida: Path,
    *,
    splits: tuple[str, ...] = SPLITS,
    limite: int = 0,
    workers: int = 4,
) -> Path:
    """Escribe ``salida/datos/`` y el zip; devuelve la ruta del zip."""
    if "test" in splits:
        raise ValueError("test no se exporta: solo se evalúa en local")
    data = data.resolve()
    if data != SINTETICOS.resolve() and SINTETICOS.resolve() not in data.parents:
        raise SystemExit(f"Solo se exportan datos de {SINTETICOS}, no {data}.")
    campos = campos_por_tipo()
    datos = salida / "datos"
    if datos.exists():
        shutil.rmtree(datos)
    caracteres: set[str] = set()
    conteos: dict[str, dict[str, int]] = {}
    trabajos: list[tuple[Path, Path]] = []
    for split in splits:
        (datos / split).mkdir(parents=True)
        documentos = load_manifest(data, split)
        if limite:
            documentos = documentos[:limite]
        lineas = []
        for truth in documentos:
            imagen = f"{split}/{truth.persona_id}_{truth.doc_type.value}.jpg"
            trabajos.append((data / truth.pdf, datos / imagen))
            fila = {"imagen": imagen, **muestra(truth, campos)}
            caracteres.update("".join(fila["campos"].values()))  # type: ignore[union-attr]
            lineas.append(json.dumps(fila, ensure_ascii=False))
        (datos / split / "metadata.jsonl").write_text("\n".join(lineas) + "\n", encoding="utf-8")
        conteo = Counter(f"{t.doc_type.value}/{t.modality.value}" for t in documentos)
        conteos[split] = {"documentos": len(documentos), **dict(sorted(conteo.items()))}

    with ProcessPoolExecutor(max_workers=workers) as pool:
        list(pool.map(_rasterizar, trabajos, chunksize=16))

    info = json.loads((data / "dataset.json").read_text(encoding="utf-8"))
    config = {
        "formato": donut_formato.VERSION,
        "lado": donut_formato.LADO,
        "campos": campos,
        "tokens": donut_formato.tokens_especiales(campos),
        # Caracteres de los valores: el notebook completa el vocabulario con los que le faltan.
        "caracteres": "".join(sorted(caracteres)),
        "conteos": conteos,
        "dataset": {
            "generator_version": info["generator_version"],
            "seed": info["seed"],
            "dataset_json_sha256": hashlib.sha256((data / "dataset.json").read_bytes()).hexdigest(),
        },
        "commit": _commit(),
    }
    (datos / "config.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    shutil.copyfile(Path(donut_formato.__file__), datos / "donut_formato.py")
    (datos / "LEEME.md").write_text(LEEME, encoding="utf-8")

    zip_path = salida / NOMBRE_ZIP
    with zipfile.ZipFile(zip_path, "w") as z:
        for path in sorted(datos.rglob("*")):
            if path.is_file():
                # Los JPEG ya vienen comprimidos: se guardan tal cual.
                tipo = zipfile.ZIP_STORED if path.suffix == ".jpg" else zipfile.ZIP_DEFLATED
                z.write(path, path.relative_to(datos).as_posix(), compress_type=tipo)
    return zip_path


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data", type=Path, default=SINTETICOS)
    parser.add_argument("--out", type=Path, default=SALIDA)
    parser.add_argument("--limite", type=int, default=0, help="solo N documentos por split")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)
    if not (args.data / "train" / "manifest.jsonl").exists():
        print(f"No hay dataset en {args.data}. Genéralo con `make synth`.", file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    zip_path = preparar(args.data, args.out, limite=args.limite, workers=args.workers)
    config = json.loads((args.out / "datos" / "config.json").read_text(encoding="utf-8"))
    for split, conteo in config["conteos"].items():
        print(f"{split}: {conteo['documentos']} documentos")
    print(f"{len(config['tokens'])} tokens especiales, {len(config['caracteres'])} caracteres")
    mb = zip_path.stat().st_size / 1e6
    print(f"Escrito {zip_path.relative_to(ROOT) if ROOT in zip_path.parents else zip_path}")
    print(f"({mb:.0f} MB). Súbelo a Kaggle como dataset privado.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
