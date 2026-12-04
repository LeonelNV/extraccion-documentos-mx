# app/: demo en Gradio

```bash
make demo      # http://127.0.0.1:7860
```

`make demo` instala Gradio la primera vez (`uv sync --group demo`).

En Windows, si haces clic dentro de la consola donde corre, la consola entra en modo de selección y congela el programa la próxima vez que escribe en el log: la demo deja de responder. Presiona Esc en la consola para soltarla.

**No subas documentos reales.** Es una demo con datos sintéticos.

## Qué hace

- **Muestras sintéticas.** Se elige una de las 6 personas ficticias de `data/synthetic/samples/` y la demo prellena el formulario. Las personas son:
  - todo digital;
  - todo foto;
  - todo escaneo;
  - una INE con otro domicilio;
  - un apellido con errata en la constancia fiscal;
  - documentos mixtos con un diseño de comprobante no visto.

  Además muestra la primera página de cada documento.
- **PDFs propios.** Hasta 4 PDFs, de 10 MB y 5 páginas como máximo.
- **Formulario.** Se muestra como la pantalla de revisión propuesta en [docs/integracion-fea.md](../docs/integracion-fea.md):
  - campos a revisar resaltados;
  - de qué documento salió cada dato;
  - advertencias por campo y generales;
  - cómo se leyó cada documento (capa de texto u OCR).

  La respuesta JSON completa, la misma de la API, está en un desplegable.

Usa el extractor A (OCR + reglas) en CPU y la misma lectura y fusión que la API (`docextract.api.servicio.procesar`). No usa Amazon Bedrock ni GPU.

Las muestras se evalúan con la fecha de referencia del dataset (2026-11-01), así su comprobante nunca sale antiguo. Los PDFs propios se evalúan con la fecha de hoy.

## Privacidad

- **Los PDFs subidos** se leen en memoria. Su copia temporal en la carpeta de Gradio se borra en cuanto se lee, aunque el archivo sea inválido. Por si algo falla, Gradio limpia su caché cada 10 minutos.
- **Lo que no se guarda:** ni valores extraídos ni nombres de archivo. Los logs solo llevan metadatos.
- **Gradio corre sin telemetría.** Su servidor no registra las peticiones (nivel `warning`).
- **SEPOMEX:** si el catálogo está descargado (`make sepomex`), el domicilio se valida contra él. En el Space no va, porque su licencia no permite redistribuirlo, y la demo lo dice.

## Publicar en un Space de Hugging Face

```bash
make tessdata space   # arma dist/space/: solo la lista de permitidos (scripts/preparar_space.py)
make space-docker     # la construye y la corre en local, como lo haría Hugging Face
```

`dist/space/` lleva:
- el `Dockerfile` y el `README.md` del Space, que están en [space/](../space/);
- el paquete;
- la demo;
- las muestras sintéticas;
- los modelos de Tesseract.

No lleva el catálogo de SEPOMEX, `data/real/`, cachés, pesos de Donut ni secretos. El script falla si encuentra un PDF o una imagen fuera de las muestras.

Para publicar:

1. **Crea el Space** en huggingface.co, con SDK **Docker** y hardware **CPU basic**. Según la documentación de Hugging Face (consultada el 2026-12-03), el hardware CPU basic no cobra por hora, pero crear un Space de Docker o Gradio requiere un plan de pago (PRO en cuentas personales).
2. **Inicia sesión** con un token de escritura:

   ```bash
   uv run --group demo hf auth login
   ```

   El token se guarda en tu perfil de usuario, nunca en el repo.
3. **Sube el paquete:**

   ```bash
   uv run --group demo hf upload <usuario>/<space> dist/space . --repo-type space
   ```

   `hf upload` sube por HTTP, así que los PDFs de las muestras no necesitan Git LFS. El Space construye la imagen con el `Dockerfile` y corre la demo en el puerto 7860, con el usuario de uid 1000.

En hardware gratis, el Space se duerme si nadie lo usa y despierta en la siguiente visita.
