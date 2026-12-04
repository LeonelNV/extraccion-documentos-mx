# Integración con la FEA

Guía para el equipo que integra la extracción en el alta de la FEA. Cubre el flujo de pantallas, el contrato de la API, qué hacer con cada advertencia, los errores, la privacidad, qué extractor usar y cómo desplegar en AWS.

Todos los números salen del dataset sintético (`make eval`, split test, 75 personas). Con documentos reales hay que volver a medir antes de fijar umbrales; `eval/eval_private.py` lo hace sin exponer datos (ver [eval/README.md](../eval/README.md)).

## Flujo en tres pasos

1. **La persona sube sus documentos.** Hay cuatro entradas: CURP, INE, constancia de situación fiscal (CSF) y comprobante de domicilio. Todas son opcionales y cada una acepta un PDF. Si falta alguno, la API lo avisa (`DOCUMENTO_FALTANTE`) y llena lo que pueda con los demás. Sin CSF no hay RFC; sin comprobante, el domicilio sale de la CSF o de la INE.
2. **La persona revisa el formulario prellenado.** Cada campo trae su valor y tres datos para la pantalla:
   - `needs_review: true` → resaltar el campo (color, ícono) y pedir que lo confirme o lo corrija. Es verdadero **si y solo si** el campo tiene advertencias.
   - `warnings[].message` → mostrarlo junto al campo. Está escrito para la persona y nunca incluye datos personales.
   - `source_doc` → "Tomado de tu INE". Ayuda a que la persona sepa contra qué documento comparar.

   Los campos sin advertencias se muestran prellenados y editables, sin resaltar. Las advertencias globales (`warnings` de primer nivel, por ejemplo un documento faltante o un comprobante antiguo) van arriba del formulario.
3. **Fotografía y huella, sin cambios.** La extracción no las toca. Correo y teléfono los sigue capturando la persona.

Lo que la persona confirma es lo que se guarda: la extracción solo propone valores.

## Contrato de la API

La documentación interactiva está en `/docs` (OpenAPI en `/openapi.json`).

### `POST /extract`

`multipart/form-data`, con hasta cuatro archivos en los campos `curp`, `ine`, `csf` y `comprobante_domicilio`:

```bash
curl -s http://127.0.0.1:8000/extract \
  -F curp=@curp.pdf -F ine=@ine.pdf -F comprobante_domicilio=@comprobante.pdf
```

Respuesta (persona sintética `train-00000`, sin CSF; recortada a 4 de los 14 campos):

```json
{
  "curp": {
    "value": "RIMG660611HCSXGR09",
    "confidence": 0.99,
    "source_doc": "curp",
    "warnings": [],
    "needs_review": false
  },
  "rfc": {
    "value": null,
    "confidence": 0.0,
    "source_doc": null,
    "warnings": [
      {"code": "CAMPO_NO_ENCONTRADO", "message": "No se encontró el dato en los documentos.", "fields": [], "docs": []}
    ],
    "needs_review": true
  },
  "fecha_nacimiento": {
    "value": "1966-06-11",
    "confidence": 0.99,
    "source_doc": "curp",
    "warnings": [],
    "needs_review": false
  },
  "numero_interior": {
    "value": "",
    "confidence": 0.95,
    "source_doc": "comprobante_domicilio",
    "warnings": [],
    "needs_review": false
  },
  "warnings": [
    {"code": "DOCUMENTO_FALTANTE", "message": "Falta la constancia de situación fiscal.", "fields": [], "docs": ["csf"]}
  ],
  "documentos": [
    {"doc_type": "curp", "ruta": "texto", "extractor": "texto_reglas", "latency_ms": 748.3},
    {"doc_type": "ine", "ruta": "texto", "extractor": "texto_reglas", "latency_ms": 569.5},
    {"doc_type": "comprobante_domicilio", "ruta": "texto", "extractor": "texto_reglas", "latency_ms": 203.8}
  ]
}
```

