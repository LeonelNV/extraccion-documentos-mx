"""Descarga los pesos de Donut entrenados en Kaggle a ``models/donut/`` y los verifica.

Uso::

    make donut-descargar                    # lo que pusiste en data/donut/descarga/
    make donut-descargar NOTEBOOK=<usuario>/<notebook>          # del output de una versión
    uv run python scripts/descargar_donut.py --desde ~/Downloads/modelo.zip

Con ``--desde`` toma lo que descargaste desde la web: ``modelo.zip`` (lo escribe el notebook),
un zip del *Output* completo, o una carpeta con cualquiera de ellos o con los archivos de
``modelo/``. Es el camino para una **sesión interactiva**, cuyo output no queda en Kaggle.

Con ``--notebook`` usa el CLI de Kaggle (``kaggle kernels output``) para bajar solo
``modelo/`` del output de la **última versión guardada** del notebook (*Save & Run All*). El
CLI lee tu token de ``~/.kaggle/access_token``; este script nunca lo lee ni lo imprime.

Antes de instalar comprueba:

- el SHA-256 de cada archivo contra ``modelo/manifest.json`` (descarga incompleta o dañada);
- que sea el modelo del entrenamiento completo, no el del piloto;
- que use la versión del formato de secuencia que entiende el repositorio.

Si algo no cuadra, no toca ``models/donut/``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from docextract import donut_formato

ROOT = Path(__file__).resolve().parents[1]
DESTINO = ROOT / "models" / "donut"
NOTEBOOK_RE = re.compile(r"^[A-Za-z0-9_-]+/[A-Za-z0-9_-]+$")


class ModeloInvalidoError(Exception):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for bloque in iter(lambda: f.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def verificar(carpeta: Path) -> dict:
    """Comprueba ``carpeta`` (los archivos de ``modelo/``) y devuelve su ``donut_fea.json``."""
    manifest_path = carpeta / "manifest.json"
    if not manifest_path.exists():
        raise ModeloInvalidoError(f"No hay manifest.json en {carpeta}")
    manifest: dict[str, str] = json.loads(manifest_path.read_text(encoding="utf-8"))
    for nombre, esperado in manifest.items():
        path = carpeta / nombre
        if not path.is_file():
            raise ModeloInvalidoError(f"Falta {nombre}")
        if _sha256(path) != esperado:
            raise ModeloInvalidoError(f"{nombre} no coincide con su SHA-256: descarga dañada")
    meta = json.loads((carpeta / "donut_fea.json").read_text(encoding="utf-8"))
    if meta.get("modo") != "completo":
        raise ModeloInvalidoError("Son los pesos del piloto, no del entrenamiento completo")
    if meta.get("formato") != donut_formato.VERSION:
        raise ModeloInvalidoError(
            f"Formato de secuencia {meta.get('formato')!r}; el repositorio usa "
            f"{donut_formato.VERSION!r}"
        )
    return meta


def _buscar_modelo(raiz: Path) -> Path:
    """La carpeta con los archivos del modelo (la que tiene ``donut_fea.json``)."""
    candidatos = [p.parent for p in raiz.rglob("donut_fea.json")]
    if len(candidatos) != 1:
        raise ModeloInvalidoError(
            f"Esperaba un solo modelo (donut_fea.json) en {raiz}, hay {len(candidatos)}"
        )
    return candidatos[0]


def _abrir_desde(desde: Path, tmp: Path) -> Path:
    """La raíz donde buscar el modelo: el zip descomprimido o la carpeta tal cual."""
    if not desde.exists():
        raise ModeloInvalidoError(f"No existe {desde}")
    zip_path = desde
    if desde.is_dir():
        if any(desde.rglob("donut_fea.json")):
            return desde
        zips = sorted(desde.glob("*.zip"))
        if len(zips) != 1:
            nombres = ", ".join(z.name for z in zips) or "ninguno"
            raise ModeloInvalidoError(
                f"En {desde} no hay archivos del modelo y esperaba un solo zip (hay: {nombres})"
            )
        zip_path = zips[0]
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(tmp)
    return tmp


def _kaggle(notebook: str, destino: Path) -> None:
    kaggle = shutil.which("kaggle")
    if kaggle is None:
        raise SystemExit("No encuentro el CLI de Kaggle: `uv sync --group donut`.")
    # Solo modelo/: el checkpoint (~2.4 GB) sirve para seguir entrenando, no para inferencia.
    comando = [kaggle, "kernels", "output", notebook, "-p", str(destino)]
    comando += ["--file-pattern", r"^modelo/", "-o"]
    subprocess.run(comando, check=True)


def instalar(origen: Path, destino: Path) -> dict:
    """Verifica ``origen`` (carpeta modelo/) y la copia a ``destino``, reemplazándolo."""
    meta = verificar(origen)
    temporal = destino.with_name(destino.name + ".nuevo")
    if temporal.exists():
        shutil.rmtree(temporal)
    shutil.copytree(origen, temporal)
    verificar(temporal)
    if destino.exists():
        shutil.rmtree(destino)
    temporal.rename(destino)
    return meta


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    fuente = parser.add_mutually_exclusive_group(required=True)
    fuente.add_argument("--notebook", help="<usuario>/<notebook>, como en la URL de Kaggle")
    fuente.add_argument("--desde", type=Path, help="zip o carpeta descargados a mano")
    parser.add_argument("--destino", type=Path, default=DESTINO)
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        try:
            if args.notebook:
                if not NOTEBOOK_RE.match(args.notebook):
                    print("--notebook va como <usuario>/<notebook>", file=sys.stderr)
                    return 2
                _kaggle(args.notebook, raiz)
            else:
                raiz = _abrir_desde(args.desde, raiz)
            meta = instalar(_buscar_modelo(raiz), args.destino)
        except ModeloInvalidoError as error:
            print(f"No se instaló: {error}", file=sys.stderr)
            return 1
    val = meta.get("val", {})
    print(f"Instalado en {args.destino}")
    print(
        f"Época {meta.get('epoca')}, entrada {meta['tamano'][0]}x{meta['tamano'][1]}, "
        f"transformers {meta.get('transformers')}. Val (métrica del notebook): "
        f"{100 * val.get('exactitud_campos', 0):.1f}% campos."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
