"""Fusión: varios documentos de una persona -> formulario prellenado.

Las CURP y los RFC se construyen con los generadores del repositorio (datos ficticios); el
domicilio usa el catálogo ficticio de SEPOMEX de ``conftest.py``.
"""

from datetime import date

import pytest

from docextract.config import ValidationConfig
from docextract.fuse import fusionar
from docextract.schemas import (
    FORM_FIELDS,
    DocType,
    ExtractedField,
    ExtractionResult,
    WarningCode,
)
from docextract.validators import build_curp, build_rfc
from docextract.validators._common import make_warning

HOY = date(2026, 11, 1)
PERSONA = {
    "nombre": "ANA LUCIA",
    "apellido_paterno": "QUINTERO",
    "apellido_materno": "BELTRAN",
    "fecha_nacimiento": date(1991, 3, 14),
}
CURP = build_curp(**PERSONA, sexo="M", clave_entidad="NT")
RFC = build_rfc(**PERSONA)
DOMICILIO = {
    "calle": "CALLE ROBLE",
    "numero_exterior": "12",
    "numero_interior": "",
    "colonia": "LOS FRESNOS",
    "codigo_postal": "63901",
    "ciudad": "Ciudad Ficticia",
    "estado": "Nayarit",
}


def doc(doc_type: DocType, confianza: float = 0.95, **campos: str | None) -> ExtractionResult:
    return ExtractionResult(
        doc_type=doc_type,
        extractor="prueba",
        fields={k: ExtractedField(value=v, confidence=confianza) for k, v in campos.items()},
    )


def nombres(**cambios: str) -> dict[str, str]:
    base = {k: PERSONA[k] for k in ("nombre", "apellido_paterno", "apellido_materno")}
    return {**base, **cambios}


def curp_doc(**cambios) -> ExtractionResult:
    return doc(DocType.CURP, 0.99, **{"curp": CURP, **nombres(), **cambios})


def csf_doc(**cambios) -> ExtractionResult:
    campos = {"rfc": RFC, "curp": CURP, **nombres(), **DOMICILIO}
    return doc(DocType.CSF, 0.99, **{**campos, **cambios})


def ine_doc(**cambios) -> ExtractionResult:
    campos = {"curp": CURP, **nombres(), "fecha_nacimiento": "14/03/1991", "sexo": "M"}
    return doc(DocType.INE, 0.95, **{**campos, **DOMICILIO, **cambios})


def comprobante_doc(**cambios) -> ExtractionResult:
    return doc(
        DocType.COMPROBANTE_DOMICILIO,
        0.95,
        **{**DOMICILIO, "fecha_emision": "15/10/2026", **cambios},
    )


def todos(**reemplazos: ExtractionResult) -> list[ExtractionResult]:
    docs = {
        "curp": curp_doc(),
        "ine": ine_doc(),
        "csf": csf_doc(),
        "comprobante": comprobante_doc(),
    }
    return list({**docs, **reemplazos}.values())


def codigos(warnings) -> set[WarningCode]:
    return {w.code for w in warnings}


def test_cuatro_documentos_coherentes_sin_advertencias(catalogo):
    form = fusionar(todos(), hoy=HOY, catalog=catalogo)
    assert form.warnings == ()
    assert form.curp.value == CURP and form.curp.source_doc is DocType.CURP
    assert form.rfc.value == RFC and form.rfc.source_doc is DocType.CSF
    assert form.nombre.value == "ANA LUCIA"
    assert form.fecha_nacimiento.value == date(1991, 3, 14)
    assert form.nacionalidad.value == "MX"
    assert form.calle.value == "CALLE ROBLE"
    assert form.calle.source_doc is DocType.COMPROBANTE_DOMICILIO
    assert form.numero_interior.value == ""
    assert form.ciudad.value == "CIUDAD FICTICIA"
    assert form.estado.value == "NAYARIT"
    assert not any(getattr(form, c).needs_review for c in FORM_FIELDS)


def test_falta_un_documento(catalogo):
    form = fusionar([curp_doc(), ine_doc(), comprobante_doc()], hoy=HOY, catalog=catalogo)
    faltante = [w for w in form.warnings if w.code is WarningCode.DOCUMENTO_FALTANTE]
    assert [w.docs for w in faltante] == [(DocType.CSF,)]
    assert form.rfc.value is None and form.rfc.needs_review
    assert form.calle.value == "CALLE ROBLE"


def test_sin_documentos_todo_queda_para_revision():
    form = fusionar([], hoy=HOY)
    assert len(form.warnings) == 4
    assert form.curp.value is None and form.curp.needs_review
    assert form.nacionalidad.value == "MX" and form.nacionalidad.needs_review


def test_dos_documentos_del_mismo_tipo_es_error():
    with pytest.raises(ValueError, match="Dos documentos"):
        fusionar([curp_doc(), curp_doc()], hoy=HOY)


