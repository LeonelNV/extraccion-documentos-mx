"""El paquete del Space lleva solo la lista de permitidos."""

from pathlib import Path

import pytest

import preparar_space as ps

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def raiz_falsa(tmp_path):
    """Una copia mínima del repo, con SEPOMEX y data/real que no deben copiarse."""
    raiz = tmp_path / "repo"
    for origen in ps.PERMITIDOS:
        destino = raiz / origen
        if (ROOT / origen).is_dir() or origen in ("models/tessdata",):
            destino.mkdir(parents=True)
            (destino / "x.txt").write_text("x")
        else:
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_text("x")
    (raiz / "data/synthetic/samples/train-00000").mkdir(parents=True)
    (raiz / "data/synthetic/samples/train-00000/curp.pdf").write_bytes(b"%PDF-")
    (raiz / "src/__pycache__").mkdir()
    (raiz / "src/__pycache__/m.pyc").write_bytes(b"0")
    for prohibido in ("data/sepomex/CPdescargatxt.zip", "data/real/ine.pdf", ".env"):
        (raiz / prohibido).parent.mkdir(parents=True, exist_ok=True)
        (raiz / prohibido).write_bytes(b"secreto")
    return raiz


def test_solo_la_lista_de_permitidos(raiz_falsa, tmp_path):
    archivos = {a.as_posix() for a in ps.preparar(tmp_path / "space", raiz_falsa)}
    assert "Dockerfile" in archivos
    assert "README.md" in archivos
    assert "data/synthetic/samples/train-00000/curp.pdf" in archivos
    assert not any("sepomex" in a or "real" in a or a == ".env" for a in archivos)
    assert not any("__pycache__" in a for a in archivos)


def test_sin_tessdata_no_arma(raiz_falsa, tmp_path):
    import shutil

    shutil.rmtree(raiz_falsa / "models/tessdata")
    with pytest.raises(ps.PaqueteInvalidoError, match="make tessdata"):
        ps.preparar(tmp_path / "space", raiz_falsa)


@pytest.mark.parametrize(
    "archivo",
    ["data/sepomex/CPdescargatxt.zip", "data/real/x.txt", "docs/img/foto.jpg", "src/ine.pdf"],
)
def test_revisar_rechaza(archivo):
    with pytest.raises(ps.PaqueteInvalidoError):
        ps.revisar([Path(archivo)])


def test_readme_del_space_es_docker_con_aviso():
    readme = (ROOT / "space" / "README.md").read_text(encoding="utf-8")
    assert "sdk: docker" in readme
    assert "app_port: 7860" in readme
    assert "No subas documentos reales" in readme
