---
symbol: _render_accion
kind: function
module: personalizador/views/organigramaviews.py
lines: 220-226
signature_hash: sha1:a3a0df4a51978a574302e03ff9536baf8703787e
authored: false
---

# _render_accion

**Módulo:** `personalizador/views/organigramaviews.py` (líneas 220-226)

## Propósito

_(pendiente de autoría)_

## Firma

```python
def _render_accion(request, unidad, titulo, plantilla, contexto):
```

## Uso real

_(pendiente de autoría — candidatos detectados automáticamente:)_

- `personalizador/views/organigramaviews.py:279` — `return _render_accion(request, unidad, "Editar datos", "organigrama/_form_campos.html", {"form": form, "accion": "editar"})`
- `personalizador/views/organigramaviews.py:302` — `return _render_accion(request, padre, "Agregar dependiente", "organigrama/_form_campos.html", {"form": form, "accion": "agregar"})`
- `personalizador/views/organigramaviews.py:320` — `return _render_accion(request, unidad, "Cambiar dependencia", "organigrama/_form_mover.html", {`
- `personalizador/views/organigramaviews.py:341` — `return _render_accion(request, unidad, "Dar de baja", "organigrama/_form_baja.html", {`
- `personalizador/views/organigramaviews.py:361` — `return _render_accion(request, unidad, "Reactivar", "organigrama/_form_campos.html", {"form": form, "accion": "reactivar"})`

## Flujo de datos

_(pendiente de autoría)_

## Ver también

_(pendiente de autoría)_