def test_la_mayoria_gana_y_la_errata_se_advierte(catalogo):
    """Una errata en el apellido de la INE: CURP y CSF coinciden y ganan, con advertencia."""
    form = fusionar(todos(ine=ine_doc(apellido_paterno="QUINTERA")), hoy=HOY, catalog=catalogo)
    assert form.apellido_paterno.value == "QUINTERO"
    assert WarningCode.NOMBRE_NO_COINCIDE in codigos(form.warnings)
    assert form.apellido_paterno.needs_review
    assert not form.apellido_materno.needs_review


def test_en_empate_gana_la_mayor_confianza():
    """Una CURP de escaneo reparada por el OCR (0.92) contra la de la capa de texto (0.99)."""
    otra = build_curp(**{**PERSONA, "fecha_nacimiento": date(1931, 3, 14)}, sexo="M",
                      clave_entidad="NT")  # fmt: skip
    form = fusionar(
        [doc(DocType.CURP, 0.92, curp=otra), doc(DocType.CSF, 0.99, curp=CURP)], hoy=HOY
    )
    assert form.curp.value == CURP and form.curp.source_doc is DocType.CSF


def test_curp_con_digito_invalido_solo_si_no_hay_otra():
    mala = CURP[:-1] + ("0" if CURP[-1] != "0" else "1")
    form = fusionar([doc(DocType.CURP, 0.99, curp=mala), doc(DocType.INE, 0.9, curp=CURP)], hoy=HOY)
    assert form.curp.value == CURP and form.curp.source_doc is DocType.INE

    sola = fusionar([doc(DocType.CURP, 0.99, curp=mala)], hoy=HOY)
    assert sola.curp.value == mala
    assert WarningCode.CURP_DIGITO_VERIFICADOR_INVALIDO in codigos(sola.curp.warnings)


def test_fecha_de_la_curp_hereda_sus_dudas():
    """Si el RFC no coincide con la CURP, la fecha que sale de la CURP también se revisa."""
    otra_fecha = build_rfc(**{**PERSONA, "fecha_nacimiento": date(1981, 3, 14)})
    form = fusionar([curp_doc(), csf_doc(rfc=otra_fecha)], hoy=HOY)
    assert WarningCode.RFC_NO_COINCIDE_CON_CURP in codigos(form.warnings)
    assert form.fecha_nacimiento.value == date(1991, 3, 14)
    assert form.fecha_nacimiento.needs_review
    assert form.rfc.needs_review and form.curp.needs_review


def test_domicilio_distinto_en_la_ine(catalogo):
    otro = {"calle": "AVENIDA SOL", "numero_exterior": "980", "codigo_postal": "01901"}
    form = fusionar(todos(ine=ine_doc(**otro)), hoy=HOY, catalog=catalogo)
    assert form.calle.value == "CALLE ROBLE"  # manda el comprobante
    domicilio = [w for w in form.warnings if w.code is WarningCode.DOMICILIO_NO_COINCIDE]
    assert len(domicilio) == 1
    assert set(domicilio[0].docs) == {DocType.INE, DocType.COMPROBANTE_DOMICILIO}
    assert form.calle.needs_review and form.codigo_postal.needs_review


def test_un_digito_mal_leido_no_es_otro_domicilio(catalogo):
    """Solo el CP distinto (un dígito en una foto): se asume mala lectura y se vota."""
    form = fusionar(todos(comprobante=comprobante_doc(codigo_postal="63907")), hoy=HOY,
                    catalog=catalogo)  # fmt: skip
    assert WarningCode.DOMICILIO_NO_COINCIDE not in codigos(form.warnings)
    assert form.codigo_postal.value == "63901"  # CSF e INE le ganan al comprobante


def test_campo_faltante_del_comprobante_sale_de_otro_documento(catalogo):
    form = fusionar(todos(comprobante=comprobante_doc(colonia=None)), hoy=HOY, catalog=catalogo)
    assert form.colonia.value == "LOS FRESNOS"
    assert form.colonia.source_doc is DocType.CSF


def test_sepomex_valida_el_domicilio(catalogo):
    form = fusionar(
        [comprobante_doc(colonia="COLONIA INVENTADA", estado="Aguascalientes")],
        hoy=HOY,
        catalog=catalogo,
    )
    assert WarningCode.COLONIA_NO_ENCONTRADA in codigos(form.colonia.warnings)
    assert WarningCode.CP_NO_COINCIDE_CON_ESTADO in codigos(form.estado.warnings)


def test_estado_faltante_sale_del_codigo_postal(catalogo):
    form = fusionar([comprobante_doc(estado=None)], hoy=HOY, catalog=catalogo)
    assert form.estado.value == "NAYARIT"


def test_comprobante_antiguo_y_sin_fecha(catalogo):
    viejo = fusionar(todos(comprobante=comprobante_doc(fecha_emision="01/05/2026")), hoy=HOY,
                     catalog=catalogo)  # fmt: skip
    assert WarningCode.COMPROBANTE_ANTIGUO in codigos(viejo.warnings)

    sin_fecha = fusionar([comprobante_doc(fecha_emision=None)], hoy=HOY, catalog=catalogo)
    sin = [w for w in sin_fecha.warnings if w.code is WarningCode.CAMPO_NO_ENCONTRADO]
    assert sin and sin[0].fields == ("fecha_emision",)