- **Campos:** `curp`, `rfc`, `nombre`, `apellido_paterno`, `apellido_materno`, `fecha_nacimiento` (ISO 8601), `nacionalidad` (ISO 3166-1 alfa-2), `calle`, `numero_exterior`, `numero_interior`, `colonia`, `ciudad`, `estado`, `codigo_postal`. Siempre vienen los 14.
- **`value`:** `null` significa que no se encontró el dato, y siempre trae `CAMPO_NO_ENCONTRADO`. `""` significa que el documento indica que no existe (sin apellido materno, sin número interior) y no pide revisión por sí solo.
- **Formato:** mayúsculas, sin acentos y con Ñ, como guarda la FEA nombres y domicilio.
- **`confidence`:** de 0 a 1. Bajo el umbral (0.9 por omisión, `DOCEXTRACT_REVIEW_THRESHOLD`), el campo recibe `CONFIANZA_BAJA`. Lo leído por un modelo (C1, B) llega con 0.85, así que siempre se revisa.
- **`warnings[]`:** `code` es estable y es lo que debe leer el código de la FEA. `message` es para la persona. `fields` dice a qué campos afecta una advertencia global y `docs` qué documentos están involucrados. Una advertencia global también se copia en cada campo de su `fields`, así que basta con leer `needs_review` campo por campo.
- **`documentos[]`:** cómo se leyó cada archivo. `ruta: "texto"` es la capa de texto del PDF (exacta, sin ML); `"imagen"` es un escaneo o foto que pasó por el extractor de imagen. Sirve para monitoreo; no hace falta mostrarlo.

### `GET /health`

```json
{"status": "ok", "version": "0.1.0", "extractor_imagen": "ocr_reglas", "sepomex": true}
```

`sepomex: false` significa que la API arrancó sin el catálogo de códigos postales y no valida el domicilio. En producción debe ser `true`; conviene que el health check del balanceador lo revise.

## Qué hacer con cada advertencia

La regla general: **si `needs_review` es verdadero, la persona confirma el campo**. La tabla dice qué más conviene hacer.

