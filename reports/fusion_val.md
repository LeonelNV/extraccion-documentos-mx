# Formulario fusionado por persona, split val

Generado por `eval/evaluate_fusion.py` (`make eval`). No editar a mano. Cada persona sube sus 4 documentos; los digitales van por la capa de texto y los escaneos y fotos por el extractor de imagen de cada fila.

Fecha de referencia para la antigüedad del comprobante: 2026-11-01 (la del generador). Umbral de revisión: confianza < 0.9. B y C1 salen de la caché de `make eval-llm`; su costo es el de esa corrida. C2: Donut, época 28, en la GPU local.

## Resumen

| Extractor de imagen | Personas | Formularios 100% correctos | Campos correctos | Errores marcados para revisión | Formularios sin errores ocultos | Campos correctos marcados | Latencia p50 (suma de 4) | Costo por persona |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A: OCR + reglas | 75 | 90.7% | 99.0% | 100.0% (11 de 11) | 100.0% | 5.7% | 9.4 s | $0.00000 |
| B: OCR + Nova Pro | 75 | 85.3% | 98.2% | 100.0% (19 de 19) | 100.0% | 28.0% | 11.4 s | $0.00342 |
| C1: Qwen3 VL 235B A22B (imagen) | 75 | 96.0% | 99.7% | 100.0% (3 de 3) | 100.0% | 19.4% | 6.6 s | $0.00424 |
| C2: Donut (local) | 75 | 77.3% | 96.1% | 100.0% (41 de 41) | 100.0% | 30.9% | 2.7 s | $0.00000 |

- **Errores marcados para revisión:** de los campos que quedaron mal, cuántos tienen `needs_review`. Un error sin marcar llega a la FEA sin que nadie lo mire.
- **Formularios sin errores ocultos:** todos sus errores (si tiene) están marcados.
- **Campos correctos marcados:** revisiones de más; cuestan tiempo, no exactitud.

## Advertencias de cruce entre documentos

El generador inyecta inconsistencias a propósito (domicilio de la INE distinto, comprobante antiguo, errata en un apellido, nacido en el extranjero, RFC distinto de la CURP por reglas del SAT). Una advertencia de cruce en una persona sin inconsistencias es una falsa alarma.

| Extractor de imagen | Inconsistencias detectadas | Personas sin inconsistencias con alguna falsa alarma | Falsas alarmas más comunes |
|---|---:|---:|---|
| A: OCR + reglas | 100.0% (8 de 8) | 11.9% (8 de 67) | RFC_NO_COINCIDE_CON_CURP (3), DOMICILIO_NO_COINCIDE (2), CURP_DATOS_NO_COINCIDEN (2) |
| B: OCR + Nova Pro | 100.0% (8 de 8) | 34.3% (23 de 67) | CURP_DATOS_NO_COINCIDEN (19), NOMBRE_NO_COINCIDE (13), DOMICILIO_NO_COINCIDE (9) |
| C1: Qwen3 VL 235B A22B (imagen) | 100.0% (8 de 8) | 9.0% (6 de 67) | NOMBRE_NO_COINCIDE (3), CURP_DATOS_NO_COINCIDEN (3), DOMICILIO_NO_COINCIDE (2) |
| C2: Donut (local) | 100.0% (8 de 8) | 49.3% (33 de 67) | NOMBRE_NO_COINCIDE (21), DOMICILIO_NO_COINCIDE (21), CURP_DATOS_NO_COINCIDEN (16) |

## Exactitud por campo

| Campo | A: OCR + reglas | B: OCR + Nova Pro | C1: Qwen3 VL 235B A22B (imagen) | C2: Donut (local) |
|---|---:|---:|---:|---:|
| curp | 98.7% | 98.7% | 100.0% | 98.7% |
| rfc | 93.3% | 92.0% | 100.0% | 86.7% |
| nombre | 100.0% | 100.0% | 100.0% | 100.0% |
| apellido_paterno | 100.0% | 100.0% | 100.0% | 100.0% |
| apellido_materno | 100.0% | 100.0% | 100.0% | 97.3% |
| fecha_nacimiento | 98.7% | 98.7% | 100.0% | 100.0% |
| nacionalidad | 100.0% | 100.0% | 100.0% | 100.0% |
| calle | 98.7% | 98.7% | 100.0% | 90.7% |
| numero_exterior | 98.7% | 97.3% | 97.3% | 90.7% |
| numero_interior | 98.7% | 97.3% | 98.7% | 100.0% |
| colonia | 98.7% | 98.7% | 100.0% | 90.7% |
| ciudad | 100.0% | 96.0% | 100.0% | 93.3% |
| estado | 100.0% | 98.7% | 100.0% | 100.0% |
| codigo_postal | 100.0% | 98.7% | 100.0% | 97.3% |
