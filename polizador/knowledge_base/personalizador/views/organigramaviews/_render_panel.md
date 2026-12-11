---
symbol: _render_panel
kind: function
module: personalizador/views/organigramaviews.py
lines: 192-208
signature_hash: sha1:c4466d5b1bbbbba82f47dd3bcd344e3bcf2bd365
authored: false
---

# _render_panel

**Módulo:** `personalizador/views/organigramaviews.py` (líneas 192-208)

## Propósito

_(pendiente de autoría)_

## Firma

```python
def _render_panel(request, unidad, mensaje=None, cambio=False):
```

## Uso real

_(pendiente de autoría — candidatos detectados automáticamente:)_

- `personalizador/views/organigramaviews.py:263` — `return _render_panel(request, _unidad_o_404(nivel, pk))`
- `personalizador/views/organigramaviews.py:278` — `return _render_panel(request, unidad, "Datos guardados.", cambio=True)`
- `personalizador/views/organigramaviews.py:301` — `return _render_panel(request, nueva, f"Creada, dependiente de {padre}.", cambio=True)`
- `personalizador/views/organigramaviews.py:319` — `return _render_panel(request, unidad, f"Ahora depende de {form.cleaned_data['nuevo_padre']}.", cambio=True)`
- `personalizador/views/organigramaviews.py:340` — `return _render_panel(request, unidad, "Unidad dada de baja.", cambio=True)`

## Flujo de datos

_(pendiente de autoría)_

## Ver también

_(pendiente de autoría)_
