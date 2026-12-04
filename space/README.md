---
title: Extracción de documentos mexicanos
emoji: 📄
colorFrom: green
colorTo: gray
sdk: docker
app_port: 7860
license: mit
short_description: Prellena un formulario de alta desde CURP, INE, CSF y comprobante
---

# Extracción de documentos oficiales mexicanos (demo)

**No subas documentos reales. Demo con datos sintéticos.**

Sube CURP, INE, constancia de situación fiscal y comprobante de domicilio, y el sistema prellena el formulario de alta: dice de qué documento salió cada dato y resalta lo que hay que revisar.

- Escaneos y fotos se leen con OCR (Tesseract) + reglas, en CPU. Los PDFs digitales se leen por su capa de texto.
- Trae 6 personas ficticias precargadas.
- No guarda los PDFs subidos ni los datos extraídos.
- El domicilio no se valida contra el catálogo de SEPOMEX, porque su licencia no permite redistribuirlo.

Código, resultados y limitaciones: [github.com/LeonelNV/extraccion-documentos-mx](https://github.com/LeonelNV/extraccion-documentos-mx).
