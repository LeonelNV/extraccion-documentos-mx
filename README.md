# extraccion-documentos-mx

Extracción automática de datos de documentos oficiales mexicanos (CURP, INE, Constancia de Situación Fiscal y comprobante de domicilio) para prellenar un formulario de alta. La persona sube sus documentos; el sistema extrae, valida y prellena los campos, y la persona solo revisa y confirma.

> **Este repositorio usa solo datos sintéticos.** No contiene ni acepta documentos reales: un hook de pre-commit y la CI bloquean cualquier PDF o imagen fuera de `data/synthetic/` y `docs/img/`, aunque se le cambie la extensión.

## Demo

```bash
make demo      # http://127.0.0.1:7860 (instala Gradio con uv sync --group demo)
```

La demo en Gradio prellena el formulario con el extractor A (OCR + reglas) en CPU, sin servicios de pago. Trae 6 personas ficticias precargadas (todo digital, todo foto, todo escaneo, una INE con otro domicilio, una errata en un apellido y un diseño de comprobante no visto) y acepta PDFs propios. Muestra el formulario como se propone para la pantalla de revisión: campos a revisar resaltados, de qué documento salió cada dato y las advertencias. **No subas documentos reales.** `make space` la empaqueta para un Space de Hugging Face (ver [app/README.md](app/README.md)).

![La demo: aviso, personas ficticias y la galería de sus documentos](docs/img/demo-muestras.png)

![El formulario prellenado de una persona cuya INE trae otro domicilio: los campos del domicilio y un apellido quedan resaltados para revisión, con su fuente y su advertencia](docs/img/demo-formulario.png)

![Documentos sintéticos de muestra](docs/img/muestras-sinteticas.jpg)

## El problema

Para dar de alta a una persona en un trámite de firma electrónica avanzada (FEA) se captura a mano un formulario de 14 datos y se suben 4 documentos. Este proyecto invierte el orden: la persona sube primero los documentos y el sistema extrae, valida y prellena el formulario. La persona solo revisa y confirma.

Lo difícil no es leer un PDF digital, sino:

- **escaneos y fotos de celular**, con desenfoque, perspectiva y luz desigual;
- **comprobantes de domicilio** de muchas empresas, cada una con su diseño;
- **no esconder errores**: un dato mal leído que nadie revisa termina en un registro oficial. Por eso cada campo dice de dónde salió y si hay que revisarlo, y la métrica principal es cuántos errores quedan marcados;
- **privacidad**: son documentos de identidad. El repositorio solo usa datos sintéticos y la API no guarda nada.

## Arquitectura

```mermaid
flowchart LR
    A["4 PDFs: CURP, INE,<br/>constancia fiscal, comprobante"] --> R{"¿Tiene capa<br/>de texto?"}
    R -- sí --> T["Parsers sobre el texto<br/>(reglas, sin ML)"]
    R -- "no: escaneo o foto" --> I["Extractor de imagen<br/>A: OCR + reglas<br/>B: OCR + LLM<br/>C1: modelo de visión<br/>C2: Donut"]
    T --> V["Normalización y validación<br/>CURP, RFC, fechas, SEPOMEX"]
    I --> V
    V --> F["Fusión por persona<br/>prioridades y cruces"]
    F --> J["Formulario prellenado<br/>valor, fuente, confianza,<br/>advertencias"]
    J --> P["La persona revisa<br/>y confirma"]
```

1. **Router** (`router.py`): si el PDF tiene capa de texto (CURP y CSF casi siempre la tienen), se lee directo; si es un escaneo o una foto, pasa a un extractor de imagen.
2. **Extractores de imagen** (`extractors/`), comparados bajo la misma interfaz:
   - **A, OCR + reglas:** Tesseract con preprocesamiento en OpenCV (contorno de la hoja, perspectiva, inclinación, iluminación). Lo leído pasa por los mismos parsers que la capa de texto.
   - **B, OCR + LLM:** el texto del OCR va a un LLM en Amazon Bedrock.
   - **C1, visión:** un modelo multimodal en Bedrock lee la imagen.
   - **C2, Donut:** un modelo de documentos con fine-tuning ([training/README.md](training/README.md)).

   En B y C1 la respuesta tiene esquema fijo y se valida con pydantic; todo pasa por los mismos validadores.
