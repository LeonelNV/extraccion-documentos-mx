# Formulario fusionado por persona, split test

Generado por `eval/evaluate_fusion.py` (`make eval`). No editar a mano. Cada persona sube sus 4 documentos; los digitales van por la capa de texto y los escaneos y fotos por el extractor de imagen de cada fila.

Fecha de referencia para la antigüedad del comprobante: 2026-11-01 (la del generador). Umbral de revisión: confianza < 0.9. B y C1 salen de la caché de `make eval-llm`; su costo es el de esa corrida. C2: Donut, época 28, en la GPU local.

## Resumen

| Extractor de imagen | Personas | Formularios 100% correctos | Campos correctos | Errores marcados para revisión | Formularios sin errores ocultos | Campos correctos marcados | Latencia p50 (suma de 4) | Costo por persona |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A: OCR + reglas | 75 | 93.3% | 99.3% | 71.4% (5 de 7) | 97.3% | 6.2% | 8.5 s | $0.00000 |
| B: OCR + Nova Pro | 75 | 88.0% | 97.8% | 95.7% (22 de 23) | 98.7% | 22.9% | 10.4 s | $0.00323 |
| C1: Qwen3 VL 235B A22B (imagen) | 75 | 89.3% | 99.0% | 100.0% (11 de 11) | 100.0% | 15.4% | 6.5 s | $0.00402 |
| C2: Donut (local) | 75 | 80.0% | 95.9% | 100.0% (43 de 43) | 100.0% | 34.3% | 2.7 s | $0.00000 |

- **Errores marcados para revisión:** de los campos que quedaron mal, cuántos tienen `needs_review`. Un error sin marcar llega a la FEA sin que nadie lo mire.
- **Formularios sin errores ocultos:** todos sus errores (si tiene) están marcados.
- **Campos correctos marcados:** revisiones de más; cuestan tiempo, no exactitud.

## Advertencias de cruce entre documentos

El generador inyecta inconsistencias a propósito (domicilio de la INE distinto, comprobante antiguo, errata en un apellido, nacido en el extranjero, RFC distinto de la CURP por reglas del SAT). Una advertencia de cruce en una persona sin inconsistencias es una falsa alarma.

| Extractor de imagen | Inconsistencias detectadas | Personas sin inconsistencias con alguna falsa alarma | Falsas alarmas más comunes |
|---|---:|---:|---|
| A: OCR + reglas | 87.5% (14 de 16) | 10.0% (6 de 60) | CURP_DATOS_NO_COINCIDEN (4), NOMBRE_NO_COINCIDE (3), RFC_NO_COINCIDE_CON_CURP (3) |
| B: OCR + Nova Pro | 87.5% (14 de 16) | 30.0% (18 de 60) | CURP_DATOS_NO_COINCIDEN (17), NOMBRE_NO_COINCIDE (9), DOMICILIO_NO_COINCIDE (6) |
| C1: Qwen3 VL 235B A22B (imagen) | 93.8% (15 de 16) | 10.0% (6 de 60) | CURP_DATOS_NO_COINCIDEN (4), NOMBRE_NO_COINCIDE (2), DOMICILIO_NO_COINCIDE (1) |
| C2: Donut (local) | 87.5% (14 de 16) | 60.0% (36 de 60) | DOMICILIO_NO_COINCIDE (24), CURP_DATOS_NO_COINCIDEN (21), NOMBRE_NO_COINCIDE (16) |

## Exactitud por campo

| Campo | A: OCR + reglas | B: OCR + Nova Pro | C1: Qwen3 VL 235B A22B (imagen) | C2: Donut (local) |
|---|---:|---:|---:|---:|
| curp | 97.3% | 97.3% | 100.0% | 100.0% |
| rfc | 97.3% | 94.7% | 100.0% | 93.3% |
| nombre | 100.0% | 100.0% | 100.0% | 100.0% |
| apellido_paterno | 100.0% | 100.0% | 100.0% | 100.0% |
| apellido_materno | 100.0% | 100.0% | 100.0% | 100.0% |
| fecha_nacimiento | 97.3% | 97.3% | 100.0% | 100.0% |
| nacionalidad | 100.0% | 100.0% | 100.0% | 100.0% |
| calle | 98.7% | 96.0% | 98.7% | 89.3% |
| numero_exterior | 100.0% | 94.7% | 93.3% | 93.3% |
| numero_interior | 100.0% | 98.7% | 94.7% | 100.0% |
| colonia | 100.0% | 97.3% | 100.0% | 90.7% |
| ciudad | 100.0% | 96.0% | 100.0% | 92.0% |
| estado | 100.0% | 100.0% | 100.0% | 94.7% |
| codigo_postal | 100.0% | 97.3% | 98.7% | 89.3% |