| Código | Qué significa | Qué hacer en la FEA |
|---|---|---|
| `CAMPO_NO_ENCONTRADO` | No se encontró el dato. Global con `fields: ["fecha_emision"]`: no se leyó la fecha del comprobante. | Campo vacío y obligatorio. Si es la fecha del comprobante, pedir que confirme que tiene menos de 3 meses o que suba otro. |
| `CONFIANZA_BAJA` | Se leyó, pero con poca certeza (foto borrosa, valor leído por un modelo). | Resaltar y pedir confirmación. |
| `DOCUMENTO_FALTANTE` | No se recibió ese documento (`docs`). | Si el documento es obligatorio para el alta, pedirlo antes de continuar. |
| `DOCUMENTO_NO_RECONOCIDO` | El archivo no parece del tipo con el que se subió (por ejemplo, una INE en el campo de CURP). Sus datos se usan solo si no hay otra fuente. | Pedir que revise qué archivo subió en ese campo. |
| `FECHA_INVALIDA` | Una fecha no se reconoce, no existe o está en el futuro. | Pedir la fecha a mano. |
| `CURP_FORMATO_INVALIDO`, `CURP_DIGITO_VERIFICADOR_INVALIDO` | La CURP no cumple el formato oficial o su dígito verificador. Casi siempre es un carácter mal leído. | Pedir que la corrija comparando con su documento. La FEA puede validarla después contra RENAPO. |
| `CURP_DATOS_NO_COINCIDEN` | La fecha, el sexo o la entidad que se deducen de la CURP no coinciden con lo que dicen otros documentos. | Revisar CURP y fecha de nacimiento; uno de los dos está mal leído o mal impreso. |
| `CURP_NACIDO_EN_EXTRANJERO` | La CURP dice "nacido en el extranjero" (entidad NE). La nacionalidad se prellena MX con confianza 0.5. | Pedir que confirme la nacionalidad. |
| `RFC_FORMATO_INVALIDO`, `RFC_HOMOCLAVE_INVALIDA` | El RFC no cumple la estructura o su dígito verificador. | Pedir que lo corrija contra su constancia. |
| `RFC_NO_COINCIDE_CON_CURP` | Los primeros 10 caracteres del RFC no corresponden a la CURP. Puede ser legítimo: el SAT y RENAPO aplican reglas distintas en algunos casos (un solo apellido, palabras inconvenientes). | Pedir que confirme ambos; no bloquear. |
| `RFC_GENERICO` | Es un RFC genérico (público en general o extranjero), que no identifica a la persona. | Pedir su RFC personal. |
| `NOMBRE_NO_COINCIDE` | El nombre o un apellido difiere entre documentos, o dos documentos empatan sin mayoría. | Pedir que confirme cómo se escribe; mostrar de qué documento salió (`source_doc`). |
| `VALOR_NO_COINCIDE` | Dos documentos dan valores distintos para un campo que no es nombre ni domicilio, y ninguno tiene mayoría. Se eligió el de mayor confianza. | Pedir confirmación. |
| `DOMICILIO_NO_COINCIDE` | El domicilio de la CSF o de la INE es distinto del comprobante (difieren al menos dos de: CP, número exterior, calle). Se usa el del comprobante y la advertencia va en todos los campos del domicilio. | Es común (la persona se mudó y no actualizó la INE). Pedir que confirme que el domicilio actual es el del comprobante. |
| `CP_NO_EXISTE` | El código postal no está en el catálogo de SEPOMEX. | Pedir que lo corrija. |
| `CP_NO_COINCIDE_CON_ESTADO`, `CP_NO_COINCIDE_CON_MUNICIPIO` | El CP existe, pero en otro estado o municipio. | Revisar CP, estado y ciudad; uno está mal leído. |
| `COLONIA_NO_ENCONTRADA` | La colonia no corresponde al CP. | Ofrecer la lista de colonias del CP (la FEA puede consultarla en el catálogo de SEPOMEX). |
| `COMPROBANTE_ANTIGUO` | El comprobante tiene más de 3 meses (`comprobante_max_months` en `ValidationConfig`). | Pedir uno reciente si la norma de la FEA lo exige. |

Las advertencias de cruce entre documentos (`NOMBRE_NO_COINCIDE`, `DOMICILIO_NO_COINCIDE`, `CURP_DATOS_NO_COINCIDEN`, `RFC_NO_COINCIDE_CON_CURP`) también aparecen cuando un documento está bien pero se leyó mal. En test, con el extractor C1, el 10% de las personas sin inconsistencias reales recibió al menos una (6 de 60). Por eso piden confirmación y no bloquean el alta.

Las reglas de cada validación y sus fuentes están en [validaciones.md](validaciones.md).

## Errores

Los errores 4xx y 5xx propios de la API tienen esta forma:

```json
{"detail": {"code": "NO_ES_PDF", "message": "El archivo no es un PDF.", "campo": "ine"}}
```

| HTTP | `code` | Cuándo | Qué hacer |
|---:|---|---|---|
| 400 | `SIN_DOCUMENTOS` | La petición no trae ningún archivo. | Error del cliente. |
| 413 | `ARCHIVO_DEMASIADO_GRANDE` | Un PDF pasa de `DOCEXTRACT_MAX_MB` (10 MB por omisión). | Pedir un archivo más chico; conviene validar el tamaño en el navegador antes de subir. |
| 415 | `NO_ES_PDF` | El archivo no empieza con `%PDF-` (se revisa el contenido, no la extensión). | Pedir un PDF. Si la FEA acepta fotos JPG, convertirlas a PDF antes de enviarlas. |
| 422 | `PDF_ILEGIBLE` | El PDF está dañado o cifrado. | Pedir otro archivo. |
| 422 | `DEMASIADAS_PAGINAS` | El PDF pasa de `DOCEXTRACT_MAX_PAGINAS` (5). | Pedir solo las páginas del documento. |
| 503 | `EXTRACTOR_NO_DISPONIBLE` | El extractor de imagen falló (Bedrock sin permisos, con throttling tras 6 intentos, o caído). | Reintentar más tarde; si persiste, dejar que la persona capture a mano. |

