"""Cambios de estructura del organigrama que afectan a varios registros a la vez.

Una reestructuracion (fusion, cierre o traspaso de una oficina) se hace aca en una sola
transaccion, en vez de a mano desde el admin: se mueven los agentes activos a la oficina
de destino, se da de baja la oficina de origen (dejando registrada su sucesora) y,
opcionalmente, la unidad del organigrama que queda vacia. Cada agente movido queda en
su historial con el motivo (ej. el instrumento legal que dispuso el cambio)."""
from dataclasses import dataclass, field
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q

from personalizador.models import (
    Agente, Departamento, DesignacionAutoridad, Direccion, Directorio, Gerencia, NIVELES_ORGANIGRAMA, Oficina,
)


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


def texto_autoridad(agente):
    """Formato del texto *_autoridad_a_cargo: "Apellido, Nombres"."""
    return f"{agente.agente_apellidos}, {agente.agente_nombres}"


def _quitar_designacion_temporal(agente, oficina, motivo):
    if oficina is not None and agente.cargo_interno_id == oficina.pk:
        agente.cargo_interno = None
        agente._change_reason = motivo
        agente.save(update_fields=["cargo_interno"])


def validar_designacion(unidad, agente, *, desde, resolucion=None, decreto=None):
    """Chequeos previos de designar_autoridad, separados para que un formulario pueda
    mostrarlos como errores de validacion."""
    if unidad is None:
        raise ValidationError("Elija la unidad.")
    if not unidad.activo:
        raise ValidationError(f"{unidad._meta.verbose_name} '{unidad}' está dada de baja.")
    if not agente.activo:
        raise ValidationError(f"El agente {agente} no está activo.")
    if resolucion is not None and decreto is not None:
        raise ValidationError("Indique una resolución o un decreto, no ambos.")
    vigente = unidad.designacion_vigente()
    if vigente is not None and desde <= vigente.designacion_desde:
        raise ValidationError(
            f"La designación vigente ({vigente.designacion_agente}) es desde "
            f"{vigente.designacion_desde:%d/%m/%Y}: la nueva tiene que ser posterior."
        )


@transaction.atomic
def designar_autoridad(unidad, agente, *, caracter, desde, resolucion=None, decreto=None, observaciones=""):
    """Designa a `agente` a cargo de `unidad` desde `desde` y devuelve la designacion.

    - cierra la designacion vigente de la unidad el dia anterior a `desde`; si era un
      interino/a cargo con designacion temporal en la unidad, se la quita.
    - si el designado es interino o "a cargo" y su oficina habitual no es la de la unidad,
      le carga la designacion temporal (cargo_interno) en la oficina de la unidad.
    - copia el agente vigente (y su nombre) en *_autoridad_a_cargo_fk / *_autoridad_a_cargo
      de la unidad, que es lo que leen las firmas de certificados y resoluciones.
    """
    validar_designacion(unidad, agente, desde=desde, resolucion=resolucion, decreto=decreto)
    nivel = unidad.NIVEL
    motivo = f"Designación a cargo de {unidad}"
    oficina = unidad.oficina_principal()
    anterior = unidad.designacion_vigente()
    if anterior is not None:
        anterior.designacion_hasta = desde - timedelta(days=1)
        anterior._change_reason = motivo
        anterior.save()
        if anterior.designacion_caracter != DesignacionAutoridad.CARACTER_TITULAR and anterior.designacion_agente_id != agente.pk:
            _quitar_designacion_temporal(anterior.designacion_agente, oficina, motivo)

    designacion = DesignacionAutoridad(
        **{f"designacion_{nivel}": unidad},
        designacion_agente=agente, designacion_caracter=caracter, designacion_desde=desde,
        designacion_resolucion=resolucion, designacion_decreto=decreto,
        designacion_observaciones=observaciones,
    )
    designacion.full_clean()
    designacion._change_reason = motivo
    designacion.save()

    if caracter != DesignacionAutoridad.CARACTER_TITULAR and oficina is not None and agente.oficina_id != oficina.pk:
        agente.cargo_interno = oficina
        agente._change_reason = motivo
        agente.save(update_fields=["cargo_interno"])
    elif caracter == DesignacionAutoridad.CARACTER_TITULAR:
        _quitar_designacion_temporal(agente, oficina, motivo)

    setattr(unidad, f"{nivel}_autoridad_a_cargo_fk", agente)
    setattr(unidad, f"{nivel}_autoridad_a_cargo", texto_autoridad(agente))
    unidad._change_reason = motivo
    unidad.save()
    return designacion


