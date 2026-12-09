**Document generation** (resoluciones de viáticos) uses **python-docx**, not docxtpl. `docx_builder.build_resolucion_docx` builds the body paragraph by paragraph (VISTO / CONSIDERANDO / RESUELVE / Artículos 1º–5º, with the dotted-leader tab stops for Artículo 2º) on top of the base `.docx` currently in effect (`EncabezadoDocumento.vigente()`). That base `.docx` provides the header, footer, section and margins, and has an empty body. Users upload it from "Actualizar Encabezado", and `docx_header.tiene_encabezado_valido` validates it.

- **Flows:** the three flows each have a `_calcular_texto_*` function that computes the default text from the data, and a `_generar_*_docx` function. They live in `views/solicitudviews.py`, `views/solicitud_exteriorviews.py` and `views/incorporacionviews.py`.
- **Fixed boilerplate:** the fixed text and list helpers (`ARTICULO_TRES`… `CONSIDERANDOS_FIJOS_FINALES`, `generate_*_list`) are in `docx_texto.py`.
- **Editable text:** before generating, the user can edit the considerandos, Artículo 1º and the Artículo 2º rows. The edit view is `views/textoactuacionviews.revisar_texto_actuacion`, shared by all three flows.
  - The edited text is stored as JSON in `solicitud_texto_actuacion` / `incorporacion_texto_actuacion`.
  - `signals.py` clears it (sets it to `None`) when the underlying data changes: data fields, localidades or comisionados.
- **Output:** the result is downloaded as `{actuacion}.docx` (no PDF).
  - Signing happens outside the system.
  - The signed PDF comes back as an `InstrumentosLegalesResoluciones` record, uploaded by hand or imported by `sync_resoluciones_sgt`.
  - That record is then linked through `solicitud_resolucion` / `incorporacion_resolucion`.
- **Reuse outside secretariador:** `personalizador/resolucion_licencia.py` reuses the `docx_builder` formatting helpers and `EncabezadoDocumento` for the Resolución de Presidencia of licencias.
- **Leftovers from the docxtpl era:**
  - `secretariador/media/*.docx` (`solicitud_template.docx`, `solicitud_exterior.docx`, `solicitud_incorporacion.docx`) are now only test fixtures (`tests.py`). Production code does not use them.
  - The `docx_header.py` docstrings still mention docxtpl tags. The header-transplant helpers (`inject_header`) are kept and tested, but resolution generation no longer uses them.
  - `docxtpl` is still in `requirements.txt`.
