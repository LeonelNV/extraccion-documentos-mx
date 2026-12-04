"""Fusión: los documentos de una persona se vuelven el formulario prellenado de la FEA.

Cada campo del formulario puede salir de varios documentos. Reglas:

- **Identidad** (CURP, nombre y apellidos): se vota entre CURP, CSF e INE. Gana el valor en
  el que coinciden más documentos; si empatan, el de mayor confianza (un valor de la capa de
  texto le gana a uno que el OCR tuvo que reparar) y, si también empatan, el del documento
  más confiable (CURP, luego CSF, luego INE). Una CURP que no pasa su dígito verificador
  solo se usa si no hay otra. Los nombres de cada documento se comparan con el elegido:
  con tolerancia a una letra si alguno pasó por OCR, exactos si los dos salen de la capa
  de texto.
- **Fecha de nacimiento**: la que codifica la CURP, si la CURP es válida. Hereda las
  advertencias de la CURP: si la CURP está en duda, su fecha también.
- **Nacionalidad**: MX. Si la CURP dice "nacido en el extranjero" también se prellena MX
  (una persona nacida fuera puede ser mexicana), pero con confianza baja y la advertencia
  ``CURP_NACIDO_EN_EXTRANJERO``: alguien la confirma.
- **RFC**: solo la CSF lo trae.
- **Domicilio**: manda el **comprobante**, que es la prueba del domicilio actual (luego CSF,
  luego INE). Los otros documentos solo votan o completan campos si muestran el mismo
  domicilio; si muestran otro, es una advertencia (``DOMICILIO_NO_COINCIDE``, en todos los
  campos del domicilio), no un voto: la persona pudo mudarse, o el OCR leyó mal el
  comprobante.

Un campo en el que los documentos traen valores distintos sin que ninguno tenga mayoría
(uno contra uno) gana por confianza y prioridad, pero queda marcado (``VALOR_NO_COINCIDE``).

Un documento que el clasificador no reconoce como del tipo del campo donde se subió (una
foto mala, o el documento equivocado) no se descarta: pasa al final de la prioridad y cada
campo que salga de él lleva ``DOCUMENTO_NO_RECONOCIDO``.

Las advertencias que cruzan documentos van en ``PrefilledForm.warnings`` y también en cada
campo que mencionan, para que ese campo quede marcado ``needs_review``. Ningún mensaje lleva
valores extraídos.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from rapidfuzz import fuzz

from docextract.config import ValidationConfig
from docextract.entidades import find_entidad
from docextract.normalize import (
    address_key,
    clean_identifier,
    comparison_key,
    normalize_codigo_postal,
    parse_date,
    to_form_format,
)
from docextract.parsers.base import EXTRACTOR_NAME as TEXTO
from docextract.schemas import (
    FORM_FIELDS,
    DocType,
    ExtractedField,
    ExtractionResult,
    ExtractionWarning,
    FieldResult,
    PrefilledForm,
    WarningCode,
)
from docextract.validators import (
    PersonName,
    SepomexCatalog,
    check_comprobante_age,
    check_curp_consistency,
    check_rfc_against_curp,
    compare_names,
    validate_address,
    validate_curp,
    validate_rfc,
)
from docextract.validators._common import make_warning
from docextract.validators.names import name_key

__all__ = ["PRIORIDAD_DOMICILIO", "PRIORIDAD_IDENTIDAD", "fusionar"]

CURP, INE, CSF, COMPROBANTE = (
    DocType.CURP,
    DocType.INE,
    DocType.CSF,
    DocType.COMPROBANTE_DOMICILIO,
)
PRIORIDAD_IDENTIDAD = (CURP, CSF, INE)
PRIORIDAD_DOMICILIO = (COMPROBANTE, CSF, INE)
NOMBRES = ("nombre", "apellido_paterno", "apellido_materno")
DOMICILIO = (
    "calle",
    "numero_exterior",
    "numero_interior",
    "colonia",
    "ciudad",
    "estado",
    "codigo_postal",
)
NOMBRE_DOC = {
    CURP: "la CURP",
    INE: "la INE",
    CSF: "la constancia de situación fiscal",
    COMPROBANTE: "el comprobante de domicilio",
}
NACIONALIDAD_POR_OMISION = "MX"


def _de(doc: DocType) -> str:
    """ "de la INE", "del comprobante de domicilio": la contracción que pide el español."""
    nombre = NOMBRE_DOC[doc]
    return f"del {nombre[3:]}" if nombre.startswith("el ") else f"de {nombre}"


CONFIANZA_SIN_DOCUMENTO = 0.5
"""Nacionalidad MX sin un documento que la respalde (o con CURP de nacido en el
extranjero): queda bajo el umbral, para revisión."""
CONFIANZA_CATALOGO = 0.9
"""Estado tomado de SEPOMEX a partir de un código postal que existe."""
SIMILITUD_CALLE = 80
"""Similitud (0-100) desde la que dos calles se consideran la misma (tolera el OCR)."""


@dataclass(frozen=True)
class _Candidato:
    valor: Any
    clave: str
    confianza: float
    doc: DocType
    warnings: tuple[ExtractionWarning, ...] = ()


@dataclass(frozen=True)
class _Eleccion:
    valor: Any
    confianza: float
    doc: DocType | None
    warnings: tuple[ExtractionWarning, ...] = ()
    en_disputa: tuple[DocType, ...] = ()
    """Documentos empatados en el primer lugar con valores distintos (sin mayoría)."""


_VACIO = _Eleccion(None, 0.0, None)


# -- formato del formulario --------------------------------------------------------------


def _formato(campo: str, texto: str | None) -> tuple[Any, str] | None:
    """El valor en formato FEA y su clave de comparación; ``None`` si no hay valor usable."""
    if texto is None:
        return None
    if campo in ("curp", "rfc"):
        valor = clean_identifier(texto)
        return (valor, valor) if valor else None
    if campo == "fecha_nacimiento":
        fecha = parse_date(texto)
        return (fecha, fecha.isoformat()) if fecha else None
    if campo == "codigo_postal":
        cp = normalize_codigo_postal(texto)
        return (cp, cp) if cp else None
    if campo == "estado":
        entidad = find_entidad(texto)
        if entidad is not None:
            return to_form_format(entidad.nombre), entidad.clave_curp
    valor = to_form_format(texto)
    if valor is None:
        return None
    if campo in NOMBRES:
        return valor, name_key(valor, es_nombre=campo == "nombre")
    if campo in DOMICILIO:
        return valor, address_key(valor)
    return valor, comparison_key(valor)


def _campo(result: ExtractionResult, campo: str) -> ExtractedField | None:
    extraido = result.fields.get(campo)
    if extraido is None and campo == "ciudad":  # la CSF trae ciudad y municipio
        extraido = result.fields.get("municipio")
    return extraido


def _candidatos(
    docs: Mapping[DocType, ExtractionResult], campo: str, prioridad: Iterable[DocType]
) -> list[_Candidato]:
    out = []
    for doc in prioridad:
        if doc not in docs:
            continue
        extraido = _campo(docs[doc], campo)
        if extraido is None:
            continue
        formateado = _formato(campo, extraido.value)
        if formateado is None:
            continue
        valor, clave = formateado
        out.append(_Candidato(valor, clave, extraido.confidence, doc, extraido.warnings))
    return out


def _elegir(candidatos: list[_Candidato], prioridad: tuple[DocType, ...]) -> _Eleccion:
    """Más documentos a favor; en empate, mayor confianza; luego, el documento más confiable."""
    if not candidatos:
        return _VACIO
    orden = {doc: i for i, doc in enumerate(prioridad)}
    grupos: dict[str, list[_Candidato]] = {}
    for candidato in candidatos:
        grupos.setdefault(candidato.clave, []).append(candidato)
    ordenados = sorted(
        grupos.values(),
        key=lambda g: (len(g), max(c.confianza for c in g), -min(orden[c.doc] for c in g)),
        reverse=True,
    )
    mejor = ordenados[0]
    primero = min(mejor, key=lambda c: orden[c.doc])
    confianza = max(c.confianza for c in mejor)
    empatados = [g for g in ordenados if len(g) == len(mejor)]
    en_disputa = ()
    if len(empatados) > 1:
        en_disputa = tuple(sorted({c.doc for g in empatados for c in g}, key=orden.__getitem__))
    return _Eleccion(primero.valor, confianza, primero.doc, primero.warnings, en_disputa)


def _al_final(prioridad: tuple[DocType, ...], dudosos: Iterable[DocType]) -> tuple[DocType, ...]:
    dudosos = set(dudosos)
    return tuple(d for d in prioridad if d not in dudosos) + tuple(
        d for d in prioridad if d in dudosos
    )


# -- domicilio ---------------------------------------------------------------------------


def _tiene_domicilio(result: ExtractionResult) -> bool:
    return any(_campo(result, c) is not None and _campo(result, c).value for c in DOMICILIO)


def _clave_domicilio(result: ExtractionResult, campo: str) -> str | None:
    extraido = _campo(result, campo)
    formateado = _formato(campo, extraido.value if extraido else None)
    return formateado[1] if formateado and formateado[1] else None


def _mismo_domicilio(a: ExtractionResult, b: ExtractionResult) -> bool:
    """Distintos si difieren al menos dos de CP, número exterior y calle.

    Con un solo dato distinto se asume una mala lectura (un dígito del CP en una foto), no
    otro domicilio.
    """
    diferencias = 0
    for campo in ("codigo_postal", "numero_exterior"):
        clave_a, clave_b = _clave_domicilio(a, campo), _clave_domicilio(b, campo)
        if clave_a and clave_b and clave_a != clave_b:
            diferencias += 1
    calle_a, calle_b = _clave_domicilio(a, "calle"), _clave_domicilio(b, "calle")
    if calle_a and calle_b and fuzz.ratio(calle_a, calle_b) < SIMILITUD_CALLE:
        diferencias += 1
    return diferencias < 2


# -- fusión ------------------------------------------------------------------------------


def fusionar(
    resultados: Iterable[ExtractionResult],
    *,
    hoy: date,
    catalog: SepomexCatalog | None = None,
    config: ValidationConfig | None = None,
) -> PrefilledForm:
    """El formulario prellenado a partir de los documentos de una persona (hasta uno por tipo).

    ``hoy`` es obligatorio para que la antigüedad del comprobante sea reproducible. Sin
    ``catalog`` no se valida el domicilio contra SEPOMEX.
    """
    config = config or ValidationConfig()
    globales: list[ExtractionWarning] = []
    docs: dict[DocType, ExtractionResult] = {}
    no_reconocidos: dict[DocType, ExtractionWarning] = {}
    for result in resultados:
        if result.doc_type in docs:
            raise ValueError(f"Dos documentos de tipo {result.doc_type.value}")
        docs[result.doc_type] = result
        globales.extend(result.warnings)
        for warning in result.warnings:
            if warning.code is WarningCode.DOCUMENTO_NO_RECONOCIDO:
                no_reconocidos[result.doc_type] = warning
    identidad = _al_final(PRIORIDAD_IDENTIDAD, no_reconocidos)
    for doc in DocType:
        if doc not in docs:
            globales.append(
                make_warning(
                    WarningCode.DOCUMENTO_FALTANTE,
                    f"Falta {NOMBRE_DOC[doc]}.",
                    docs=(doc,),
                )
            )

    elegidos: dict[str, _Eleccion] = {}
    por_campo: dict[str, list[ExtractionWarning]] = {c: [] for c in FORM_FIELDS}

    # Identidad
    candidatos_curp = _candidatos(docs, "curp", identidad)
    validos = [c for c in candidatos_curp if validate_curp(c.valor).valid]
    elegidos["curp"] = _elegir(validos or candidatos_curp, identidad)
    curp = elegidos["curp"]
    curp_info = None
    if curp.valor is not None:
        validacion = validate_curp(curp.valor, docs=(curp.doc,) if curp.doc else ())
        curp_info = validacion.info if validacion.valid else None
        for warning in validacion.warnings:
            for campo in warning.fields:
                if campo in por_campo:
                    por_campo[campo].append(warning)

    for campo in NOMBRES:
        elegidos[campo] = _elegir(_candidatos(docs, campo, identidad), identidad)
    fusionado = PersonName(**{c: elegidos[c].valor for c in NOMBRES})
    fuente_nombre = elegidos["apellido_paterno"].doc or elegidos["nombre"].doc
    for doc in identidad:
        if doc not in docs or doc == fuente_nombre:
            continue
        nombre_doc = PersonName(
            **{c: (x[0] if (x := _formato(c, _valor(docs[doc], c))) else None) for c in NOMBRES}
        )
        par = (fuente_nombre, doc) if fuente_nombre else (doc,)
        # Entre dos capas de texto no hay ruido de OCR: cualquier letra distinta es real.
        exacto = all(d is not None and docs[d].extractor == TEXTO for d in (fuente_nombre, doc))
        comparar = config
        if exacto:
            comparar = config.model_copy(update={"name_similarity_threshold": 1.0})
        globales.extend(compare_names(fusionado, nombre_doc, config=comparar, docs=par))

    fecha_de_curp = curp_info is not None
    if curp_info is not None:
        elegidos["fecha_nacimiento"] = _Eleccion(
            curp_info.fecha_nacimiento, curp.confianza, curp.doc
        )
        ine = docs.get(INE)
        fecha_ine = parse_date(_valor(ine, "fecha_nacimiento")) if ine else None
        sexo_ine = _valor(ine, "sexo") if ine else None
        globales.extend(
            check_curp_consistency(
                curp_info,
                nombre=fusionado.nombre,
                apellido_paterno=fusionado.apellido_paterno,
                apellido_materno=fusionado.apellido_materno,
                fecha_nacimiento=fecha_ine,
                sexo=sexo_ine,
                docs=tuple(d for d in (curp.doc, INE if ine else None) if d),
            )
        )
    else:
        elegidos["fecha_nacimiento"] = _elegir(
            _candidatos(docs, "fecha_nacimiento", identidad), identidad
        )

    elegidos["nacionalidad"] = _nacionalidad(docs, curp, curp_info)

    # RFC
    candidatos_rfc = _candidatos(docs, "rfc", (CSF,))
    elegidos["rfc"] = _elegir(candidatos_rfc, (CSF,))
    rfc = elegidos["rfc"].valor
    if rfc is not None:
        por_campo["rfc"].extend(validate_rfc(rfc, docs=(CSF,)).warnings)
        if curp_info is not None and curp.doc is not None:
            globales.extend(check_rfc_against_curp(rfc, curp.valor, docs=(CSF, curp.doc)))

    # Domicilio
    domicilio = _al_final(PRIORIDAD_DOMICILIO, no_reconocidos)
    _domicilio(docs, domicilio, elegidos, por_campo, globales, catalog, config)

    for campo, eleccion in elegidos.items():
        if eleccion.doc in no_reconocidos:
            por_campo[campo].append(no_reconocidos[eleccion.doc])
        # También en los nombres: compare_names tolera una letra (ruido del OCR), así que una
        # errata de una letra entre dos documentos, sin un tercero que desempate, solo se
        # nota aquí.
        if eleccion.en_disputa:
            nombre = campo in NOMBRES
            por_campo[campo].append(
                make_warning(
                    WarningCode.NOMBRE_NO_COINCIDE if nombre else WarningCode.VALOR_NO_COINCIDE,
                    "Los documentos traen valores distintos para este campo y ninguno tiene "
                    "mayoría: confirma cuál es el correcto.",
                    fields=(campo,),
                    docs=eleccion.en_disputa,
                )
            )

    # Comprobante
    comprobante = docs.get(COMPROBANTE)
    if comprobante is not None:
        emision = parse_date(_valor(comprobante, "fecha_emision"), allow_two_digit_year=True)
        if emision is None:
            globales.append(
                make_warning(
                    WarningCode.CAMPO_NO_ENCONTRADO,
                    "No se encontró la fecha de emisión del comprobante: no se pudo comprobar "
                    "su antigüedad.",
                    fields=("fecha_emision",),
                    docs=(COMPROBANTE,),
                )
            )
        globales.extend(check_comprobante_age(emision, today=hoy, config=config))

    globales = _sin_repetir(globales)
    for warning in globales:
        for campo in warning.fields:
            if campo in por_campo:
                por_campo[campo].append(warning)

    if fecha_de_curp:
        por_campo["fecha_nacimiento"] += [*curp.warnings, *por_campo["curp"]]

    campos = {}
    for campo in FORM_FIELDS:
        eleccion = elegidos.get(campo, _VACIO)
        campos[campo] = FieldResult.create(
            eleccion.valor,
            confidence=eleccion.confianza if eleccion.valor is not None else 0.0,
            source_doc=eleccion.doc,
            review_threshold=config.review_threshold,
            warnings=_sin_repetir([*eleccion.warnings, *por_campo[campo]]),
        )
    return PrefilledForm(**campos, warnings=tuple(globales))


def _valor(result: ExtractionResult | None, campo: str) -> str | None:
    if result is None:
        return None
    extraido = _campo(result, campo)
    return extraido.value if extraido else None


def _nacionalidad(
    docs: Mapping[DocType, ExtractionResult], curp: _Eleccion, curp_info: Any
) -> _Eleccion:
    if curp_info is not None:
        if curp_info.nacido_en_extranjero:  # CURP_NACIDO_EN_EXTRANJERO pide confirmarla
            return _Eleccion(NACIONALIDAD_POR_OMISION, CONFIANZA_SIN_DOCUMENTO, curp.doc)
        return _Eleccion(NACIONALIDAD_POR_OMISION, curp.confianza, curp.doc)
    for doc in PRIORIDAD_IDENTIDAD:
        texto = comparison_key(_valor(docs.get(doc), "nacionalidad"))
        if texto.startswith("MEXICAN"):
            confianza = docs[doc].fields["nacionalidad"].confidence
            return _Eleccion(NACIONALIDAD_POR_OMISION, confianza, doc)
    return _Eleccion(NACIONALIDAD_POR_OMISION, CONFIANZA_SIN_DOCUMENTO, None)


def _domicilio(
    docs: Mapping[DocType, ExtractionResult],
    orden: tuple[DocType, ...],
    elegidos: dict[str, _Eleccion],
    por_campo: dict[str, list[ExtractionWarning]],
    globales: list[ExtractionWarning],
    catalog: SepomexCatalog | None,
    config: ValidationConfig,
) -> None:
    presentes = [d for d in orden if d in docs and _tiene_domicilio(docs[d])]
    if not presentes:
        return
    principal = presentes[0]
    mismos = [principal]
    for doc in presentes[1:]:
        if _mismo_domicilio(docs[principal], docs[doc]):
            mismos.append(doc)
        else:
            globales.append(
                make_warning(
                    WarningCode.DOMICILIO_NO_COINCIDE,
                    f"El domicilio {_de(doc)} no coincide con el {_de(principal)}; "
                    f"el formulario usa el {_de(principal)}.",
                    fields=DOMICILIO,
                    docs=(doc, principal),
                )
            )
    prioridad = tuple(mismos)
    for campo in DOMICILIO:
        elegidos[campo] = _elegir(_candidatos(docs, campo, prioridad), prioridad)

    if catalog is None or elegidos["codigo_postal"].valor is None:
        return
    validacion = validate_address(
        catalog,
        codigo_postal=elegidos["codigo_postal"].valor,
        estado=elegidos["estado"].valor,
        ciudad=elegidos["ciudad"].valor,
        colonia=elegidos["colonia"].valor,
        config=config,
        docs=(principal,),
    )
    for warning in validacion.warnings:
        for campo in warning.fields:
            if campo in por_campo:
                por_campo[campo].append(warning)
    if elegidos["estado"].valor is None and validacion.estado_catalogo:
        cp = elegidos["codigo_postal"]
        estado = to_form_format(validacion.estado_catalogo)
        elegidos["estado"] = _Eleccion(estado, min(cp.confianza, CONFIANZA_CATALOGO), cp.doc)


def _sin_repetir(warnings: Iterable[ExtractionWarning]) -> list[ExtractionWarning]:
    vistos: set[tuple] = set()
    out = []
    for warning in warnings:
        clave = (warning.code, warning.fields, warning.docs, warning.message)
        if clave not in vistos:
            vistos.add(clave)
            out.append(warning)
    return out
