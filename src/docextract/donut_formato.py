"""Formato de la secuencia que Donut aprende a generar (extractor C2).

Donut no tiene esquema de salida: genera texto. Cada documento se escribe como una secuencia
con un token de inicio por tipo de documento y un par de tokens por campo::

    <tarea_ine><s_nombre>GERARDO CARLOS</s_nombre><s_numero_interior></s_numero_interior>...

- El token de tarea va primero y lo pone quien llama: le dice al modelo qué documento lee
  (los demás extractores también reciben el tipo).
- Un campo con valor ``""`` (el documento dice que no existe, p. ej. sin número interior) se
  escribe con sus dos tokens y nada en medio. Un campo que el documento no trae no se escribe.
- Los campos van en el orden del parser de reglas.
- Los valores van tal cual (en Unicode NFC). Al vocabulario de ``donut-base`` le faltan
  algunas piezas (la Ñ mayúscula, el "1" en medio de una palabra); el notebook las agrega
  antes de entrenar y comprueba que cada secuencia se recupera exacta.

Solo usa la biblioteca estándar: ``make donut-datos`` copia este archivo al dataset de
Kaggle y el notebook lo importa desde ahí, así el entrenamiento y la inferencia local usan el
mismo formato.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence

__all__ = [
    "LADO",
    "VERSION",
    "a_secuencia",
    "de_secuencia",
    "token_tarea",
    "tokens_campo",
    "tokens_especiales",
]

VERSION = "1"
"""Cambia si cambia el formato: un modelo entrenado con otra versión no se puede leer."""

LADO = 1600
"""Píxeles del lado mayor al rasterizar la página 1 del PDF (JPEG en color, como C1). El
procesador de Donut la reduce después al tamaño de entrada del modelo; entrenamiento e
inferencia parten de la misma imagen."""


def token_tarea(doc_type: str) -> str:
    """El token que inicia la secuencia de un tipo de documento.

    >>> token_tarea("curp")
    '<tarea_curp>'
    """
    return f"<tarea_{doc_type}>"


def tokens_campo(campo: str) -> tuple[str, str]:
    """Los tokens que abren y cierran el valor de un campo.

    >>> tokens_campo("codigo_postal")
    ('<s_codigo_postal>', '</s_codigo_postal>')
    """
    return f"<s_{campo}>", f"</s_{campo}>"


def tokens_especiales(campos_por_tipo: Mapping[str, Sequence[str]]) -> list[str]:
    """Los tokens que se agregan al tokenizador: uno por tarea y dos por campo, sin repetir.

    >>> tokens_especiales({"curp": ["curp", "nombre"], "ine": ["nombre"]})
    ['<tarea_curp>', '<tarea_ine>', '<s_curp>', '</s_curp>', '<s_nombre>', '</s_nombre>']
    """
    tareas = [token_tarea(t) for t in campos_por_tipo]
    campos: list[str] = []
    for nombres in campos_por_tipo.values():
        for campo in nombres:
            for token in tokens_campo(campo):
                if token not in campos:
                    campos.append(token)
    return tareas + campos


def a_secuencia(valores: Mapping[str, str | None], campos: Iterable[str]) -> str:
    """La secuencia objetivo, sin el token de tarea (lo pone quien llama).

    >>> a_secuencia({"numero_interior": "", "calle": "AV JUAREZ", "otro": "x"},
    ...             ["calle", "numero_exterior", "numero_interior"])
    '<s_calle>AV JUAREZ</s_calle><s_numero_interior></s_numero_interior>'
    """
    partes = []
    for campo in campos:
        valor = valores.get(campo)
        if valor is None:
            continue
        abre, cierra = tokens_campo(campo)
        valor = unicodedata.normalize("NFC", valor.strip())
        partes.append(f"{abre}{valor}{cierra}")
    return "".join(partes)


_ESPACIOS = re.compile(r"\s+")


def de_secuencia(secuencia: str, campos: Iterable[str]) -> dict[str, str | None]:
    """Los valores de una secuencia generada; ``None`` = el campo no aparece.

    Tolera lo que puede salir mal al generar: un campo sin cierre o cerrado con otro token (se
    toma hasta el siguiente token), campos repetidos (se toma el primero) y espacios que agrega
    el tokenizador.

    >>> de_secuencia("<tarea_ine><s_calle> AV  JUAREZ</s_calle><s_numero_interior>"
    ...              "</s_numero_interior><s_colonia>CENTRO</s>", ["calle", "numero_interior",
    ...              "colonia", "estado"])
    {'calle': 'AV JUAREZ', 'numero_interior': '', 'colonia': 'CENTRO', 'estado': None}
    """
    out: dict[str, str | None] = {}
    for campo in campos:
        abre, _ = tokens_campo(campo)
        inicio = secuencia.find(abre)
        if inicio < 0:
            out[campo] = None
            continue
        inicio += len(abre)
        # El valor termina en el siguiente token, sea su cierre o no: los valores nunca
        # llevan "<", y un campo sin cierre no debe tragarse los tokens de otros campos.
        fin = secuencia.find("<", inicio)
        if fin < 0:
            fin = len(secuencia)
        out[campo] = _ESPACIOS.sub(" ", secuencia[inicio:fin]).strip()
    return out
