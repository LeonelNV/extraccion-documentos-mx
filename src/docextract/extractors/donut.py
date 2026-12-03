"""Extractor C2: Donut ajustado con el dataset sintético, corre en local (GPU o CPU).

Lee la página 1 del PDF igual que en el entrenamiento (JPEG en color, lado mayor
``donut_formato.LADO``), genera la secuencia empezando por el token de tarea del tipo de
documento y la lee con ``donut_formato.de_secuencia``. La salida pasa por la misma
validación que B y C1 (esquema, dígitos verificadores, nombre contra la CURP, SEPOMEX).

Los pesos salen del notebook de Kaggle (``make donut-descargar``). Necesita PyTorch y
transformers (``uv sync --group donut``); se importan al crear el extractor, no al importar
este módulo.

**Caché.** Con ``cache_dir`` guarda la salida por hash del PDF, del modelo y de la precisión
numérica: repetir ``make eval`` no vuelve a generar. La latencia reportada es la medida la
primera vez, como con el OCR.
"""

from __future__ import annotations

import hashlib
import io
import json
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from docextract import donut_formato
from docextract.extractors.bedrock_vlm import _jpeg, pdf_a_imagenes
from docextract.llm.postprocess import CATALOGO_DESCARGADO, build_fields
from docextract.llm.prompts import validar
from docextract.schemas import DocType, ExtractedField, ExtractionResult

if TYPE_CHECKING:
    from PIL.Image import Image

__all__ = ["NAME", "DonutExtractor", "DonutResult", "pesos_disponibles"]

NAME = "donut"


def pesos_disponibles(model_dir: Path) -> bool:
    return (model_dir / "model.safetensors").is_file() and (model_dir / "donut_fea.json").is_file()


@dataclass(frozen=True)
class DonutResult:
    result: ExtractionResult
    valida: bool
    """Si la secuencia generada trae al menos un campo. Si no, los campos quedan vacíos."""
    secuencia: str


