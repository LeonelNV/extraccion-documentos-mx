"""Extractor C2 (Donut): formato de la secuencia, datos para Kaggle y el notebook.

Nada de esto necesita PyTorch: corre en CI. La prueba con el modelo real se omite si no hay
pesos descargados.
"""

import json
import re
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from docextract import donut_formato
from docextract.parsers import PARSERS

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "data" / "synthetic" / "samples"
NOTEBOOK = ROOT / "training" / "donut_kaggle.ipynb"
sys.path.insert(0, str(ROOT / "training"))

import preparar_donut  # noqa: E402

CAMPOS = ["curp", "nombre", "numero_interior", "colonia"]

# Valores como los impresos: letras con acentos y Ñ, dígitos, espacios y puntuación; sin "<".
_TEXTO = st.text(
    alphabet=st.sampled_from(list("ABCDEFGHIJKLMNÑOPQRSTUVWXYZÁÉÍÓÚÜabcñ0123456789 .,-/#'()")),
    max_size=40,
)


@given(st.dictionaries(st.sampled_from(CAMPOS), st.one_of(st.none(), _TEXTO)))
def test_ida_y_vuelta(valores):
    secuencia = donut_formato.a_secuencia(valores, CAMPOS)
    leidos = donut_formato.de_secuencia(secuencia, CAMPOS)
    for campo in CAMPOS:
        esperado = valores.get(campo)
        if esperado is not None:
            esperado = re.sub(r"\s+", " ", esperado).strip()
        assert leidos[campo] == esperado


def test_vacio_y_ausente_son_distintos():
    secuencia = donut_formato.a_secuencia({"numero_interior": ""}, CAMPOS)
    assert secuencia == "<s_numero_interior></s_numero_interior>"
    assert donut_formato.de_secuencia(secuencia, CAMPOS) == {
        "curp": None,
        "nombre": None,
        "numero_interior": "",
        "colonia": None,
    }


def test_lee_salidas_rotas():
    # Generación cortada por el largo máximo, campo sin cierre y campo repetido.
    secuencia = (
        "<tarea_ine><s_nombre> ANA</s_nombre><s_nombre>OTRO</s_nombre>"
        "<s_colonia>CENTRO<s_curp>RIMG660611HCSXGR09"
    )
    assert donut_formato.de_secuencia(secuencia, CAMPOS) == {
        "curp": "RIMG660611HCSXGR09",
        "nombre": "ANA",
        "numero_interior": None,
        "colonia": "CENTRO",
    }


def test_un_campo_mal_cerrado_no_se_traga_a_los_demas():
    # Salida real de C2 en test: el código postal abrió y lo cerró el token de otro campo.
    secuencia = "<s_codigo_postal>Lumsda</s_colonia><s_codigo_postal> 545.70</s_codigo_postal>"
    assert donut_formato.de_secuencia(secuencia, ["codigo_postal", "colonia"]) == {
        "codigo_postal": "Lumsda",
        "colonia": None,
    }


def test_tokens_especiales_sin_repetir():
    campos = preparar_donut.campos_por_tipo()
    tokens = donut_formato.tokens_especiales(campos)
    assert len(tokens) == len(set(tokens))
    assert {donut_formato.token_tarea(t) for t in campos} <= set(tokens)
    # El token de la tarea "curp" no choca con el del campo "curp".
    assert donut_formato.token_tarea("curp") not in donut_formato.tokens_campo("curp")


