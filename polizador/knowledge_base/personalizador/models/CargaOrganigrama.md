---
symbol: CargaOrganigrama
kind: class
module: personalizador/models.py
lines: 873-910
signature_hash: sha1:ead110ed86db0e2a906f5654b86983c19a58f4d2
authored: false
---

# CargaOrganigrama

**Módulo:** `personalizador/models.py` (líneas 873-910)

## Propósito

_(pendiente de autoría)_

## Firma

```python
class CargaOrganigrama(models.Model):
```

## Uso real

_(pendiente de autoría — candidatos detectados automáticamente:)_

- `personalizador/models.py:35` — `"personalizador.CargaOrganigrama", verbose_name="Carga por instrumento",`
- `personalizador/views/organigramaviews.py:202` — `from personalizador.models import CargaOrganigrama`
- `personalizador/views/organigramaviews.py:207` — `carga = CargaOrganigrama.objects.filter(pk=pk, carga_usuario=request.user, carga_fin__isnull=True).select_related(`
- `personalizador/views/organigramaviews.py:424` — `from personalizador.models import CargaOrganigrama`
- `personalizador/views/organigramaviews.py:447` — `"anteriores": CargaOrganigrama.objects.select_related("carga_resolucion", "carga_decreto", "carga_usuario")[:8],`

## Flujo de datos

_(pendiente de autoría)_

## Ver también

_(pendiente de autoría)_
