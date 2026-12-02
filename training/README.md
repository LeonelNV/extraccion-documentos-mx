# training/

| Archivo | Qué hace |
|---|---|
| `train_clasificador.py` | Clasificador de documentos TF-IDF + regresión logística (`make train-clasificador`). |
| `preparar_donut.py` | Exporta train y val para Kaggle (`make donut-datos`). |
| `donut_kaggle.ipynb` | Ajusta Donut en una GPU de Kaggle (extractor C2). Cada celda explica qué hace y por qué. |
| `probar_notebook.py` | Corre el notebook en local con datos mínimos (`make donut-humo`). |

## Donut (extractor C2) en Kaggle

Donut lee la imagen del documento y escribe sus campos, sin OCR. Partimos de
[`naver-clova-ix/donut-base`](https://huggingface.co/naver-clova-ix/donut-base) (MIT) y lo
ajustamos con los documentos sintéticos de train. Val sirve para elegir la mejor época; test
nunca sale de tu equipo.

### 0. Una sola vez

- Cuenta de Kaggle con el teléfono verificado (sin eso no hay GPU ni internet en los
  notebooks).
- Para `make donut-descargar NOTEBOOK=...` (bajar el output con el CLI): token de API en
  `~/.kaggle/access_token` (formato nuevo, `KGAT_...`). El CLI de Kaggle (≥ 2.2.5, en el
  grupo `donut`) lo lee de ahí.
- PyTorch con CUDA en local: `uv sync --group donut` (~2.5 GB). Instala torch 2.9.1 para
  CUDA 12.6, que funciona con drivers ≥ 560. `make install` (`uv sync --locked`) lo quita;
  vuelve a correr `uv sync --group donut` después.

### 1. Preparar y subir los datos

```bash
make donut-datos      # escribe data/donut/donut-fea-sinteticos.zip (~420 MB)
```

Rasteriza la página 1 de cada PDF de train y val (2,300 documentos) con la misma función que
usa la inferencia y escribe la secuencia objetivo de cada uno.

En Kaggle: **Datasets → New Dataset**.

1. Arrastra `data/donut/donut-fea-sinteticos.zip`.
2. **Title:** `donut-fea-sinteticos`.
3. Deja la visibilidad en **Private**.
4. **Create**.

Kaggle puede descomprimir el zip o dejarlo tal cual; el notebook acepta las dos formas.

### 2. Importar el notebook

1. **Code → New Notebook → File → Import Notebook**: sube `training/donut_kaggle.ipynb`.
2. Ponle título, por ejemplo `donut-fea`. Ese nombre forma la URL
   (`kaggle.com/code/<usuario>/donut-fea`), que usa `make donut-descargar`.
3. En el panel derecho, **Session options**:
   - **Accelerator: GPU T4 x2.** No elijas P100: el PyTorch actual de Kaggle ya no la soporta.
   - **Internet: On.** Descarga `donut-base` e instala `transformers`.
4. **Add Input → Datasets → Your Work** (o búscalo): `donut-fea-sinteticos`.

### 3. Piloto (~30 min de GPU)

Mide cuánto tarda y cuánta memoria usa antes de comprometer 11 horas.

1. Comprueba que la primera celda de código diga `MODO = "piloto"`.
2. **Run All** (sesión interactiva; ves la salida celda por celda).
3. Revisa la salida:
   - **Celda 4 (tokens):** debe decir `Ida y vuelta: 2300/2300 secuencias exactas`.
   - **Celda 10 (piloto):** por cada tamaño de imagen (1280×960 y 1600×1200) da segundos por
     paso y memoria máxima, o "no cabe en memoria". Con el tamaño elegido, también segundos
     por documento al generar y si guardar y recargar da lo mismo. Al final, cuántas épocas
     caben en 11 h.
4. Copia esas líneas (o descarga `piloto.json` de la pestaña *Output*) y pásamelas: con eso
   ajustamos `EPOCAS`, `LOTE` o `TAMANO`.
5. **Detén la sesión** (botón de encendido arriba a la derecha → *Stop session*). Una sesión
   interactiva sigue gastando cuota de GPU mientras esté abierta.

Los pesos del piloto no sirven (entrena unos cuantos pasos) y no se guardan en el output.

### 4. Entrenamiento completo (hasta ~11 h)

En la primera celda de código cambia a `MODO = "completo"` y ajusta `EPOCAS` si el piloto lo
sugirió. Hay dos formas de correrlo; el notebook es el mismo.

**A. En la sesión interactiva** (empieza de inmediato; la cola de *Save & Run All* puede
tardar horas):

1. Si la sesión del piloto sigue abierta, **detenla y abre una nueva**: el límite de Kaggle
   cuenta desde que abre la sesión, pero el reloj del notebook (`LIMITE_HORAS`) empieza en la
   primera celda de código. En una sesión nueva coinciden.
2. **Run All** en cuanto arranque la sesión.
3. Deja la pestaña abierta y el equipo sin suspenderse. Kaggle puede detener una sesión
   interactiva sin actividad o si se pierde la conexión del navegador, y al detenerse **borra
   `/kaggle/working/`**.
4. Cada vez que val mejora imprime `Mejor hasta ahora: guardado en ... y modelo.zip`. Ese
   `modelo.zip` (~810 MB) es lo único que hay que descargar. Si quieres un respaldo a medio
   entrenamiento, descárgalo en ese momento.
5. Al terminar (la última celda imprime `Tiempo total`), descarga `modelo.zip`: panel derecho
   → **Output** → `/kaggle/working` → ⋮ junto a `modelo.zip` → **Download**. **Después**
   detén la sesión.

**B. En segundo plano** (**Save Version → Save & Run All (Commit)**): puedes cerrar el
navegador, y Kaggle guarda `/kaggle/working/` como *Output* de la versión. El avance se ve en
la versión en curso → *Logs*.

En las dos formas, cada 50 pasos imprime la pérdida, los segundos por paso y la memoria, y al
final de cada época la exactitud en val. `/kaggle/working/` queda con:

- `modelo.zip`: la mejor época, lista para descargar;
- `modelo/`: lo mismo, sin empaquetar;
- `checkpoint/estado.pt` (~2.4 GB): para seguir entrenando, no se descarga;
- `metricas.json`: pérdida y exactitud en val por época.

El loop se detiene solo antes de `LIMITE_HORAS` (11 h): si Kaggle corta la sesión, se pierde
lo que no se haya guardado o descargado. También para tras 8 épocas sin mejorar en val
(`PACIENCIA`).

**Si el tiempo no alcanza** (solo en la forma B, porque necesita el output guardado): crea
otra versión con **Add Input → Your Work → Notebooks → `donut-fea`**, deja `REANUDAR = True` y
vuelve a hacer *Save & Run All*. Sigue desde la última época guardada.

### 5. Instalar los pesos y evaluar

```bash
uv sync --group donut
```

- **Forma A (interactiva):** pon el `modelo.zip` descargado en `data/donut/descarga/` del
  repositorio (crea la carpeta; está ignorada por git) y corre `make donut-descargar`.
- **Forma B (segundo plano):** `make donut-descargar NOTEBOOK=<usuario>/donut-fea` lo baja del
  output de la última versión con el CLI de Kaggle (solo `modelo/`).

Después:

```bash
make eval        # tabla A, B, C1 y C2 en test, sin costo
```

`make donut-descargar` instala en `models/donut/` solo si cada archivo coincide con su SHA-256
de `manifest.json`, si son los pesos del entrenamiento completo (no del piloto) y si el formato
de secuencia es el del repositorio. Si algo falla, no toca `models/donut/`. En
`data/donut/descarga/` también acepta los archivos de `modelo/` sueltos o un zip con otro
nombre (por ejemplo `modelo (1).zip`), siempre que haya uno solo.

C2 corre en tu GPU en float32, un documento a la vez. `--donut-fp16` en
`eval/evaluate_llm.py` prueba float16, que puede ser más rápido, pero en las GTX 16xx hay
reportes de resultados corruptos en float16 con otros modelos: se compara contra float32 en
val antes de usarlo.

### Prueba local antes de gastar GPU

```bash
make donut-humo                                                    # piloto mínimo
uv run --group donut python training/probar_notebook.py --modo completo
```

Corre las celdas del notebook en local con 6 documentos de train, 4 de val e imágenes de
640×480. Comprueba que todo corre de principio a fin (datos, tokens, entrenamiento,
evaluación, guardado, checkpoint), no la calidad.

### Corridas

Las dos en una T4 de Kaggle, en sesión interactiva, con entrada de 1280×960 (~0.69 s por
paso, ~12 min por época).

| Corrida | Épocas | Horas | Mejor época | Val (notebook): campos / documentos | Val (`make eval`) | Test (`make eval`) |
|---|---:|---:|---:|---:|---:|---:|
| 1 | 12 de 12 | < 3 | 12 (la última) | 75.7% / — | 34.3% docs, 76.7% campos | 24.9% docs, 71.0% campos |
| 2 (instalada) | 36 de 36 | 7.3 | 28 | 79.7% / 35.4% | 40.4% docs, 81.5% campos | 30.2% docs, 74.7% campos |

En la primera la mejor época fue la última, así que valía la pena seguir. La segunda empezó
de cero con `EPOCAS = 36` y `PACIENCIA = 8`. Su curva en val (métrica del notebook, campos
exactos; pérdida de train):

| Época | 1 | 2 | 3 | 5 | 8 | 12 | 16 | 21 | 24 | 28 | 32 | 36 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Val campos | 0.0% | 40.3% | 63.9% | 68.9% | 73.8% | 74.8% | 75.7% | 77.9% | 78.0% | **79.7%** | 79.3% | 79.0% |
| Pérdida | 6.29 | 1.57 | 0.43 | 0.13 | 0.046 | 0.018 | 0.009 | 0.004 | 0.003 | 0.001 | 0.002 | 0.002 |

Casi todo se aprende en las primeras 8 épocas; después sube despacio y desde la 21 se queda
alrededor de 79%. La pérdida de train llega a ~0.002: el modelo ya reproduce train casi
exacto, y lo que falla en val es generalizar (texto chico de la INE, fotos), no falta de
entrenamiento. El modelo se eligió en val, comparando las dos corridas con `make eval` en
val, antes de evaluarlo en test.

### Decisiones

- **Una imagen por documento, la página 1.** Los escaneos y fotos son de una página, y en la
  CSF digital todos los campos están en la primera.
- **Train completo, también digitales.** Rasterizados, son imágenes limpias de las mismas
  plantillas: más ejemplos para aprender el formato. Val y el reporte usan solo escaneos y
  fotos, lo que se compara con A, B y C1.
- **Token de tarea por tipo de documento.** Los demás extractores también reciben el tipo;
  así C2 compite en lo mismo.
- **Piezas que le faltan al vocabulario.** Al tokenizador de `donut-base` le faltan la Ñ
  mayúscula y el "1" en medio de una palabra ("…RRA1"): sin agregarlas, 303 de los 2,300
  documentos de train y val perdían algún carácter (54 por el "1", el dígito final de CURPs
  y RFCs). Se agregan como piezas del modelo Unigram, no como tokens especiales (esos
  insertan un espacio después: "MAGAÑ A"). El notebook comprueba con los 2,300 documentos que
  cada secuencia se recupera exacta.
- **float32 en local.** Con el primer modelo, en val float16 dio la misma exactitud (76.8%
  contra 76.7% de campos) y tardó el doble en la GTX 1660 SUPER (1.9 s contra 0.9 s por
  documento).
- **La métrica de val del notebook es solo para elegir la época** (comparación exacta). La
  que se reporta sale de `make eval`, con la misma normalización y validación que B y C1.