def test_preparar_con_las_muestras(tmp_path):
    zip_path = preparar_donut.preparar(SAMPLES, tmp_path, splits=("train",), workers=1)
    datos = tmp_path / "datos"
    config = json.loads((datos / "config.json").read_text(encoding="utf-8"))
    assert config["formato"] == donut_formato.VERSION
    assert config["campos"] == {t.value: list(p.fields) for t, p in PARSERS.items()}
    filas = [
        json.loads(linea)
        for linea in (datos / "train" / "metadata.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    manifest = (SAMPLES / "train" / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(filas) == len(manifest)
    for fila in filas:
        assert (datos / fila["imagen"]).read_bytes()[:2] == b"\xff\xd8"  # JPEG
        campos = config["campos"][fila["doc_type"]]
        assert set(fila["campos"]) <= set(campos)
        leidos = donut_formato.de_secuencia(fila["secuencia"], campos)
        assert {k: v for k, v in leidos.items() if v is not None} == fila["campos"]
    with zipfile.ZipFile(zip_path) as z:
        nombres = set(z.namelist())
    assert {"config.json", "donut_formato.py", "LEEME.md", "train/metadata.jsonl"} <= nombres
    assert not any(n.startswith("test/") for n in nombres)


def test_preparar_nunca_exporta_test(tmp_path):
    with pytest.raises(ValueError, match="test"):
        preparar_donut.preparar(SAMPLES, tmp_path, splits=("train", "test"))


def test_preparar_solo_acepta_sinteticos(tmp_path):
    with pytest.raises(SystemExit):
        preparar_donut.preparar(tmp_path, tmp_path / "salida", splits=("train",))


def _notebook() -> dict:
    return json.loads(NOTEBOOK.read_text(encoding="utf-8"))


def test_notebook_compila_y_va_sin_salidas():
    notebook = _notebook()
    codigo = [c for c in notebook["cells"] if c["cell_type"] == "code"]
    assert codigo
    for i, celda in enumerate(codigo):
        compile("".join(celda["source"]), f"<celda {i}>", "exec")
        assert celda["outputs"] == [], "el notebook se versiona sin salidas"
        assert celda["execution_count"] is None


def test_notebook_arranca_en_piloto_y_con_la_version_del_repo():
    fuente = "".join("".join(c["source"]) for c in _notebook()["cells"])
    assert re.search(r'^MODO = "piloto"', fuente, re.MULTILINE)
    version = re.search(r'^VERSION_TRANSFORMERS = "([^"]+)"', fuente, re.MULTILINE).group(1)
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert f"transformers=={version}" in pyproject["dependency-groups"]["donut"]


# -- descarga de los pesos ----------------------------------------------------------------

sys.path.insert(0, str(ROOT / "scripts"))
import descargar_donut  # noqa: E402


def _modelo_falso(carpeta: Path, **meta) -> Path:
    carpeta.mkdir(parents=True)
    (carpeta / "model.safetensors").write_bytes(b"pesos")
    info = {"modo": "completo", "formato": donut_formato.VERSION, "tamano": [1280, 960]}
    (carpeta / "donut_fea.json").write_text(json.dumps({**info, **meta}), encoding="utf-8")
    manifest = {
        p.name: descargar_donut._sha256(p) for p in sorted(carpeta.iterdir()) if p.is_file()
    }
    (carpeta / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return carpeta


def test_descarga_verifica_e_instala(tmp_path):
    origen = _modelo_falso(tmp_path / "output" / "modelo")
    destino = tmp_path / "models" / "donut"
    destino.mkdir(parents=True)
    (destino / "viejo.txt").write_text("se reemplaza", encoding="utf-8")
    assert descargar_donut._buscar_modelo(tmp_path / "output") == origen
    descargar_donut.instalar(origen, destino)
    assert (destino / "model.safetensors").read_bytes() == b"pesos"
    assert not (destino / "viejo.txt").exists()


def test_descarga_rechaza_archivo_danado(tmp_path):
    origen = _modelo_falso(tmp_path / "modelo")
    (origen / "model.safetensors").write_bytes(b"pesos cortados")
    with pytest.raises(descargar_donut.ModeloInvalidoError, match="SHA-256"):
        descargar_donut.verificar(origen)


@pytest.mark.parametrize(
    ("meta", "mensaje"), [({"modo": "piloto"}, "piloto"), ({"formato": "0"}, "Formato")]
)
def test_descarga_rechaza_piloto_y_otro_formato(tmp_path, meta, mensaje):
    origen = _modelo_falso(tmp_path / "modelo", **meta)
    destino = tmp_path / "donut"
    with pytest.raises(descargar_donut.ModeloInvalidoError, match=mensaje):
        descargar_donut.instalar(origen, destino)
    assert not destino.exists()


def test_descarga_desde_zip(tmp_path, capsys):
    origen = _modelo_falso(tmp_path / "output" / "modelo")
    zip_path = tmp_path / "output.zip"
    with zipfile.ZipFile(zip_path, "w") as z:
        for path in origen.iterdir():
            z.write(path, f"modelo/{path.name}")
    destino = tmp_path / "donut"
    assert descargar_donut.main(["--desde", str(zip_path), "--destino", str(destino)]) == 0
    assert (destino / "manifest.json").exists()
    assert "Instalado" in capsys.readouterr().out


# -- evaluación ---------------------------------------------------------------------------


def test_solo_cache_nunca_llama_a_aws(tmp_path):
    from docextract.llm.bedrock import BedrockClient, LlmCache, SinCacheError, modelo

    class SinRed:
        def converse(self, **_):
            raise AssertionError("no debe llamar a AWS")

    bedrock = BedrockClient(client=SinRed(), cache=LlmCache(tmp_path), solo_cache=True)
    with pytest.raises(SinCacheError):
        bedrock.extraer(
            modelo("amazon.nova-lite-v1:0"),
            system="s",
            content=[{"text": "t"}],
            schema={"type": "object"},
            max_tokens=10,
        )


def test_eval_omite_c2_sin_pesos(tmp_path):
    sys.path.insert(0, str(ROOT / "eval"))
    import evaluate_llm

    avisos: list[str] = []
    assert evaluate_llm.cargar_donut(tmp_path, False, avisos) is None
    assert "donut-descargar" in avisos[0]


def test_etiqueta_c2():
    from docextract.comparison import etiqueta

    assert etiqueta("donut") == "C2: Donut (local)"


def test_resultado_de_donut_pasa_por_la_validacion():
    """La secuencia generada se valida igual que B y C1 (sin cargar el modelo)."""
    from docextract.extractors.donut import DonutExtractor
    from docextract.schemas import DocType

    extractor = object.__new__(DonutExtractor)
    extractor.name = "donut"
    extractor.campos = preparar_donut.campos_por_tipo()
    extractor.catalog = None
    # CURP con O en lugar de 0 (la reparan los validadores) y nombre con espacios extra.
    secuencia = (
        "<tarea_curp><s_curp> RIMG66O611HCSXGR09</s_curp><s_nombre>GERARDO  CARLOS</s_nombre>"
        "<s_apellido_paterno>DEL RIO</s_apellido_paterno><s_apellido_materno>MAGAÑA"
        "</s_apellido_materno></s>"
    )
    out = extractor._resultado(DocType.CURP, secuencia, 12.0)
    assert out.valida
    campos = out.result.fields
    assert campos["curp"].value == "RIMG660611HCSXGR09"
    assert campos["nombre"].value == "GERARDO CARLOS"
    assert campos["fecha_nacimiento"].value == "1966-06-11"  # derivada de la CURP
    assert out.result.latency_ms == 12.0

    vacia = extractor._resultado(DocType.CURP, "<tarea_curp></s>", 5.0)
    assert not vacia.valida
    assert vacia.result.fields == {}


def test_cache_de_donut_dañada_cuenta_como_faltante(tmp_path):
    """Un apagón dejó archivos de caché en ceros: se generan de nuevo en lugar de fallar."""
    from docextract.extractors.donut import DonutExtractor
    from docextract.schemas import DocType

    extractor = object.__new__(DonutExtractor)
    extractor.name = "donut"
    extractor.campos = preparar_donut.campos_por_tipo()
    extractor.catalog = None
    extractor.cache_dir = tmp_path
    extractor.version = "v"

    extractor._cache_put("a", DocType.CURP, "<tarea_curp><s_nombre>ANA</s_nombre></s>", 7.0)
    guardado = extractor._cache_get("a", DocType.CURP)
    assert guardado is not None and guardado.result.latency_ms == 7.0
    assert not list(tmp_path.rglob("*.tmp"))

    for contenido in (b"\x00" * 200, b"", b'{"secuencia": "x"}'):
        extractor._cache_path("a", DocType.CURP).write_bytes(contenido)
        assert extractor._cache_get("a", DocType.CURP) is None


PESOS = ROOT / "models" / "donut"


@pytest.mark.skipif(
    not (PESOS / "model.safetensors").exists(), reason="sin pesos de Donut (make donut-descargar)"
)
def test_donut_real_lee_una_muestra():
    pytest.importorskip("torch")
    from docextract.extractors.donut import DonutExtractor
    from docextract.schemas import DocType

    manifest = (SAMPLES / "train" / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
    truth = next(json.loads(linea) for linea in manifest if json.loads(linea)["doc_type"] == "ine")
    extractor = DonutExtractor(PESOS)
    out = extractor.extract_pdf((SAMPLES / truth["pdf"]).read_bytes(), DocType.INE)
    assert out.valida
    assert out.result.fields


def _zip_de(origen: Path, zip_path: Path) -> Path:
    with zipfile.ZipFile(zip_path, "w") as z:
        for path in origen.iterdir():
            z.write(path, f"modelo/{path.name}")
    return zip_path


@pytest.mark.parametrize("forma", ["modelo.zip en la carpeta", "archivos sueltos"])
def test_descarga_desde_la_carpeta_de_descarga(tmp_path, forma):
    """Sesión interactiva: lo bajado a mano va a data/donut/descarga/."""
    origen = _modelo_falso(tmp_path / "kaggle" / "modelo")
    descarga = tmp_path / "descarga"
    descarga.mkdir()
    if forma == "archivos sueltos":
        for path in origen.iterdir():
            (descarga / path.name).write_bytes(path.read_bytes())
    else:
        _zip_de(origen, descarga / "modelo (1).zip")  # el navegador puede renombrarlo
    destino = tmp_path / "donut"
    assert descargar_donut.main(["--desde", str(descarga), "--destino", str(destino)]) == 0
    assert (destino / "model.safetensors").read_bytes() == b"pesos"


def test_descarga_avisa_si_no_hay_nada(tmp_path, capsys):
    vacia = tmp_path / "descarga"
    vacia.mkdir()
    assert descargar_donut.main(["--desde", str(vacia), "--destino", str(tmp_path / "d")]) == 1
    assert "ninguno" in capsys.readouterr().err
    falta = tmp_path / "no-existe"
    assert descargar_donut.main(["--desde", str(falta), "--destino", str(tmp_path / "d")]) == 1
