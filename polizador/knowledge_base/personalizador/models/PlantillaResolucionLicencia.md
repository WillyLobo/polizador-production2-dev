---
symbol: PlantillaResolucionLicencia
kind: class
module: personalizador/models.py
lines: 1195-1234
signature_hash: sha1:526a039f038d8f25d8984deaa75cd8db77b99043
authored: false
---

# PlantillaResolucionLicencia

**Módulo:** `personalizador/models.py` (líneas 1195-1234)

## Propósito

_(pendiente de autoría)_

## Firma

```python
class PlantillaResolucionLicencia(models.Model):
```

## Uso real

_(pendiente de autoría — candidatos detectados automáticamente:)_

- `personalizador/views/licenciapermisoviews.py:10` — `from personalizador.models import LicenciaPermiso, Agente, CorteLicencia, PlantillaResolucionLicencia`
- `personalizador/views/licenciapermisoviews.py:170` — `tiene_plantilla = PlantillaResolucionLicencia.objects.filter(plantilla_tipo_id=licencia.licenciapermiso_tipo_id).exists()`
- `personalizador/views/plantillaresolucionlicenciaviews.py:8` — `from personalizador.models import PlantillaResolucionLicencia, TipoLicenciaPermiso`
- `personalizador/views/plantillaresolucionlicenciaviews.py:30` — `model = PlantillaResolucionLicencia`
- `personalizador/views/plantillaresolucionlicenciaviews.py:48` — `model = PlantillaResolucionLicencia`

## Flujo de datos

_(pendiente de autoría)_

## Ver también

_(pendiente de autoría)_