`campo` dice qué archivo causó el error. Ningún mensaje repite el nombre del archivo ni su contenido.

## Privacidad

- **Sin persistencia.** Los PDFs se procesan en memoria. Starlette pasa a un archivo temporal los de más de 1 MB y lo borra al terminar la petición. Los extractores corren sin caché y la API no tiene base de datos.
- **Logs sin datos personales.** Una línea por petición, con tipos de documento, rutas, códigos de advertencia, número de campos a revisar y tiempo. Nunca valores extraídos, nombres de archivo ni mensajes de excepción. Las bibliotecas que en DEBUG registran el texto del PDF (pdfminer, con la CURP incluida) quedan en WARNING. Las pruebas lo verifican con los datos sintéticos (`tests/test_api.py`).
- **Imagen de Docker.** Se construye con una lista de permitidos (`.dockerignore`): no entran `data/real/`, cachés ni secretos. Corre con un usuario sin privilegios.
- **Con C1, los escaneos y fotos salen a Amazon Bedrock.** En este proyecto solo se enviaron datos sintéticos y solo se probó us-east-1. Enviar documentos reales a Bedrock, y en qué región, es una decisión del área de protección de datos de la FEA. Los PDFs digitales (capa de texto) nunca salen del servidor, con cualquier extractor.

## Qué extractor usar

Solo cambia cómo se leen los **escaneos y fotos**; los PDFs digitales siempre van por la capa de texto. Se elige con `DOCEXTRACT_EXTRACTOR`.

Formulario fusionado por persona, split test (75 personas, 4 documentos cada una; detalle en [reports/fusion.md](../reports/fusion.md)):

| Extractor | Formularios 100% correctos | Errores marcados para revisión | Formularios sin errores ocultos | Campos correctos marcados | Latencia p50 | Costo por persona |
|---|---:|---:|---:|---:|---:|---:|
| `ocr_reglas` (A, por omisión) | 93.3% | 5 de 7 | 97.3% | 6.2% | 8.5 s | $0 |
| `bedrock_vlm` (C1, Qwen3-VL) | 89.3% | 11 de 11 | **100%** | 15.4% | 6.5 s | $0.00402 |

- **Errores marcados:** de los campos que quedaron mal, cuántos traen `needs_review`. Un error sin marcar llega a la FEA sin que nadie lo vea.
- **Latencia:** suma de los 4 documentos, medida en una PC de escritorio. La API los procesa en paralelo, así que la espera real es menor: 5.6 s para una persona con 4 fotos y el extractor A.

**Por omisión, A:** corre en el servidor, no cuesta por documento y no saca datos de la infraestructura. Es lo adecuado para desarrollo y pruebas.

**Recomendado para producción, C1** (`DOCEXTRACT_EXTRACTOR=bedrock_vlm`):

- En test, todos los errores de C1 quedaron marcados para revisión (11 de 11). Con A, 2 de 7 pasaron sin marcar: un RFC con la homoclave mal leída que aun así cumplía el dígito verificador y una calle incompleta.
- C1 lee mucho mejor las fotos de celular y los diseños de comprobante que nunca vio (documento por documento, 90% de comprobantes de diseño no visto completos, contra 30% de A; ver [reports/comparacion.md](../reports/comparacion.md)).
- Cuesta unos 4 USD por cada 1,000 altas, medido con los tokens que reporta Bedrock y los precios de us-east-1 de noviembre de 2026. Solo cuestan los documentos que son escaneo o foto.
- A cambio, pide revisar más campos correctos (15.4% contra 6.2%), porque todo lo que lee un modelo llega con confianza 0.85.
- Necesita credenciales de AWS con `bedrock:InvokeModel` sobre ese modelo y la aprobación de privacidad del apartado anterior.

C2 (Donut) no se recomienda: deja errores marcados, pero solo 80% de formularios completos y 60% de falsas alarmas de cruce.

## Despliegue en AWS

