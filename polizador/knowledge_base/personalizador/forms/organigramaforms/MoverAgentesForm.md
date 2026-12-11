---
symbol: MoverAgentesForm
kind: class
module: personalizador/forms/organigramaforms.py
lines: 158-170
signature_hash: sha1:e1242ed8ffc220e48f279553c4dc8bd336209c84
authored: false
---

# MoverAgentesForm

**Módulo:** `personalizador/forms/organigramaforms.py` (líneas 158-170)

## Propósito

_(pendiente de autoría)_

## Firma

```python
class MoverAgentesForm(forms.Form):
```

## Uso real

_(pendiente de autoría — candidatos detectados automáticamente:)_

- `personalizador/views/organigramaviews.py:432` — `from personalizador.forms.organigramaforms import MoverAgentesForm`
- `personalizador/views/organigramaviews.py:439` — `form = MoverAgentesForm(request.POST, opciones=opciones)`
- `personalizador/views/organigramaviews.py:441` — `form = MoverAgentesForm(initial={"agentes": request.GET.getlist("agentes")}, opciones=opciones)`

## Flujo de datos

_(pendiente de autoría)_

## Ver también

_(pendiente de autoría)_
