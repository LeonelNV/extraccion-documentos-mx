"""Corre ``training/donut_kaggle.ipynb`` en local, sin Jupyter: la prueba de humo.

    uv run --group donut python training/probar_notebook.py                  # piloto mínimo
    uv run --group donut python training/probar_notebook.py --modo completo  # 2 épocas mínimas

Ejecuta las celdas de código en orden, con ``DONUT_HUMO=1`` (6 documentos de train, 4 de val,
imágenes de 640x480), para comprobar en minutos que el notebook corre de principio a fin
antes de gastar horas de GPU en Kaggle. Lee los datos de ``make donut-datos`` y escribe en
una carpeta temporal. Sus métricas no significan nada.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / "training" / "donut_kaggle.ipynb"


def celdas_de_codigo(path: Path) -> list[str]:
    notebook = json.loads(path.read_text(encoding="utf-8"))
    return ["".join(c["source"]) for c in notebook["cells"] if c["cell_type"] == "code"]


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--modo", choices=("piloto", "completo"), default="piloto")
    parser.add_argument("--entrada", type=Path, default=ROOT / "data" / "donut")
    parser.add_argument("--salida", type=Path, default=None, help="por omisión, temporal")
    args = parser.parse_args(argv)
    if not (args.entrada / "datos" / "config.json").exists():
        print("No hay datos: corre `make donut-datos`.", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        salida = args.salida or Path(tmp)
        os.environ.update(
            DONUT_MODO=args.modo,
            DONUT_HUMO="1",
            DONUT_ENTRADA=str(args.entrada),
            DONUT_SALIDA=str(salida),
        )
        espacio: dict[str, object] = {"__name__": "__main__"}
        for i, codigo in enumerate(celdas_de_codigo(NOTEBOOK), 1):
            print(f"--- celda de código {i}")
            exec(compile(codigo, f"<celda {i}>", "exec"), espacio)
        print(f"\nLa prueba de humo ({args.modo}) terminó sin errores.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