3. **Clasificación, normalización y validación** (`classify_ml.py`, `normalize.py`, `validators/`): qué documento es (TF-IDF + regresión logística), dígitos verificadores de CURP y RFC, fechas, y catálogo de códigos postales de SEPOMEX. Las reglas, sus fuentes y lo que no se pudo verificar están en [docs/validaciones.md](docs/validaciones.md).
4. **Fusión** (`fuse.py`): un formulario por persona.
   - Identidad: votan CURP, CSF e INE, en ese orden de prioridad; la fecha de nacimiento sale de la CURP si es válida.
   - RFC: solo de la CSF, validado contra la CURP.
   - Domicilio: el del comprobante; la CSF y la INE solo confirman. Si alguno es distinto, se marca `DOMICILIO_NO_COINCIDE`.
   - Un empate sin mayoría se marca para revisión (`VALOR_NO_COINCIDE` o `NOMBRE_NO_COINCIDE`) y gana el valor de mayor confianza.
5. **API y demo** (`api/`, `app/`): FastAPI en Docker y Gradio, con la misma lectura y fusión (`api/servicio.py`).

Los datos de evaluación salen de un generador sintético ([synth/README.md](synth/README.md)): personas ficticias con sus 4 documentos en PDF digital, escaneo y foto de celular, con casos difíciles (nombres compuestos, partículas, Ñ, un solo apellido, nacidos en el extranjero) e inconsistencias inyectadas. Un diseño de comprobante solo aparece en test.

## Resultados

Generados por `make eval` y `make train-clasificador` sobre el split test del dataset sintético (75 personas, 300 documentos). El detalle está en [reports/resultados.md](reports/resultados.md), [reports/clasificador.md](reports/clasificador.md) y [reports/fusion.md](reports/fusion.md).

**Formulario final por persona** (los 4 documentos fusionados; los digitales por la capa de texto y los escaneos y fotos por el extractor de cada fila):

| Extractor de imagen | Formularios 100% correctos | Campos correctos | Errores marcados para revisión | Formularios sin errores ocultos | Campos correctos marcados | Costo por persona |
|---|---:|---:|---:|---:|---:|---:|
| A: OCR + reglas | **93.3%** | **99.3%** | 71.4% (5 de 7) | 97.3% | **6.2%** | $0 |
| B: OCR + Nova Pro | 88.0% | 97.8% | 95.7% (22 de 23) | 98.7% | 22.9% | $0.00323 |
| C1: Qwen3-VL | 89.3% | 99.0% | **100%** (11 de 11) | **100%** | 15.4% | $0.00402 |
| C2: Donut | 80.0% | 95.9% | 100% (43 de 43) | 100% | 34.3% | $0 |

Inconsistencias inyectadas a propósito (domicilio de la INE distinto, comprobante antiguo, errata en un apellido, nacido en el extranjero, RFC distinto de la CURP) detectadas: 14 de 16 con A, B y C2; 15 de 16 con C1. Personas sin inconsistencias con alguna falsa alarma: 10% con A y C1, 30% con B, 60% con C2.

- **Lo que importa es "errores marcados para revisión"**: un error marcado lo corrige la persona; uno sin marcar llega a la FEA. C1 no deja errores ocultos en test; A deja 2 de 7 (un RFC mal leído que aun así cumple el dígito verificador y una calle incompleta). Por eso la API usa A por omisión (local, sin costo) y la guía de integración recomienda C1 para producción.
- **A tiene más formularios exactos que C1** (93.3% contra 89.3%), aunque C1 lee mejor cada documento. Los errores de C1 se concentran en el número exterior e interior (93.3% y 94.7% correctos), que salen del comprobante (la CSF y la INE solo confirman el domicilio); todos quedan marcados. Los campos correctos marcados son revisiones de más: cuestan tiempo, no exactitud.
- **Las reglas de fusión se diseñaron en val** y se probaron en una muestra de train. Al revisar errores de test se encontraron dos fallas de diseño, que se corrigieron: los empates en nombres no se marcaban (ahora llevan `NOMBRE_NO_COINCIDE`) y los nombres se comparaban con tolerancia también entre dos PDFs digitales, donde no hay error de lectura (ahora se comparan exactos). Con A, en test, las inconsistencias detectadas pasaron de 13 a 14 de 16 y los campos correctos marcados de 6.1% a 6.2%; en val no cambió nada.
- El umbral de revisión (confianza < 0.9) se eligió en val. Lo que lee un modelo (B, C1) llega con confianza 0.85 y siempre se revisa.

