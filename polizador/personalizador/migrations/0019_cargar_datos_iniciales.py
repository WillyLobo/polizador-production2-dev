from django.core.management import call_command
from django.db import migrations


def cargar_datos_iniciales(apps, schema_editor):
    call_command("fill_fields")
    # Aca tambien se corria crear_oficinas, que usa los modelos actuales (no los historicos
    # de la migracion) y por eso falla en una base nueva en cuanto Directorio/Oficina suman
    # columnas (ej. 0041: activo, fecha_baja). En una base nueva el organigrama todavia esta
    # vacio en este punto, asi que no creaba nada; en las existentes ya se aplico. Para crear
    # las oficinas de un organigrama recien cargado: manage.py crear_oficinas.


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("personalizador", "0018_alter_agente_cargo_interno_and_more"),
    ]

    operations = [
        migrations.RunPython(cargar_datos_iniciales, noop),
    ]
