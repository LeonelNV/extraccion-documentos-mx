# Cada receta es un solo comando simple para que funcione igual con cmd.exe (make en
# Windows desde PowerShell) y con sh (Git Bash, Linux, CI). Las descripciones con "##"
# las muestra `make help`.

.DEFAULT_GOAL := help
.PHONY: help install lint format test check-data ci sepomex verificar-claves tessdata synth synth-samples eval eval-llm precios-bedrock train-clasificador donut-datos donut-humo donut-descargar eval-private esqueleto api docker docker-run demo space space-docker

# C2 (Donut) entra en las comparaciones si ya descargaste los pesos: entonces se usa el grupo
# de dependencias con PyTorch. Sin pesos, no se instala nada extra.
DONUT := $(if $(wildcard models/donut/model.safetensors),--group donut,)

help: ## Muestra esta ayuda
	@uv run --no-project python scripts/make_help.py Makefile

install: ## Instala dependencias (uv.lock) y los hooks de pre-commit
	uv sync --locked
	uv run pre-commit install

lint: ## Revisa estilo y formato con ruff
	uv run ruff check .
	uv run ruff format --check .

format: ## Corrige formato y errores autocorregibles con ruff
	uv run ruff format .
	uv run ruff check --fix .

test: ## Corre las pruebas
	uv run pytest

check-data: ## Revisa que no haya documentos reales en todo el historial de git
	uv run python scripts/check_no_real_data.py --history

ci: lint check-data test ## Lo mismo que corre CI

sepomex: ## Descarga el catálogo de códigos postales de SEPOMEX a data/sepomex/
	uv run python scripts/download_sepomex.py

verificar-claves: ## Comprueba los dígitos verificadores con CURPs/RFCs reales (solo imprime conteos)
	uv run python scripts/verificar_claves.py

tessdata: ## Descarga los modelos de Tesseract (español) a models/tessdata/ y los verifica
	uv run python scripts/download_tessdata.py

synth: ## Genera el dataset sintético en data/synthetic/ (requiere make sepomex; usa --force)
	uv run python -m synth --force

synth-samples: ## Regenera las muestras versionadas de data/synthetic/samples/
	uv run python -m synth --samples

eval: ## Evalúa texto y A, compara A, B, C1 y C2, y el formulario fusionado en test (gratis: B y C1 de la caché)
	uv run python eval/evaluate.py --split test
	uv run $(DONUT) python eval/evaluate_llm.py --split test --solo-cache
	uv run $(DONUT) python eval/evaluate_fusion.py --split test

eval-llm: ## Compara A, B, C1 y C2 en test llamando a Bedrock (cuesta; tope acumulado de 10 USD)
	uv run $(DONUT) python eval/evaluate_llm.py --split test

precios-bedrock: ## Muestra los precios actuales de Bedrock contra src/docextract/llm/precios_bedrock.json
	uv run python scripts/precios_bedrock.py

train-clasificador: ## Entrena el clasificador TF-IDF + regresión logística y escribe reports/clasificador.md
	uv run python training/train_clasificador.py

donut-datos: ## Prepara train y val para Kaggle en data/donut/donut-fea-sinteticos.zip
	uv run python training/preparar_donut.py

donut-humo: ## Corre el notebook de Kaggle en local con datos mínimos (requiere uv sync --group donut)
	uv run --group donut python training/probar_notebook.py

donut-descargar: ## Verifica e instala los pesos de Donut de data/donut/descarga/ (o NOTEBOOK=usuario/notebook)
	uv run --group donut python scripts/descargar_donut.py $(if $(NOTEBOOK),--notebook $(NOTEBOOK),--desde data/donut/descarga)

eval-private: ## Evalúa con tus documentos reales de data/real/ (solo imprime conteos)
	uv run python eval/eval_private.py

esqueleto: ## Estructura de tus documentos de data/real/ con los datos enmascarados
	uv run python eval/esqueleto.py

api: ## Levanta la API en http://127.0.0.1:8000 (documentación en /docs)
	uv run uvicorn docextract.api.main:app --host 127.0.0.1 --port 8000

demo: ## Demo de Gradio con muestras sintéticas en http://127.0.0.1:7860
	uv run --group demo python app/demo.py

space: ## Arma en dist/space/ la demo para un Space de Hugging Face (requiere make tessdata)
	uv run python scripts/preparar_space.py

space-docker: space ## Construye y corre en local la demo del Space (http://127.0.0.1:7860)
	docker build -t docextract-demo dist/space
	docker run --rm -p 127.0.0.1:7860:7860 docextract-demo

docker: ## Construye la imagen de la API (requiere make tessdata y make sepomex)
	docker build -t docextract-api .

docker-run: ## Corre la imagen de la API en http://127.0.0.1:8000
	docker run --rm -p 127.0.0.1:8000:8000 docextract-api