**Exactitud por campo del formulario fusionado** (test, 75 personas):

| Campo | A | B: Nova Pro | C1: Qwen3-VL | C2: Donut |
|---|---:|---:|---:|---:|
| curp | 97.3% | 97.3% | 100.0% | 100.0% |
| rfc | 97.3% | 94.7% | 100.0% | 93.3% |
| nombre y apellidos | 100.0% | 100.0% | 100.0% | 100.0% |
| fecha_nacimiento | 97.3% | 97.3% | 100.0% | 100.0% |
| nacionalidad | 100.0% | 100.0% | 100.0% | 100.0% |
| calle | 98.7% | 96.0% | 98.7% | 89.3% |
| numero_exterior | 100.0% | 94.7% | 93.3% | 93.3% |
| numero_interior | 100.0% | 98.7% | 94.7% | 100.0% |
| colonia | 100.0% | 97.3% | 100.0% | 90.7% |
| ciudad | 100.0% | 96.0% | 100.0% | 92.0% |
| estado | 100.0% | 100.0% | 100.0% | 94.7% |
| codigo_postal | 100.0% | 97.3% | 98.7% | 89.3% |

Latencia p50 por persona (suma de los 4 documentos, en una PC de escritorio): A 8.5 s, B 10.4 s, C1 6.5 s, C2 2.7 s (GPU).

**Documentos con todos los campos correctos** (entre paréntesis, cuántos hay en test):

| Documento | Digital (capa de texto) | Escaneo (OCR) | Foto de celular (OCR) |
|---|---:|---:|---:|
| CURP | 100.0% (48) | 86.4% (22) | 60.0% (5) |
| CSF | 100.0% (53) | 77.8% (18) | 25.0% (4) |
| INE | 100.0% (3) | 81.5% (27) | 26.7% (45) |
| Comprobante de domicilio | 100.0% (27) | 60.0% (15) | 33.3% (33) |
| Comprobante, diseño no visto en train | 100.0% (14) | 57.1% (7) | 15.4% (13) |

Latencia p50: de 32 a 364 ms por la capa de texto; de 2.4 a 6.8 s por OCR. Costo: $0.

**Clasificador de documentos** (exactitud; "no reconocido" cuenta como error):

| Texto | Documentos | Palabras clave | TF-IDF + regresión logística |
|---|---:|---:|---:|
| Todos | 300 | 84.0% | 98.3% |
| Capa de texto del PDF | 131 | 89.3% | 100.0% |
| OCR de escaneos y fotos | 169 | 79.9% | 97.0% |
| Comprobante de diseño no visto en train | 34 | 0.0% | 94.1% |

El router (texto vs. imagen) acierta en los 300.

**Extractores de imagen comparados** (`make eval`, los mismos 169 escaneos y fotos de test; detalle en [reports/comparacion.md](reports/comparacion.md)). Los modelos de Bedrock se eligieron en val ([reports/comparacion_val.md](reports/comparacion_val.md)); de Donut, en val se eligieron la época y float32:

| Extractor | Documentos 100% correctos | Campos correctos | Latencia p50 | Costo por documento |
|---|---:|---:|---:|---:|
| A: OCR + reglas | 53.8% | 72.1% | 2.7 s | $0 |
| B: OCR + Nova Micro | 27.8% | 70.7% | 3.4 s | $0.00006 |
| B: OCR + Nova Lite | 37.3% | 73.7% | 3.7 s | $0.00011 |
| **B: OCR + Nova Pro** (elegido en val) | 50.3% | 77.7% | 4.0 s | $0.00143 |
| C1: Nova Lite (imagen) | 12.4% | 58.3% | 1.5 s | $0.00019 |
| C1: Nova Pro (imagen) | 13.6% | 59.3% | 2.0 s | $0.00254 |
| **C1: Qwen3-VL 235B (imagen)** (elegido en val) | **75.1%** | **95.9%** | 2.7 s | $0.00179 |
| C2: Donut, local (GTX 1660 SUPER) | 30.2% | 74.7% | **1.0 s** | $0 |

Por tipo y modalidad, documentos 100% correctos:

| Documento | A | B: Nova Pro | C1: Qwen3-VL | C2: Donut |
|---|---:|---:|---:|---:|
| CURP escaneo (22) / foto (5) | 86.4% / 60.0% | 86.4% / 60.0% | 100.0% / 100.0% | 86.4% / 40.0% |
| CSF escaneo (18) / foto (4) | 77.8% / 25.0% | 77.8% / 25.0% | 77.8% / 50.0% | 66.7% / 0.0% |
| INE escaneo (27) / foto (45) | 81.5% / 26.7% | 66.7% / 28.9% | 74.1% / 60.0% | 25.9% / 0.0% |
| Comprobante escaneo (15) / foto (33) | 60.0% / 33.3% | 60.0% / 24.2% | 93.3% / 69.7% | 46.7% / 12.1% |
| Comprobante de diseño no visto (20) | 30.0% | 35.0% | 90.0% | 0.0% |

Cómo leer estos números:

- **El 100% de los digitales no dice nada de los documentos reales.** Leen la capa de texto que el mismo generador escribió. Lo que sí se mide así es que las reglas no se rompen con nombres compuestos, partículas, Ñ, sin segundo apellido ni números interiores. El dato que importa sale de `make eval-private` con documentos reales: en la última corrida, con una CURP y una CSF reales, todos los campos salieron encontrados y coherentes.
- **El extractor A es la línea base de la ruta de imagen.** Con escaneos funciona; con fotos se queda corto. Desenfoque, compresión y luz desigual borran las etiquetas chicas y confunden dígitos. Es lo que deben mejorar los extractores de las fases 6 y 7. Hay pocas fotos de CURP y CSF en test (5 y 4), así que esos porcentajes son poco precisos.
- **La latencia del OCR se midió con 4 procesos en paralelo** en una PC de 12 hilos. La CURP es la más lenta por su texto legal.
- **Generalización a un diseño no visto.** El parser genérico de comprobante lee los 14 recibos digitales de teléfono sin una regla escrita para ellos. El clasificador de palabras clave no reconoce ninguno, porque su vocabulario no está en las palabras clave; el entrenado reconoce 32 de 34.
- **El clasificador se entrenó sin las marcas de lo sintético.** Antes de entrenar se descarta todo renglón con "MUESTRA", "ficticio", "sintético" y similares. Con solo quitar esas palabras, el pie común de los comprobantes ("Empresa y documento...") le daba una pista que no existe en documentos reales, y el diseño no visto subía a 97.1%.
- **C1 con Qwen3-VL es el mejor extractor de imagen**, sobre todo en fotos y en el diseño de comprobante no visto, donde las reglas no generalizan. Cuesta menos de 2 décimas de centavo de dólar por documento (unos $1.79 por cada 1,000) y responde en menos de 3 s.
- **B con un LLM no supera a las reglas** con el mismo OCR: si el OCR leyó mal, el LLM no lo arregla, y a veces agrega errores, como confundir los renglones del domicilio. Nova Pro llega al nivel de A en la CURP y la CSF.
- **C1 con Nova no sirve para estos documentos:** desalinea los renglones del domicilio, deja fechas incompletas y lee mal la CURP.
- **C2 con Donut no alcanza a C1 ni a A en documentos completos**, aunque en campos correctos ya supera a A (74.7% contra 72.1%), es el más rápido (1.0 s en una GPU de escritorio) y no cuesta por documento. Lee bien lo que es grande y fijo: el nombre de la CSF (100%), el sexo de la INE (98.6%) y el número interior. Falla en el texto chico: en la INE confunde dígitos de la CURP (30.6% de CURPs exactas), la fecha y el código postal, y en fotos de INE no deja ningún documento completo. Con el diseño de comprobante no visto inventa texto (0% de documentos, 41.9% de campos): entrenado solo con 3 diseños, aprendió dónde están los campos en esos diseños, no a leer cualquier recibo.
- **De val a test C2 baja** de 40.4% a 30.2% de documentos completos. La mayor parte es el diseño no visto, que solo está en test; sin él queda en 34.2%. El último cambio al lector de secuencias se hizo al revisar errores de test con el primer modelo: un campo mal cerrado se tragaba los tokens de otros. Es una corrección del formato, no un ajuste; en val no cambió nada y en test subió los campos correctos de 69.9% a 71.0%.
- **Donut se entrenó dos veces.** En la primera corrida (12 épocas) la mejor época fue la última; en la segunda (36 épocas, 7.3 h en una T4) la mejor en val fue la 28 y desde la 21 se estanca alrededor de 79% de campos (curva en [training/README.md](training/README.md)). Se eligió el modelo nuevo en val (40.4% contra 34.3% de documentos) antes de evaluarlo en test, donde sube de 24.9% a 30.2%. La curva plana indica que más épocas ya no ayudan; lo que probablemente limita (no se probó) es el tamaño de entrada (1280×960, poco para el texto chico de la INE) y que solo vio 3 diseños de comprobante.
- **El costo se midió**, no se estimó: tokens que reporta Bedrock por los precios de la Price List API de AWS (us-east-1, noviembre de 2026). Comparar los 6 modelos en val y test, con el piloto y una corrección del prompt, costó $2.96 USD según los tokens reportados.
- **Solo modelos que corren en us-east-1**, por restricciones de la cuenta de AWS usada. Claude en Bedrock solo se ofrece con inferencia entre regiones, así que no entró en la comparación; el proveedor es configurable para agregarlo.
- **En la CURP solo se miden curp, nombre y apellidos**, porque son los únicos campos que la constancia imprime. Sexo, fecha y entidad de nacimiento y nacionalidad se deducen de la CURP.

