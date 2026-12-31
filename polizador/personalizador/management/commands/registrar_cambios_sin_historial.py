from datetime import datetime, time, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from personalizador.models import Agente

# Campos que usa el organigrama a una fecha para ubicar a cada agente.
CAMPOS = ("activo", "oficina_id", "cargo_interno_id", "retirado", "jubilado", "fallecido")
MOTIVO = "Cambio hecho sin historial (registrado después)"


class Command(BaseCommand):
    help = (
        "Agrega al historial de cada agente el estado actual cuando no coincide con su último "
        "registro: cambios hechos con .update() (ej. las bajas de importar_informe_ipduv antes "
        "de que se registraran), que el organigrama a una fecha no ve. Como no se sabe cuándo "
        "ocurrieron, por defecto se fechan justo después del último registro del agente (lo "
        "más temprano posible); con --fecha se usa ese día."
    )

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Solo informa, no guarda nada.")
        parser.add_argument("--fecha", help="Fecha (AAAA-MM-DD) a la que registrar los cambios.")

    def handle(self, *args, dry_run=False, fecha=None, **options):
        if fecha:
            try:
                momento_fijo = timezone.make_aware(datetime.combine(datetime.strptime(fecha, "%Y-%m-%d").date(), time(12)))
            except ValueError:
                raise CommandError("--fecha tiene que ser AAAA-MM-DD.")
        historico = Agente.agente_history.model
        ultimos = {}
        for registro in historico.objects.order_by("id", "-history_date", "-history_id").distinct("id"):
            ultimos[registro.id] = registro

        corregidos = 0
        with transaction.atomic():
            for agente in Agente.objects.filter(pk__in=ultimos):
                ultimo = ultimos[agente.pk]
                distintos = [c for c in CAMPOS if getattr(agente, c) != getattr(ultimo, c)]
                if not distintos:
                    continue
                corregidos += 1
                if options.get("verbosity", 1) >= 2:
                    self.stdout.write(f"{agente}: " + ", ".join(
                        f"{c} {getattr(ultimo, c)} -> {getattr(agente, c)}" for c in distintos
                    ))
                if not dry_run:
                    agente._history_date = momento_fijo if fecha else ultimo.history_date + timedelta(seconds=1)
                    agente._change_reason = MOTIVO
                    agente.save(update_fields=list({c.removesuffix("_id") for c in distintos}))
            if dry_run:
                transaction.set_rollback(True)

        accion = "Se registrarían" if dry_run else "Se registraron"
        self.stdout.write(self.style.SUCCESS(f"{accion} {corregidos} agente(s) con cambios fuera del historial."))
