"""Re-fecha los totales sinteticos de Licencia Anual (Art. 7) importados de
control_licencias.xlsx: estaban al 1/1/<N> con licenciapermiso_periodo <N>, pero
LicenciaPermiso.clean() ahora resuelve una Anual al periodo ya abierto a su
fecha_desde (personalizador.licencias.periodo_para_fecha), y el 1/1/<N> cae en el
periodo <N - 1>. Se mueven a la apertura de su periodo (15/12/<N>) para que una
re-validacion (edicion desde el formulario, re-correr el import) los deje en el
mismo periodo en que ya estan. Solo toca los registros importados (prefijo de
licenciapermiso_motivo) fechados el 1/1 del año de su periodo."""
from datetime import date

from django.db import migrations

PREFIJO = "[Importado control_licencias.xlsx]"


def _sinteticas(apps):
    LicenciaPermiso = apps.get_model("personalizador", "LicenciaPermiso")
    return LicenciaPermiso.objects.filter(
        licenciapermiso_tipo__tipolicenciapermiso_categoria="LOR",
        licenciapermiso_tipo__tipolicenciapermiso_nombre="Anual",
        licenciapermiso_motivo__startswith=PREFIJO,
        licenciapermiso_periodo__isnull=False,
    ).select_related("licenciapermiso_periodo")


def refechar(apps, schema_editor):
    for licencia in _sinteticas(apps):
        periodo = licencia.licenciapermiso_periodo
        anio = periodo.periodolicencia_anio
        if licencia.licenciapermiso_fecha_desde != date(anio, 1, 1):
            continue
        apertura = periodo.periodolicencia_apertura or date(anio, 12, 15)
        if licencia.licenciapermiso_fecha_otorgamiento == licencia.licenciapermiso_fecha_desde:
            licencia.licenciapermiso_fecha_otorgamiento = apertura
        licencia.licenciapermiso_fecha_desde = apertura
        licencia.save(update_fields=["licenciapermiso_fecha_desde", "licenciapermiso_fecha_otorgamiento"])


def revertir(apps, schema_editor):
    for licencia in _sinteticas(apps):
        periodo = licencia.licenciapermiso_periodo
        anio = periodo.periodolicencia_anio
        apertura = periodo.periodolicencia_apertura or date(anio, 12, 15)
        if licencia.licenciapermiso_fecha_desde != apertura:
            continue
        if licencia.licenciapermiso_fecha_otorgamiento == apertura:
            licencia.licenciapermiso_fecha_otorgamiento = date(anio, 1, 1)
        licencia.licenciapermiso_fecha_desde = date(anio, 1, 1)
        licencia.save(update_fields=["licenciapermiso_fecha_desde", "licenciapermiso_fecha_otorgamiento"])


class Migration(migrations.Migration):

    dependencies = [
        ("personalizador", "0036_remove_agente_instrumentos_fk"),
    ]

    operations = [
        migrations.RunPython(refechar, revertir),
    ]