## API

```bash
make api                       # http://127.0.0.1:8000/docs
curl -s http://127.0.0.1:8000/extract -F curp=@curp.pdf -F ine=@ine.pdf
make docker && make docker-run # la misma API en un contenedor (necesita Docker)
```

- `POST /extract` recibe hasta 4 PDFs (`curp`, `ine`, `csf`, `comprobante_domicilio`, todos opcionales) y devuelve el formulario prellenado y cómo se leyó cada documento. `GET /health` dice qué extractor usa y si tiene el catálogo de SEPOMEX.
- **Sin persistencia:** los PDFs se procesan en memoria, los extractores corren sin caché y los logs no llevan datos extraídos ni nombres de archivo (las pruebas lo comprueban).
- Configuración por variables de entorno: `DOCEXTRACT_EXTRACTOR` (`ocr_reglas` por omisión; `bedrock_vlm` para C1 con Qwen3-VL; `donut`), `DOCEXTRACT_MAX_MB` (10), `DOCEXTRACT_MAX_PAGINAS` (5), `DOCEXTRACT_REVIEW_THRESHOLD` (0.9).
- Errores con código estable: `SIN_DOCUMENTOS`, `ARCHIVO_DEMASIADO_GRANDE`, `NO_ES_PDF`, `PDF_ILEGIBLE`, `DEMASIADAS_PAGINAS`, `EXTRACTOR_NO_DISPONIBLE`.

El contrato completo, qué hacer con cada advertencia y las opciones de despliegue en AWS (ECS Fargate o Lambda) están en [docs/integracion-fea.md](docs/integracion-fea.md).

## Contrato de salida

Cada campo del formulario (`curp`, `rfc`, `nombre`, `apellido_paterno`, `apellido_materno`, `fecha_nacimiento`, `nacionalidad`, `calle`, `numero_exterior`, `numero_interior`, `colonia`, `ciudad`, `estado`, `codigo_postal`) tiene esta forma:

```json
{
  "value": "XAXX010101000",
  "confidence": 0.62,
  "source_doc": "csf",
  "warnings": [
    {
      "code": "CONFIANZA_BAJA",
      "message": "La confianza (0.62) está por debajo del umbral de revisión (0.90).",
      "fields": [],
      "docs": []
    }
  ],
  "needs_review": true
}
```

- `needs_review` es verdadero **si y solo si** el campo tiene advertencias, y cada advertencia explica por qué hay que revisarlo.
- `value: null` significa que no se encontró el dato; `""` significa que el documento indica que no existe (por ejemplo, sin apellido materno).
- Los códigos de advertencia son estables (`src/docextract/schemas.py`) y los mensajes nunca incluyen datos extraídos.

## Desarrollo

Requisitos: [uv](https://docs.astral.sh/uv/), git, make y Tesseract 5 para el OCR (en Windows: `winget install ezwinports.make UB-Mannheim.TesseractOCR`; en Ubuntu: `apt install tesseract-ocr`).

```bash
make install   # dependencias fijadas en uv.lock y hooks de pre-commit
make sepomex   # catálogo de códigos postales (no se versiona; ver docs/validaciones.md)
make tessdata  # modelos de Tesseract en español, fijados por SHA-256, en models/tessdata/
make synth     # dataset sintético en data/synthetic/ (no se versiona)
make eval      # evaluación en test, comparación A, B, C1 y C2 y formulario fusionado (gratis: B y C1 de la caché)
make train-clasificador   # entrena el clasificador y escribe reports/clasificador.md
make eval-llm  # compara A, B, C1 y C2 llamando a Bedrock (cuesta; tope acumulado de 10 USD)
make api       # la API en http://127.0.0.1:8000
make docker    # imagen de Docker de la API (make docker-run para levantarla)
make demo      # demo en Gradio en http://127.0.0.1:7860
make space     # la demo empaquetada para Hugging Face en dist/space/ (make space-docker la prueba)
make donut-datos          # train y val para entrenar Donut en Kaggle (ver training/README.md)
make donut-descargar      # instala los pesos de Donut de data/donut/descarga/, verificados
make test      # pruebas
make lint      # ruff
make help      # todos los objetivos
```

`make eval-llm` necesita credenciales de AWS con acceso a Bedrock en us-east-1 (por ejemplo, `aws login`); las pruebas nunca llaman a AWS. Donut en local necesita `uv sync --group donut` (PyTorch con CUDA 12.6, ~2.5 GB); sin él, `make eval` lo omite con un aviso.

Sin el catálogo de SEPOMEX las pruebas pasan igual: usan un catálogo ficticio, y las dos pruebas contra el catálogo real se omiten. `make synth` sí necesita el catálogo.

## Limitaciones

- **Solo datos sintéticos.** Los números de este README no dicen cómo le va con documentos reales. Con documentos reales solo se ha medido una CURP y una CSF (`make eval-private`), y salieron completas. El generador simula perspectiva, desenfoque, ruido, compresión, luz desigual y sombras, pero no reflejos en la mica de la INE, dedos que tapan texto ni documentos doblados.
- **Pocos diseños de comprobante.** Train tiene 3 diseños y test uno más. Los comprobantes reales vienen de muchas empresas más. Con el diseño no visto, A completa 30% de los comprobantes (documento por documento) y C1 90%.
- **No verifica autenticidad.** Revisa que los datos sean coherentes entre sí (dígitos verificadores, cruces, SEPOMEX), no que el documento sea auténtico. Un documento alterado con datos coherentes pasa. No debe usarse como verificación de identidad.
- **Reglas sin fuente oficial completa.** El algoritmo del dígito verificador de la CURP y del RFC no está publicado; el que se usa se verificó con una CURP y un RFC reales. Las claves de entidad y las palabras altisonantes vienen de listas de uso público ([docs/validaciones.md](docs/validaciones.md)).
- **El catálogo de SEPOMEX no se redistribuye**, por su licencia. Sin él, el domicilio no se valida contra el código postal; así corre la demo publicada.
- **Los números no se reproducen idénticos desde un clon nuevo.** El generador toma los domicilios del catálogo de SEPOMEX, que Correos de México actualiza seguido. Con la descarga del 2026-12-04, 29 de las 75 personas de test salieron distintas; en ese dataset, A completó 92.0% de los formularios (contra 93.3%), con 8 de 10 errores marcados (contra 5 de 7) y las mismas 14 de 16 inconsistencias detectadas. Los resultados se generaron con la descarga del 2026-11-27 (su SHA-256 queda en `data/synthetic/dataset.json`), y `make synth` avisa si el catálogo es otro. Por la misma razón, la caché de Bedrock no sirve para otro dataset: sin ella, `make eval` omite B y C1.
- **C1 y B mandan las imágenes a un tercero** (Amazon Bedrock, us-east-1). Aquí solo se mandaron datos sintéticos. Claude no entró en la comparación porque en la cuenta usada solo se ofrece con inferencia entre regiones.
- **Latencias de una PC de escritorio**, no de la nube. La API no tiene autenticación: supone que solo la llama el backend del trámite dentro de una red privada.
- **Un fallo del OCR sin explicar.** En una prueba, Tesseract falló una vez con un `OSError` en una INE escaneada y no se repitió en las decenas de peticiones de prueba siguientes. La API responde `503 EXTRACTOR_NO_DISPONIBLE` y el log ya registra dónde ocurre.

## Consideraciones éticas y de privacidad

- **Nunca documentos reales en el repositorio.** Un hook de pre-commit y la CI bloquean cualquier PDF o imagen fuera de `data/synthetic/` y `docs/img/`, aunque se le cambie la extensión, y la CI revisa todo el historial. `data/real/` está ignorada. La evaluación con documentos reales (`eval_private.py`) solo imprime métricas agregadas, nunca valores.
- **Minimización de datos.** La API y la demo procesan en memoria y no guardan PDFs ni valores; la demo borra la copia temporal de cada PDF en cuanto lo lee. Los logs solo llevan tipos de documento, rutas, códigos de advertencia y tiempos. Las pruebas comprueban que ni la CURP ni el nombre aparezcan en los logs y que no se escriban archivos.
- **Una persona decide.** El sistema propone y la persona confirma o corrige cada campo. Las advertencias piden revisión, no rechazan a nadie: una inconsistencia puede ser legítima (alguien que se mudó, reglas distintas del SAT y RENAPO). El diseño prioriza no esconder errores sobre tener menos campos que revisar.
- **Casos que suelen romper los sistemas.** El generador y las pruebas cubren nombres compuestos, partículas (DE LA, DEL), Ñ y diéresis, personas sin segundo apellido, sexo X en la CURP y personas nacidas en el extranjero. No se midieron nombres en lenguas indígenas fuera del vocabulario de Faker, nombres muy largos ni personas extranjeras sin CURP.
- **Datos de identidad a un modelo de terceros.** Mandar documentos reales a Bedrock, y en qué región, es una decisión del área de protección de datos de quien lo opere. Los PDFs digitales nunca salen del servidor, con cualquier extractor.
- **La demo pública** pide no subir documentos reales y no manda datos a ningún servicio externo (Gradio corre sin telemetría).

## Estructura

```
src/docextract/   paquete principal: esquemas, parsers, extractores, validadores y API
synth/            generador de datos sintéticos
training/         fine-tuning de Donut
eval/             evaluación de extractores
app/              demo en Gradio
space/            Dockerfile y README del Space de Hugging Face
scripts/          utilidades, incluido el bloqueo de documentos reales
data/synthetic/   datos generados (solo se versionan las muestras de samples/)
data/real/        ignorada por git; nunca se versiona
tests/            pruebas
```

## Trabajo futuro

- **Verificación de autenticidad vía QR del SAT.** La Constancia de Situación Fiscal trae un código QR del SAT. Leerlo y consultarlo permitiría confirmar que la constancia es auténtica, y no solo que sus datos son coherentes. No está implementado: por ahora el sistema no lee códigos QR. Los QR de los documentos sintéticos solo contienen datos de muestra.

## Licencia

[MIT](LICENSE)