class DonutExtractor:
    def __init__(
        self,
        model_dir: Path,
        *,
        device: str | None = None,
        fp16: bool = False,
        cache_dir: Path | None = None,
        catalog: object = CATALOGO_DESCARGADO,
    ) -> None:
        import torch
        from transformers import DonutProcessor, VisionEncoderDecoderModel

        self.meta: dict[str, Any] = json.loads(
            (model_dir / "donut_fea.json").read_text(encoding="utf-8")
        )
        if self.meta.get("formato") != donut_formato.VERSION:
            raise ValueError(
                f"El modelo usa el formato {self.meta.get('formato')!r}; este código, "
                f"{donut_formato.VERSION!r}. Vuelve a entrenar o a descargar."
            )
        self.name = NAME
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self.fp16 = fp16 and self.device != "cpu"
        self.dtype = torch.float16 if self.fp16 else torch.float32
        self.processor = DonutProcessor.from_pretrained(model_dir)
        modelo = VisionEncoderDecoderModel.from_pretrained(model_dir)
        self.model = modelo.to(self.device, dtype=self.dtype).eval()
        self.lado: int = self.meta["lado"]
        self.campos: dict[str, list[str]] = self.meta["campos"]
        self.catalog = catalog
        self._torch = torch
        self._lock = threading.Lock()
        """La evaluación llama en paralelo; el modelo procesa un documento a la vez."""
        self.cache_dir = cache_dir
        manifest = json.loads((model_dir / "manifest.json").read_text(encoding="utf-8"))
        self.version = hashlib.sha256(
            json.dumps(manifest, sort_keys=True).encode() + str(self.dtype).encode()
        ).hexdigest()[:16]

    # -- interfaz común de los extractores de imagen ---------------------------------------

    def extract(self, images: Sequence[Image], doc_type: DocType) -> ExtractionResult:
        return self._leer(lambda: _jpeg(images[0], self.lado), doc_type, clave=None).result

    def extract_pdf(self, pdf: bytes, doc_type: DocType) -> DonutResult:
        clave = hashlib.sha256(pdf).hexdigest() if self.cache_dir else None
        if clave is not None and (guardado := self._cache_get(clave, doc_type)) is not None:
            return guardado

        def pagina() -> bytes:
            (jpeg,) = pdf_a_imagenes(pdf, lado=self.lado, max_paginas=1)
            return jpeg

        return self._leer(pagina, doc_type, clave=clave)

    # -- generación ------------------------------------------------------------------------

    def generar(self, jpeg: bytes, doc_type: DocType) -> str:
        """La secuencia que genera el modelo para una imagen (JPEG)."""
        with self._lock:
            return self._generar(jpeg, doc_type)

    def _generar(self, jpeg: bytes, doc_type: DocType) -> str:
        from PIL import Image

        torch = self._torch
        tokenizer = self.processor.tokenizer
        imagen = Image.open(io.BytesIO(jpeg)).convert("RGB")
        pixeles = self.processor(imagen, return_tensors="pt").pixel_values
        tarea = tokenizer.convert_tokens_to_ids(donut_formato.token_tarea(doc_type.value))
        with torch.inference_mode():
            salida = self.model.generate(
                pixel_values=pixeles.to(self.device, dtype=self.dtype),
                decoder_input_ids=torch.tensor([[tarea]], device=self.device),
                num_beams=1,
                do_sample=False,
                bad_words_ids=[[tokenizer.unk_token_id]],
            )
        return tokenizer.decode(salida[0], skip_special_tokens=False)

    def _leer(
        self, obtener_jpeg: Callable[[], bytes], doc_type: DocType, *, clave: str | None
    ) -> DonutResult:
        # Un documento a la vez, de la imagen a la secuencia. El reloj empieza dentro del
        # candado: la evaluación llama desde varios hilos y la espera por la GPU no es parte
        # de la latencia de un documento.
        with self._lock:
            start = time.perf_counter()
            secuencia = self._generar(obtener_jpeg(), doc_type)
            latencia = (time.perf_counter() - start) * 1000
        if clave is not None:
            self._cache_put(clave, doc_type, secuencia, latencia)
        return self._resultado(doc_type, secuencia, latencia)

    def _resultado(self, doc_type: DocType, secuencia: str, latencia: float) -> DonutResult:
        raw = donut_formato.de_secuencia(secuencia, self.campos[doc_type.value])
        valida = any(v is not None for v in raw.values())
        datos = validar(doc_type, raw)
        fields: dict[str, ExtractedField] = {}
        if valida and datos is not None:
            fields = build_fields(doc_type, datos, catalog=self.catalog)
        result = ExtractionResult(
            doc_type=doc_type, extractor=self.name, fields=fields, latency_ms=latencia
        )
        return DonutResult(result, valida, secuencia)

    # -- caché -----------------------------------------------------------------------------

    def _cache_path(self, clave: str, doc_type: DocType) -> Path:
        assert self.cache_dir is not None
        return self.cache_dir / self.version / f"{clave}_{doc_type.value}.json"

    def _cache_get(self, clave: str, doc_type: DocType) -> DonutResult | None:
        path = self._cache_path(clave, doc_type)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            secuencia, latencia = data["secuencia"], data["latencia_ms"]
        except (ValueError, KeyError, TypeError):
            # Un apagón puede dejar el archivo en ceros; generar de nuevo es gratis.
            return None
        return self._resultado(doc_type, secuencia, latencia)

    def _cache_put(self, clave: str, doc_type: DocType, secuencia: str, latencia: float) -> None:
        path = self._cache_path(clave, doc_type)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"secuencia": secuencia, "latencia_ms": latencia}
        # Como las cachés de OCR y de Bedrock: a un temporal y luego se renombra, para no dejar
        # un archivo a medias si el proceso se corta.
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(path)