# --- Lectura del organigrama (vista de edicion) ---

MODELOS_POR_NIVEL = {
    "directorio": Directorio,
    "gerencia": Gerencia,
    "direccion": Direccion,
    "departamento": Departamento,
}

NOMBRES_NIVEL = {
    "directorio": "Directorio",
    "gerencia": "Gerencia",
    "direccion": "Dirección",
    "departamento": "Departamento",
}


@dataclass
class NodoOrganigrama:
    unidad: object
    nivel: str
    hijos: list = field(default_factory=list)
    agentes: int = 0        # agentes activos con oficina habitual en la unidad
    agentes_total: int = 0  # idem, sumando todas sus dependientes
    oficinas: int = 0       # oficinas activas propias: mas de una es un duplicado a corregir

    @property
    def clave(self):
        return f"{self.nivel}-{self.unidad.pk}"

    @property
    def nombre_nivel(self):
        return NOMBRES_NIVEL[self.nivel]

    @property
    def cuof(self):
        return getattr(self.unidad, f"{self.nivel}_cuof")

    @property
    def ungi(self):
        return getattr(self.unidad, f"{self.nivel}_ungi")

    @property
    def autoridad(self):
        return getattr(self.unidad, f"{self.nivel}_autoridad_a_cargo_fk")


def _clave_padre(nivel, unidad):
    """(nivel, pk) de la unidad de la que depende, leyendo solo los *_id (sin consultas)."""
    candidatos = {
        "directorio": [],
        "gerencia": [("directorio", unidad.gerencia_directorio_id if nivel == "gerencia" else None)],
        "direccion": [
            ("gerencia", getattr(unidad, "direccion_gerencia_id", None)),
            ("directorio", getattr(unidad, "direccion_directorio_id", None)),
        ],
        "departamento": [
            ("direccion", getattr(unidad, "departamento_direccion_id", None)),
            ("gerencia", getattr(unidad, "departamento_gerencia_id", None)),
            ("directorio", getattr(unidad, "departamento_directorio_id", None)),
        ],
    }[nivel]
    return next(((n, pk) for n, pk in candidatos if pk), None)


def _clave_de_oficina(fila):
    """(nivel, pk) del nodo mas especifico de una Oficina (fila de .values())."""
    for nivel in reversed(NIVELES_ORGANIGRAMA):
        if fila[f"cargo_{nivel}_id"]:
            return (nivel, fila[f"cargo_{nivel}_id"])
    return None


def arbol_organigrama(incluir_bajas=False):
    """Directorios (raices) con sus dependientes anidados, la autoridad a cargo y la
    cantidad de agentes activos de cada unidad. Una cantidad fija de consultas."""
    nodos = {}
    for nivel, modelo in MODELOS_POR_NIVEL.items():
        queryset = modelo.objects.select_related(f"{nivel}_autoridad_a_cargo_fk")
        if not incluir_bajas:
            queryset = queryset.filter(activo=True)
        for unidad in queryset:
            nodos[(nivel, unidad.pk)] = NodoOrganigrama(unidad=unidad, nivel=nivel)

    oficina_a_nodo = {}
    for fila in Oficina.objects.values("id", "activo", *(f"cargo_{n}_id" for n in NIVELES_ORGANIGRAMA)):
        clave = _clave_de_oficina(fila)
        if clave in nodos:
            oficina_a_nodo[fila["id"]] = nodos[clave]
            if fila["activo"]:
                nodos[clave].oficinas += 1

    for fila in Agente.objects.filter(activo=True, oficina__isnull=False).values("oficina_id").annotate(n=Count("id")):
        nodo = oficina_a_nodo.get(fila["oficina_id"])
        if nodo is not None:
            nodo.agentes += fila["n"]

    raices = []
    for (nivel, _pk), nodo in nodos.items():
        padre = nodos.get(_clave_padre(nivel, nodo.unidad))
        (padre.hijos if padre else raices).append(nodo)

    orden_nivel = {nivel: i for i, nivel in enumerate(NIVELES_ORGANIGRAMA)}

    def ordenar_y_sumar(lista):
        lista.sort(key=lambda n: (orden_nivel[n.nivel], str(n.unidad).lower()))
        for nodo in lista:
            ordenar_y_sumar(nodo.hijos)
            nodo.agentes_total = nodo.agentes + sum(h.agentes_total for h in nodo.hijos)

    ordenar_y_sumar(raices)
    return raices


