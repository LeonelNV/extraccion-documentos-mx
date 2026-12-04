"""Arma en ``dist/space/`` lo que se sube al Space de Hugging Face con la demo.

Uso::

    make space                    # uv run python scripts/preparar_space.py
    make space-docker             # además la construye y la corre en Docker, en local
    hf upload <usuario>/<space> dist/space . --repo-type space   # publicar (ver app/README.md)

Copia **solo** una lista de permitidos: el paquete, la demo, las muestras sintéticas
versionadas y los modelos de Tesseract (``make tessdata``). Nunca entra el catálogo de
SEPOMEX (su licencia no permite redistribuirlo), ni ``data/real/``, cachés, pesos de Donut o
secretos. Al final comprueba que todo PDF o imagen del paquete esté en las muestras.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESTINO = ROOT / "dist" / "space"

# origen (relativo a la raíz) -> destino (relativo al paquete)
PERMITIDOS: dict[str, str] = {
    "space/Dockerfile": "Dockerfile",
    "space/README.md": "README.md",
    "pyproject.toml": "pyproject.toml",
    "uv.lock": "uv.lock",
    "LICENSE": "LICENSE",
    "src": "src",
    "app/demo.py": "app/demo.py",
    "data/synthetic/samples": "data/synthetic/samples",
    "models/tessdata": "models/tessdata",
}
IGNORAR = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
BINARIOS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".gif"}
SOLO_EN = Path("data/synthetic/samples")


class PaqueteInvalidoError(RuntimeError):
    pass


def preparar(destino: Path = DESTINO, raiz: Path = ROOT) -> list[Path]:
    """Copia la lista de permitidos a ``destino`` (lo vacía antes). Devuelve los archivos."""
    if not (raiz / "models" / "tessdata").is_dir():
        raise PaqueteInvalidoError("Faltan los modelos de Tesseract: make tessdata")
    if destino.exists():
        shutil.rmtree(destino)
    for origen, relativo in PERMITIDOS.items():
        fuente, meta = raiz / origen, destino / relativo
        meta.parent.mkdir(parents=True, exist_ok=True)
        if fuente.is_dir():
            shutil.copytree(fuente, meta, ignore=IGNORAR)
        else:
            shutil.copy2(fuente, meta)
    archivos = sorted(p.relative_to(destino) for p in destino.rglob("*") if p.is_file())
    revisar(archivos)
    return archivos


def revisar(archivos: list[Path]) -> None:
    """Ningún documento ni imagen fuera de las muestras, y nada de SEPOMEX."""
    for archivo in archivos:
        partes = {p.lower() for p in archivo.parts}
        if "sepomex" in partes or "real" in partes:
            raise PaqueteInvalidoError(f"No debe ir en el paquete: {archivo.as_posix()}")
        if archivo.suffix.lower() in BINARIOS and not archivo.is_relative_to(SOLO_EN):
            raise PaqueteInvalidoError(f"Documento o imagen fuera de las muestras: {archivo}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--destino", type=Path, default=DESTINO)
    args = parser.parse_args(argv)
    try:
        archivos = preparar(args.destino)
    except PaqueteInvalidoError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    tamano = sum((args.destino / a).stat().st_size for a in archivos) / 1e6
    print(f"{len(archivos)} archivos, {tamano:.1f} MB en {args.destino}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
