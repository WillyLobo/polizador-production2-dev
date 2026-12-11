from django.db import migrations
from django.utils import timezone

NIVELES = (
    ("Directorio", "directorio"),
    ("Gerencia", "gerencia"),
    ("Direccion", "direccion"),
    ("Departamento", "departamento"),
)


def importar(apps, schema_editor):
    """Una designacion (titular, importada) por cada autoridad ya cargada en una unidad.
    La fecha desde es la primera vez que el historial muestra a ese agente a cargo de la
    unidad; sin historial, la fecha de esta migracion."""
    Designacion = apps.get_model("personalizador", "DesignacionAutoridad")
    hoy = timezone.localdate()
    for modelo, nivel in NIVELES:
        Unidad = apps.get_model("personalizador", modelo)
        Historial = apps.get_model("personalizador", f"Historical{modelo}")
        campo = f"{nivel}_autoridad_a_cargo_fk_id"
        for unidad in Unidad.objects.filter(**{f"{campo}__isnull": False}):
            agente_id = getattr(unidad, campo)
            primera = (
                Historial.objects.filter(id=unidad.pk, **{campo: agente_id})
                .order_by("history_date").values_list("history_date", flat=True).first()
            )
            Designacion.objects.create(**{
                f"designacion_{nivel}_id": unidad.pk,
                "designacion_agente_id": agente_id,
                "designacion_caracter": "TIT",
                "designacion_desde": timezone.localdate(primera) if primera else hoy,
                "designacion_importada": True,
            })


def borrar_importadas(apps, schema_editor):
    apps.get_model("personalizador", "DesignacionAutoridad").objects.filter(designacion_importada=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("personalizador", "0042_designacion_autoridad"),
    ]

    operations = [
        migrations.RunPython(importar, borrar_importadas),
    ]