def ficha_unidad(nivel, pk):
    """Todo lo que muestra el panel de una unidad. Levanta LookupError si no existe."""
    modelo = MODELOS_POR_NIVEL.get(nivel)
    if modelo is None:
        raise LookupError(nivel)
    unidad = modelo.objects.filter(pk=pk).first()
    if unidad is None:
        raise LookupError(pk)

    oficinas = list(unidad.oficinas_propias().order_by("pk"))
    relacionadas = ("oficina", "categoria", "denominacion_cargo")
    dependientes = []
    for queryset in unidad.dependientes_directos():
        hijo_nivel = queryset.model.NIVEL
        for hijo in queryset.order_by(f"{hijo_nivel}_nombre"):
            dependientes.append(NodoOrganigrama(unidad=hijo, nivel=hijo_nivel))
    padre = unidad.unidad_padre()
    return {
        "unidad": unidad,
        "nivel": nivel,
        "nombre_nivel": NOMBRES_NIVEL[nivel],
        "cuof": getattr(unidad, f"{nivel}_cuof"),
        "ungi": getattr(unidad, f"{nivel}_ungi"),
        "responsabilidad_primaria": getattr(unidad, f"{nivel}_responsabilidadprimaria", None),
        "padre": NodoOrganigrama(unidad=padre, nivel=padre.NIVEL) if padre else None,
        "dependientes": dependientes,
        "designaciones": list(unidad.designaciones().select_related(
            "designacion_agente", "designacion_resolucion", "designacion_decreto",
        )),
        "oficinas_activas": [o for o in oficinas if o.activo],
        "agentes": list(
            Agente.objects.filter(activo=True, oficina__in=oficinas).select_related(*relacionadas)
            .order_by("agente_apellidos", "agente_nombres")
        ),
        "designados_temporales": list(
            Agente.objects.filter(activo=True, cargo_interno__in=oficinas).select_related(*relacionadas)
            .order_by("agente_apellidos", "agente_nombres")
        ),
    }


# --- Cambios de estructura desde la vista de edicion ---

# Campos con los que cada nivel apunta a la unidad de la que depende.
CAMPOS_PADRE = {
    "directorio": [],
    "gerencia": ["gerencia_directorio"],
    "direccion": ["direccion_directorio", "direccion_gerencia"],
    "departamento": ["departamento_directorio", "departamento_gerencia", "departamento_direccion"],
}


def niveles_superiores(nivel):
    return NIVELES_ORGANIGRAMA[:NIVELES_ORGANIGRAMA.index(nivel)]


def niveles_inferiores(nivel):
    return NIVELES_ORGANIGRAMA[NIVELES_ORGANIGRAMA.index(nivel) + 1:]


def _mensajes(error):
    return ValidationError([m for m in error.messages])


def crear_dependiente(padre, nivel, *, nombre, cuof, ungi=""):
    """Crea una unidad de `nivel` que depende de `padre` (con su Oficina)."""
    if nivel not in niveles_inferiores(padre.NIVEL):
        raise ValidationError(f"Un/a {NOMBRES_NIVEL[nivel]} no puede depender de un/a {NOMBRES_NIVEL[padre.NIVEL]}.")
    if not padre.activo:
        raise ValidationError(f"'{padre}' está dada de baja.")
    unidad = MODELOS_POR_NIVEL[nivel](**{
        f"{nivel}_nombre": nombre,
        f"{nivel}_cuof": cuof,
        f"{nivel}_ungi": ungi or None,
        f"{nivel}_{padre.NIVEL}": padre,
    })
    try:
        unidad.full_clean()
    except ValidationError as e:
        raise _mensajes(e)
    unidad._change_reason = f"Creada como dependiente de {padre}"
    unidad.save()
    return unidad


