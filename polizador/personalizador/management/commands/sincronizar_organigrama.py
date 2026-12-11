from django.core.management.base import BaseCommand
from django.db import transaction

from personalizador.models import Departamento, Oficina


class Command(BaseCommand):
    help = (
        "Corrige los niveles copiados del organigrama que quedaron desactualizados: la Gerencia "
        "guardada en cada Departamento y los niveles cargo_* de cada Oficina, derivandolos de su "
        "nivel mas especifico. Desde que los modelos sincronizan solos al guardarse, esto solo "
        "hace falta una vez, para los datos cargados antes."
    )

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Solo informa, no guarda nada.")

    def handle(self, *args, dry_run=False, **options):
        with transaction.atomic():
            departamentos = 0
            for departamento in Departamento.objects.filter(departamento_direccion__isnull=False).select_related(
                "departamento_direccion", "departamento_gerencia",
            ):
                esperada_id = departamento.departamento_direccion.direccion_gerencia_id
                if departamento.departamento_gerencia_id != esperada_id:
                    departamentos += 1
                    self.stdout.write(
                        f"Departamento '{departamento}': gerencia {departamento.departamento_gerencia} -> "
                        f"{departamento.departamento_direccion.direccion_gerencia}"
                    )
                    if not dry_run:
                        departamento._change_reason = "Sincronización de jerarquía del organigrama"
                        departamento.save()

            oficinas = 0
            for oficina in Oficina.objects.all():
                esperada = oficina.jerarquia_esperada()
                cambios = [
                    f"{nivel}: {getattr(oficina, f'cargo_{nivel}')} -> {unidad}"
                    for nivel, unidad in esperada.items()
                    if getattr(oficina, f"cargo_{nivel}_id") != (unidad.pk if unidad else None)
                ]
                if cambios:
                    oficinas += 1
                    self.stdout.write(f"Oficina {oficina.pk} '{oficina}': {'; '.join(cambios)}")
                    if not dry_run:
                        oficina.sincronizar_jerarquia()

            if dry_run:
                transaction.set_rollback(True)

        accion = "a corregir" if dry_run else "corregidos"
        self.stdout.write(self.style.SUCCESS(f"Departamentos {accion}: {departamentos}. Oficinas {accion}: {oficinas}."))
