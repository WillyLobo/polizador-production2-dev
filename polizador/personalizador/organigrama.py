"""Cambios de estructura del organigrama que afectan a varios registros a la vez.

Una reestructuracion (fusion, cierre o traspaso de una oficina) se hace aca en una sola
transaccion, en vez de a mano desde el admin: se mueven los agentes activos a la oficina
de destino, se da de baja la oficina de origen (dejando registrada su sucesora) y,
opcionalmente, la unidad del organigrama que queda vacia. Cada agente movido queda en
su historial con el motivo (ej. el instrumento legal que dispuso el cambio)."""
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from personalizador.models import Agente, Oficina


@dataclass
class ResultadoReestructuracion:
    agentes_movidos: list = field(default_factory=list)
    designaciones_movidas: list = field(default_factory=list)
    oficinas_dadas_de_baja: list = field(default_factory=list)
    unidades_dadas_de_baja: list = field(default_factory=list)
    # [(unidad, [motivos])]: unidades que quedaron activas porque todavia tienen dependencias
    unidades_que_siguen_activas: list = field(default_factory=list)


def agentes_afectados(origenes):
    """Agentes activos cuya oficina habitual o designacion temporal esta en `origenes`."""
    return (
        Agente.objects.filter(activo=True)
        .filter(Q(oficina__in=origenes) | Q(cargo_interno__in=origenes))
        .select_related("oficina", "cargo_interno")
        .order_by("agente_apellidos", "agente_nombres")
    )


@transaction.atomic
def reestructurar_oficinas(origenes, destino, *, motivo, fecha, dar_de_baja_unidades=True):
    """Mueve a `destino` los agentes activos de las oficinas `origenes` y las da de baja.

    - oficina habitual en un origen -> pasa a `destino`.
    - designacion temporal (cargo_interno) en un origen -> pasa a `destino`, salvo que
      `destino` sea ya su oficina habitual: ahi la designacion deja de tener sentido y se borra.
    - los agentes inactivos (jubilados, retirados...) conservan la oficina que tenian.
    - con `dar_de_baja_unidades`, tambien se da de baja la unidad (Departamento, Direccion...)
      de cada origen si no le quedan dependencias activas; si no, se informa por que no.
    """
    origenes = list(origenes)
    if not origenes:
        raise ValidationError("Elija al menos una oficina de origen.")
    if not destino.activo:
        raise ValidationError(f"La oficina de destino '{destino}' está dada de baja.")
    if any(o.pk == destino.pk for o in origenes):
        raise ValidationError("La oficina de destino no puede ser también una de origen.")
    inactivas = [o for o in origenes if not o.activo]
    if inactivas:
        raise ValidationError(f"Ya están dadas de baja: {', '.join(map(str, inactivas))}.")

    resultado = ResultadoReestructuracion()
    ids_origen = {o.pk for o in origenes}

    for agente in agentes_afectados(origenes):
        campos = []
        if agente.oficina_id in ids_origen:
            agente.oficina = destino
            campos.append("oficina")
            resultado.agentes_movidos.append(agente)
        if agente.cargo_interno_id in ids_origen:
            agente.cargo_interno = None if agente.oficina_id == destino.pk else destino
            campos.append("cargo_interno")
            resultado.designaciones_movidas.append(agente)
        agente._change_reason = motivo
        agente.save(update_fields=campos)

    for oficina in origenes:
        oficina.activo = False
        oficina.fecha_baja = fecha
        oficina.sucesora = destino
        oficina._change_reason = motivo
        oficina.save()
        resultado.oficinas_dadas_de_baja.append(oficina)

    if dar_de_baja_unidades:
        vistas = set()
        for oficina in origenes:
            unidad = oficina.nodo
            if unidad is None or (type(unidad), unidad.pk) in vistas:
                continue
            vistas.add((type(unidad), unidad.pk))
            unidad.refresh_from_db()
            if not unidad.activo or unidad == destino.nodo:
                continue
            bloqueos = unidad.bloqueos_baja()
            if bloqueos:
                resultado.unidades_que_siguen_activas.append((unidad, bloqueos))
                continue
            unidad.activo = False
            unidad.fecha_baja = fecha
            unidad._change_reason = motivo
            unidad.save()
            resultado.unidades_dadas_de_baja.append(unidad)

    return resultado