def padres_posibles(unidad):
    """{nivel: [unidades activas]} de las que `unidad` podria pasar a depender."""
    actual = unidad.unidad_padre()
    opciones = {}
    for nivel in niveles_superiores(unidad.NIVEL):
        queryset = MODELOS_POR_NIVEL[nivel].objects.filter(activo=True).order_by(f"{nivel}_nombre")
        if actual is not None and actual.NIVEL == nivel:
            queryset = queryset.exclude(pk=actual.pk)
        opciones[nivel] = list(queryset)
    return opciones


def impacto_de_mover(unidad):
    """Cuantas oficinas (y agentes activos en ellas) cuelgan de `unidad`: todas cambian
    de dependencia junto con ella."""
    oficinas = Oficina.objects.filter(**{f"cargo_{unidad.NIVEL}": unidad})
    agentes = Agente.objects.filter(activo=True, oficina__in=oficinas).count()
    return {"oficinas": oficinas.count(), "agentes": agentes}


@transaction.atomic
def mover_unidad(unidad, nuevo_padre, *, motivo=""):
    """Hace que `unidad` dependa de `nuevo_padre`. Las Oficinas y Departamentos que
    cuelgan de ella se actualizan solos (UnidadOrganica.sincronizar_dependientes)."""
    nivel = unidad.NIVEL
    if nuevo_padre.NIVEL not in niveles_superiores(nivel):
        raise ValidationError(f"Un/a {NOMBRES_NIVEL[nivel]} no puede depender de un/a {NOMBRES_NIVEL[nuevo_padre.NIVEL]}.")
    if not nuevo_padre.activo:
        raise ValidationError(f"'{nuevo_padre}' está dada de baja.")
    actual = unidad.unidad_padre()
    if actual is not None and actual.NIVEL == nuevo_padre.NIVEL and actual.pk == nuevo_padre.pk:
        raise ValidationError(f"'{unidad}' ya depende de '{nuevo_padre}'.")
    for campo in CAMPOS_PADRE[nivel]:
        setattr(unidad, campo, None)
    setattr(unidad, f"{nivel}_{nuevo_padre.NIVEL}", nuevo_padre)
    try:
        unidad.clean()
    except ValidationError as e:
        raise _mensajes(e)
    unidad._change_reason = motivo or f"Pasa a depender de {nuevo_padre}"
    unidad.save()
    return unidad


def cerrar_designacion_vigente(unidad, *, fecha, motivo):
    """Cierra la designacion vigente de la unidad en `fecha` (al darla de baja) y, si era
    un interino o "a cargo", le quita la designacion temporal en la unidad."""
    vigente = unidad.designacion_vigente()
    if vigente is None:
        return None
    vigente.designacion_hasta = max(fecha, vigente.designacion_desde)
    vigente._change_reason = motivo
    vigente.save()
    if vigente.designacion_caracter != DesignacionAutoridad.CARACTER_TITULAR:
        _quitar_designacion_temporal(vigente.designacion_agente, unidad.oficina_principal(), motivo)
    return vigente


@transaction.atomic
def dar_de_baja(unidad, *, fecha, motivo=""):
    """Da de baja la unidad (y su Oficina). Falla si todavia tiene agentes activos o
    dependientes activos."""
    if not unidad.activo:
        raise ValidationError(f"'{unidad}' ya está dada de baja.")
    motivo = motivo or "Baja de la unidad"
    # Primero se cierra la designacion vigente: si es un interino, su designacion temporal
    # en la unidad (que bloquearia la baja) se va con ella. Si la baja falla, la
    # transaccion deshace el cierre.
    cerrar_designacion_vigente(unidad, fecha=fecha, motivo=motivo)
    unidad.activo = False
    unidad.fecha_baja = fecha
    try:
        unidad.clean()
    except ValidationError as e:
        raise _mensajes(e)
    unidad._change_reason = motivo
    unidad.save()
    return unidad