def test_nacido_en_el_extranjero_se_prellena_mx_para_revision():
    curp_ne = build_curp(**PERSONA, sexo="M", clave_entidad="NE")
    form = fusionar([doc(DocType.CURP, 0.99, curp=curp_ne, **nombres())], hoy=HOY)
    assert form.nacionalidad.value == "MX"
    assert WarningCode.CURP_NACIDO_EN_EXTRANJERO in codigos(form.nacionalidad.warnings)
    assert form.nacionalidad.needs_review


def test_documento_no_reconocido_se_usa_al_final_y_marcado():
    """Una foto que el clasificador no reconoce: sus datos sirven, pero siempre se revisan."""
    aviso = make_warning(
        WarningCode.DOCUMENTO_NO_RECONOCIDO, "No parece una CSF.", docs=(DocType.CSF,)
    )
    dudosa = csf_doc().model_copy(update={"warnings": (aviso,)})
    form = fusionar([curp_doc(), dudosa], hoy=HOY)
    assert form.rfc.value == RFC
    assert aviso in form.rfc.warnings and form.rfc.needs_review
    assert form.curp.source_doc is DocType.CURP and not form.curp.needs_review
    csf = [w.code for w in form.warnings if w.docs == (DocType.CSF,)]
    assert csf == [WarningCode.DOCUMENTO_NO_RECONOCIDO]  # no además "falta la CSF"


def test_empate_entre_documentos_se_marca(catalogo):
    """CSF e INE (sin comprobante) difieren en el número exterior: uno contra uno."""
    form = fusionar([csf_doc(), ine_doc(numero_exterior="18")], hoy=HOY, catalog=catalogo)
    assert form.numero_exterior.value == "12"  # mayor confianza: la CSF
    disputa = [w for w in form.numero_exterior.warnings if w.code is WarningCode.VALOR_NO_COINCIDE]
    assert disputa and set(disputa[0].docs) == {DocType.CSF, DocType.INE}
    assert not form.calle.needs_review


def test_errata_de_una_letra_entre_dos_documentos_se_marca():
    """Sin INE que desempate, una letra distinta en el apellido no debe pasar sin revisión."""
    form = fusionar([curp_doc(), csf_doc(apellido_paterno="QUINTEROS")], hoy=HOY)
    assert form.apellido_paterno.value == "QUINTERO"
    assert WarningCode.NOMBRE_NO_COINCIDE in codigos(form.apellido_paterno.warnings)


def test_errata_entre_capas_de_texto_se_detecta_aunque_pierda():
    """CURP e INE dicen QUINTERO y la CSF digital QUINTEROS: gana la mayoría, pero entre
    dos capas de texto una letra distinta no es ruido de OCR."""

    def texto(result: ExtractionResult) -> ExtractionResult:
        return result.model_copy(update={"extractor": "texto_reglas"})

    docs = [texto(curp_doc()), ine_doc(), texto(csf_doc(apellido_paterno="QUINTEROS"))]
    form = fusionar(docs, hoy=HOY)
    assert form.apellido_paterno.value == "QUINTERO"
    assert WarningCode.NOMBRE_NO_COINCIDE in codigos(form.warnings)

    con_ocr = fusionar([curp_doc(), ine_doc(), csf_doc(apellido_paterno="QUINTEROS")], hoy=HOY)
    assert WarningCode.NOMBRE_NO_COINCIDE not in codigos(con_ocr.warnings)  # tolera una letra


def test_mayoria_de_dos_contra_uno_no_se_marca(catalogo):
    form = fusionar(todos(comprobante=comprobante_doc(numero_exterior="18")), hoy=HOY,
                    catalog=catalogo)  # fmt: skip
    assert form.numero_exterior.value == "12"
    assert not form.numero_exterior.needs_review


def test_confianza_baja_se_marca():
    form = fusionar([doc(DocType.CURP, 0.85, curp=CURP, **nombres())], hoy=HOY)
    assert WarningCode.CONFIANZA_BAJA in codigos(form.nombre.warnings)
    alta = fusionar(
        [doc(DocType.CURP, 0.85, curp=CURP, **nombres())],
        hoy=HOY,
        config=ValidationConfig(review_threshold=0.8),
    )
    assert not alta.nombre.needs_review


def test_mensajes_sin_datos_personales(catalogo):
    otro = {"calle": "AVENIDA SOL", "numero_exterior": "980", "codigo_postal": "01901"}
    form = fusionar(
        todos(ine=ine_doc(apellido_paterno="QUINTERA", **otro)), hoy=HOY, catalog=catalogo
    )
    texto = " ".join(
        w.message
        for w in [*form.warnings, *(w for c in FORM_FIELDS for w in getattr(form, c).warnings)]
    )
    for dato in (CURP, RFC, "QUINTER", "ROBLE", "63901", "FRESNOS", "AVENIDA"):
        assert dato not in texto.upper()