La imagen de Docker (`make docker`) es la misma para cualquier opción: Python 3.12, Tesseract, el catálogo de SEPOMEX y la API en el puerto 8000.

### Límites que deciden la opción

Tomados de las guías de AWS consultadas el 2026-12-02. Hay que confirmarlos en la documentación oficial antes de desplegar, porque cambian:

| Servicio | Límite | Efecto aquí |
|---|---|---|
| Lambda, invocación síncrona | 6 MB de petición y 6 MB de respuesta | 4 PDFs de hasta 10 MB no caben. |
| Lambda | Tiempo máximo de 1,800 s (30 min); memoria de 128 a 10,240 MB (1 vCPU a 1,769 MB) | El tiempo sobra; la CPU limita el OCR de A. |
| Lambda, paquete | Zip: 50 MB comprimido, 250 MB descomprimido. Imagen de contenedor: 10 GB | Tesseract y OpenCV piden imagen de contenedor. |
| API Gateway REST | 29 s de integración (ampliable solo en endpoints regionales o privados); 10 MB de payload | Ajustado para A con fotos. |
| API Gateway HTTP API | 30 s, no ampliable; 10 MB de payload | Igual. |
| Lambda Function URL | Sin WAF ni límite de peticiones propio | No exponer así una API pública con datos personales. |

**Sin verificar:** el límite de tamaño de cuerpo del Application Load Balancer. Hay que confirmarlo en la documentación de ELB antes de fijar `DOCEXTRACT_MAX_MB`.

### Recomendación: ECS Fargate detrás de un ALB

Se recomienda porque la imagen corre sin cambios de código, con los límites actuales (10 MB por PDF), sin el tope de 6 MB de Lambda ni el de 29–30 s de API Gateway.

- **Red:** tareas en subredes privadas. El ALB es el único punto de entrada, con TLS y AWS WAF. Bedrock se alcanza por un VPC endpoint de Bedrock Runtime para que el tráfico no salga a internet.
- **Permisos:** un rol de tarea con `bedrock:InvokeModel` solo sobre el modelo de C1, sin acceso a S3 ni a otros servicios. La API no necesita más.
- **Health check:** `GET /health`, y revisar que `sepomex` sea `true`.
- **Tamaño:** con A, el OCR usa CPU: empezar con 2 vCPU y medir. Con C1 la tarea casi solo espera a Bedrock, así que basta menos CPU.
- **Logs:** a CloudWatch Logs, que ya no llevan datos personales.

### Alternativa: Lambda con imagen de contenedor

Conviene si el tráfico es bajo o con muchas horas sin uso, porque Lambda no cobra mientras no hay peticiones. FastAPI corre como Event Function con la misma imagen, más Lambda Web Adapter, detrás de API Gateway. Antes hay que resolver el tope de 6 MB, con una de dos opciones:

1. **Subida directa a S3 con URL prefirmada.** El navegador sube cada PDF a un bucket privado y la API recibe las claves de los objetos. Hay que borrar cada objeto al terminar y poner una regla de lifecycle de respaldo. Requiere un endpoint nuevo que **no está implementado**.
2. **Bajar `DOCEXTRACT_MAX_MB`** para que los 4 PDFs juntos quepan en 6 MB (unos 1.4 MB por archivo). Es más simple, pero obliga a comprimir las fotos en el navegador.

Con A, medir la latencia de 4 fotos con distintas memorias antes de elegir: la CPU de Lambda crece con la memoria, y el límite de 29–30 s de API Gateway queda cerca si el OCR corre con poca CPU. Con C1, el tiempo lo pone Bedrock y la memoria importa menos.

### Pendiente antes de producción

- Medir con documentos reales (`make eval-private`) y recalibrar `DOCEXTRACT_REVIEW_THRESHOLD`.
- Autenticación entre la FEA y la API: no está implementada; la API supone que solo la llama el backend de la FEA dentro de la VPC.
- La latencia en la nube no se ha medido: todos los tiempos de esta guía son de una PC de escritorio.