@transaction.atomic
def reactivar(unidad, *, motivo=""):
    """Reactiva la unidad y su Oficina (si la unidad de la que depende esta activa)."""
    if unidad.activo:
        raise ValidationError(f"'{unidad}' ya está activa.")
    unidad.activo = True
    try:
        unidad.clean()
    except ValidationError as e:
        unidad.activo = False
        raise _mensajes(e)
    unidad._change_reason = motivo or "Reactivación de la unidad"
    unidad.save()
    oficina = unidad.oficinas_propias().order_by("-fecha_baja", "-pk").first()
    if oficina is not None and not oficina.activo and oficina.sucesora_id is None:
        # Su Oficina se habia dado de baja con ella (no por una reestructuracion): vuelve.
        oficina.activo = True
        oficina._change_reason = unidad._change_reason
        oficina.save()
    return unidad


# --- Movimientos de agentes y reestructuraciones desde la vista de edicion ---

def unidades_activas(excluir=()):
    """{nivel: [unidades activas]} para elegir un destino, sin las claves (nivel, pk) de `excluir`."""
    excluir = set(excluir)
    opciones = {}
    for nivel, modelo in MODELOS_POR_NIVEL.items():
        opciones[nivel] = [
            u for u in modelo.objects.filter(activo=True).order_by(f"{nivel}_nombre")
            if (nivel, u.pk) not in excluir
        ]
    return opciones


def claves_de_la_rama(unidad):
    """(nivel, pk) de la unidad y de todas las que dependen de ella (a cualquier profundidad)."""
    filas = Oficina.objects.filter(**{f"cargo_{unidad.NIVEL}": unidad}).values(
        *(f"cargo_{n}_id" for n in NIVELES_ORGANIGRAMA)
    )
    claves = {(unidad.NIVEL, unidad.pk)}
    for fila in filas:
        for nivel in niveles_inferiores(unidad.NIVEL):
            if fila[f"cargo_{nivel}_id"]:
                claves.add((nivel, fila[f"cargo_{nivel}_id"]))
    return claves


def _oficina_destino(destino):
    if not destino.activo:
        raise ValidationError(f"'{destino}' está dada de baja.")
    oficina = destino.oficina_principal()
    if oficina is None:
        raise ValidationError(f"'{destino}' no tiene una oficina activa.")
    return oficina


@transaction.atomic
def mover_agentes(agentes, destino, *, motivo=""):
    """Pasa la oficina habitual de `agentes` a la de la unidad `destino`. Si alguno tenia
    designacion temporal justo ahi, deja de tener sentido y se borra. Devuelve los movidos."""
    oficina = _oficina_destino(destino)
    motivo = motivo or f"Traslado a {destino}"
    movidos = []
    for agente in agentes:
        if not agente.activo:
            raise ValidationError(f"El agente {agente} no está activo.")
        if agente.oficina_id == oficina.pk:
            continue
        agente.oficina = oficina
        campos = ["oficina"]
        if agente.cargo_interno_id == oficina.pk:
            agente.cargo_interno = None
            campos.append("cargo_interno")
        agente._change_reason = motivo
        agente.save(update_fields=campos)
        movidos.append(agente)
    return movidos


@transaction.atomic
def reestructurar_unidad(origen, destino, *, motivo, fecha):
    """Fusiona `origen` en `destino`: pasa sus agentes activos (y designaciones temporales)
    a la oficina de `destino` y da de baja sus oficinas. Si no le quedan dependientes
    activos, tambien la unidad, cerrando su designacion de autoridad vigente."""
    if not origen.activo:
        raise ValidationError(f"'{origen}' ya está dada de baja.")
    if (destino.NIVEL, destino.pk) in claves_de_la_rama(origen):
        raise ValidationError("El destino no puede ser la misma unidad ni una que dependa de ella.")
    oficina_destino = _oficina_destino(destino)
    oficinas = list(origen.oficinas_propias().filter(activo=True))
    if not oficinas:
        raise ValidationError(f"'{origen}' no tiene oficinas activas.")
    # Si le quedan dependientes activos la unidad sigue activa (se informa), y conserva su
    # autoridad; si no, se da de baja y su designacion vigente se cierra.
    if not any(queryset.filter(activo=True).exists() for queryset in origen.dependientes_directos()):
        cerrar_designacion_vigente(origen, fecha=fecha, motivo=motivo)
    return reestructurar_oficinas(oficinas, oficina_destino, motivo=motivo, fecha=fecha, dar_de_baja_unidades=True)
