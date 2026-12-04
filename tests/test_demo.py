"""Demo de Gradio: muestras, lectura y borrado de los PDFs subidos, y presentación.

Las funciones de la demo no importan Gradio; solo la última prueba lo necesita y se omite
si no está instalado (``uv sync --group demo``). El extractor de imagen es uno falso: las
muestras digitales van por la capa de texto y no lo usan.
"""

import json

import pytest

from app import demo
from docextract.api.schemas import ExtractResponse
from docextract.api.servicio import ArchivoInvalido
from docextract.evaluation import field_matches
from docextract.schemas import (
    FORM_FIELDS,
    DocType,
    ExtractedField,
    ExtractionResult,
    ExtractionWarning,
    FieldResult,
    WarningCode,
)


class ExtractorFalso:
    name = "falso"

    def extract_pdf(self, pdf: bytes, doc_type: DocType):
        result = ExtractionResult(
            doc_type=doc_type,
            extractor=self.name,
            fields={"nombre": ExtractedField(value="ANA", confidence=0.85)},
        )
        return type("Salida", (), {"result": result})()


@pytest.fixture(autouse=True)
def motor_falso(monkeypatch):
    monkeypatch.setattr(demo, "motor", lambda: demo.Motor(ExtractorFalso(), None, None))


def test_muestras_con_descripcion_y_en_orden():
    ids = [pid for _, pid in demo.muestras()]
    assert ids == list(demo.DESCRIPCIONES)  # las 6 están versionadas
    assert all(pid in etiqueta for etiqueta, pid in demo.muestras())


def test_muestra_desconocida():
    with pytest.raises(ValueError, match="desconocida"):
        demo.carpeta_muestra("../../etc")


def test_muestra_digital_completa():
    resp = demo.procesar_muestra("train-00000").model_dump(mode="json")
    verdad = json.loads(
        (demo.carpeta_muestra("train-00000") / "ground_truth.json").read_text(encoding="utf-8")
    )["form"]
    for campo in FORM_FIELDS:
        assert field_matches(campo, resp[campo]["value"], verdad[campo]), campo
    assert demo.modalidades("train-00000") == dict.fromkeys(
        ("curp", "ine", "csf", "comprobante_domicilio"), "digital"
    )


def test_vista_previa_una_imagen_por_documento():
    imagenes = demo.vista_previa("train-00000", ancho=200)
    assert [titulo for _, titulo in imagenes] == list(demo.DOCUMENTOS.values())
    assert imagenes[0][0].width == 200


def test_subidos_se_leen_y_se_borran(tmp_path):
    temporal = tmp_path / "gradio"
    temporal.mkdir()
    pdf = (demo.carpeta_muestra("train-00000") / "curp.pdf").read_bytes()
    subido = temporal / "mi curp.pdf"
    subido.write_bytes(pdf)
    resp = demo.procesar_subidos({DocType.CURP: str(subido), DocType.INE: None}, temporal)
    assert resp.curp.source_doc == DocType.CURP
    assert not subido.exists()


def test_no_borra_fuera_de_la_carpeta_de_gradio(tmp_path):
    temporal = tmp_path / "gradio"
    temporal.mkdir()
    ajeno = tmp_path / "curp.pdf"
    ajeno.write_bytes((demo.carpeta_muestra("train-00000") / "curp.pdf").read_bytes())
    demo.procesar_subidos({DocType.CURP: str(ajeno)}, temporal)
    assert ajeno.exists()


def test_subido_invalido_tambien_se_borra(tmp_path):
    temporal = tmp_path / "gradio"
    temporal.mkdir()
    malo = temporal / "ine.pdf"
    malo.write_bytes(b"no soy un pdf")
    bueno = temporal / "curp.pdf"
    bueno.write_bytes((demo.carpeta_muestra("train-00000") / "curp.pdf").read_bytes())
    with pytest.raises(ArchivoInvalido) as error:
        demo.procesar_subidos({DocType.INE: str(malo), DocType.CURP: str(bueno)}, temporal)
    assert error.value.code == "NO_ES_PDF"
    assert list(temporal.iterdir()) == []
    assert "INE" in demo.error_html(error.value)


def test_sin_subidos(tmp_path):
    with pytest.raises(ArchivoInvalido) as error:
        demo.procesar_subidos(dict.fromkeys(DocType), tmp_path)
    assert error.value.code == "SIN_DOCUMENTOS"


def test_formulario_resalta_revisar_y_escapa_html():
    aviso = ExtractionWarning(code=WarningCode.NOMBRE_NO_COINCIDE, message="Revisa <b>esto</b>.")
    resp = ExtractResponse(
        nombre=FieldResult(value="<script>x</script>", confidence=0.99, warnings=(aviso,)),
        apellido_materno=FieldResult(value="", confidence=0.95, source_doc=DocType.CURP),
        warnings=(aviso,),  # también como advertencia general
    )
    html = demo.formulario_html(resp)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "Revisa &lt;b&gt;esto&lt;/b&gt;." in html
    assert demo.AMARILLO in html  # el nombre pide revisión
    assert "(no tiene)" in html  # "" no es lo mismo que no encontrado
    assert "no encontrado" in html  # los demás campos faltan
    # Con el tema oscuro, <b>, <i> y <code> sin color propio no se leen sobre amarillo.
    assert not any(t in html for t in ("<b>", "<i>", "<code>"))
    # Y cada celda o elemento de lista con fondo claro lleva su propio color de texto.
    assert "<td>" not in html and "<li>" not in html
    # color:inherit no basta en <li>: heredaría el color que el tema le pone a <ul>.
    assert f'<li style="{demo.TEXTO_ROJO}">' in html
    revisar = sum(getattr(resp, c).needs_review for c in FORM_FIELDS)
    assert html.count(demo.AMARILLO) == 4 * revisar  # 4 celdas por fila a revisar


def test_nota_sepomex():
    assert "no se valida" in demo.nota_sepomex(None)


def test_interfaz_se_construye():
    pytest.importorskip("gradio")
    interfaz = demo.construir()
    assert demo.AVISO in json.dumps(interfaz.config, ensure_ascii=False)


@pytest.mark.parametrize(
    ("ms", "texto"), [(None, "-"), (42.4, "42 ms"), (999, "999 ms"), (2345, "2.3 s")]
)
def test_duracion(ms, texto):
    assert demo._duracion(ms) == texto
