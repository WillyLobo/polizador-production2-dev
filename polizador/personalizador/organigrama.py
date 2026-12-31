"""Cambios de estructura del organigrama que afectan a varios registros a la vez.

Una reestructuracion (fusion, cierre o traspaso de una oficina) se hace aca en una sola
transaccion, en vez de a mano desde el admin: se mueven los agentes activos a la oficina
de destino, se da de baja la oficina de origen (dejando registrada su sucesora) y,
opcionalmente, la unidad del organigrama que queda vacia. Cada agente movido queda en
su historial con el motivo (ej. el instrumento legal que dispuso el cambio)."""
import contextvars
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone as dt_timezone

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.dispatch import receiver
from simple_history.signals import pre_create_historical_record

from personalizador.models import (
    Agente, CargaOrganigrama, Departamento, DesignacionAutoridad, Direccion, Directorio, Gerencia, MOTIVO_SINCRONIZACION,
    NIVELES_ORGANIGRAMA, Oficina,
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
    # Organigrama a una fecha: la designacion vigente entonces (en vez de la autoridad
    # actual), la unidad de la que dependia y los agentes que tenia.
    designacion: object = field(default=None, repr=False)
    a_fecha: bool = False
    padre: object = field(default=None, repr=False, compare=False)
    agentes_en_fecha: list = field(default_factory=list, repr=False)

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
        if self.a_fecha:
            return self.designacion.designacion_agente if self.designacion else None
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


def arbol_organigrama(incluir_bajas=False, fecha=None):
    """Directorios (raices) con sus dependientes anidados, la autoridad a cargo y la
    cantidad de agentes activos de cada unidad. Una cantidad fija de consultas.

    Con `fecha`, el organigrama como era ese dia (al final del dia), reconstruido desde
    los historiales: unidades, dependencias, autoridad designada y agentes."""
    nodos = {}
    for nivel, modelo in MODELOS_POR_NIVEL.items():
        if fecha is None:
            unidades = modelo.objects.select_related(f"{nivel}_autoridad_a_cargo_fk")
            if not incluir_bajas:
                unidades = unidades.filter(activo=True)
        else:
            unidades = [u for u in _estado_en(modelo, fecha) if incluir_bajas or u.activo]
        for unidad in unidades:
            nodos[(nivel, unidad.pk)] = NodoOrganigrama(unidad=unidad, nivel=nivel, a_fecha=fecha is not None)

    if fecha is not None:
        for clave, designacion in designaciones_en(fecha).items():
            if clave in nodos:
                nodos[clave].designacion = designacion

    # Las Oficinas no cambian de unidad (su nivel mas especifico es fijo): para ubicar a
    # los agentes de una fecha pasada alcanza con las actuales.
    oficina_a_nodo = {}
    for fila in Oficina.objects.values("id", "activo", *(f"cargo_{n}_id" for n in NIVELES_ORGANIGRAMA)):
        clave = _clave_de_oficina(fila)
        if clave in nodos:
            oficina_a_nodo[fila["id"]] = nodos[clave]
            if fila["activo"] and fecha is None:
                nodos[clave].oficinas += 1

    if fecha is None:
        for fila in Agente.objects.filter(activo=True, oficina__isnull=False).values("oficina_id").annotate(n=Count("id")):
            nodo = oficina_a_nodo.get(fila["oficina_id"])
            if nodo is not None:
                nodo.agentes += fila["n"]
    else:
        for fila in _estado_en(Agente, fecha, ["id", "activo", "oficina_id", "agente_apellidos", "agente_nombres"]):
            nodo = oficina_a_nodo.get(fila["oficina_id"])
            if nodo is not None and fila["activo"]:
                nodo.agentes += 1
                nodo.agentes_en_fecha.append((fila["id"], f"{fila['agente_apellidos']}, {fila['agente_nombres']}"))

    raices = []
    for (nivel, _pk), nodo in nodos.items():
        padre = nodos.get(_clave_padre(nivel, nodo.unidad))
        nodo.padre = padre
        (padre.hijos if padre else raices).append(nodo)

    orden_nivel = {nivel: i for i, nivel in enumerate(NIVELES_ORGANIGRAMA)}

    def ordenar_y_sumar(lista):
        lista.sort(key=lambda n: (orden_nivel[n.nivel], str(n.unidad).lower()))
        for nodo in lista:
            ordenar_y_sumar(nodo.hijos)
            nodo.agentes_en_fecha.sort(key=lambda a: a[1].lower())
            nodo.agentes_total = nodo.agentes + sum(h.agentes_total for h in nodo.hijos)

    ordenar_y_sumar(raices)
    return raices


def buscar_nodo(raices, clave):
    for nodo in raices:
        if nodo.clave == clave:
            return nodo
        encontrado = buscar_nodo(nodo.hijos, clave)
        if encontrado is not None:
            return encontrado
    return None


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


# --- Historial de una unidad (linea de tiempo del panel) ---

# Motivos que el sistema pone solo y que repiten lo que ya dice el evento: no se muestran.
MOTIVOS_AUTOMATICOS = (
    MOTIVO_SINCRONIZACION, "Edición de datos desde el organigrama", "Pasa a depender de ",
    "Creada como dependiente de ", "Traslado a ", "Designación a cargo de ", "Baja de la unidad",
    "Reactivación de la unidad",
)
MAX_NOMBRES_POR_EVENTO = 8


@dataclass
class EventoHistorial:
    tipo: str               # alta, datos, dependencia, baja, reactivacion, designacion, cese, dependiente, agentes
    titulo: str
    fecha: object           # date en que ocurrio (o se registro)
    momento: object = None  # datetime del registro, si lo hay (las designaciones tienen solo fecha)
    detalles: list = field(default_factory=list)
    motivo: str = ""
    usuario: str = ""

    ICONOS = {
        "alta": "bi-plus-circle text-success", "datos": "bi-pencil text-secondary",
        "dependencia": "bi-arrow-left-right text-primary", "baja": "bi-archive text-danger",
        "reactivacion": "bi-arrow-counterclockwise text-success", "designacion": "bi-person-badge text-primary",
        "cese": "bi-person-dash text-secondary", "dependiente": "bi-diagram-3 text-secondary",
        "agentes": "bi-people text-secondary",
    }

    @property
    def icono(self):
        return self.ICONOS.get(self.tipo, "bi-dot")

    @property
    def orden(self):
        return (self.fecha, self.momento.timestamp() if self.momento else 0)


def _motivo_visible(motivo):
    if not motivo or any(motivo.startswith(auto) for auto in MOTIVOS_AUTOMATICOS):
        return ""
    return motivo


def _clave_padre_historica(nivel, registro):
    """(nivel, pk) de la unidad de la que dependia `registro` (un registro historico, como
    dict de .values()), siguiendo el padre mas especifico como unidad_padre()."""
    for campo in reversed(CAMPOS_PADRE[nivel]):
        pk = registro.get(f"{campo}_id")
        if pk:
            return (campo.split("_", 1)[1], pk)
    return None


def _nombres_de_unidades(claves):
    """{(nivel, pk): nombre actual} para mostrar unidades que aparecen en el historial."""
    nombres = {}
    for nivel in NIVELES_ORGANIGRAMA:
        pks = {pk for n, pk in claves if n == nivel}
        if pks:
            modelo = MODELOS_POR_NIVEL[nivel]
            for unidad in modelo.objects.filter(pk__in=pks):
                nombres[(nivel, unidad.pk)] = f"{NOMBRES_NIVEL[nivel]} {unidad}"
    return {clave: nombres.get(clave, f"{NOMBRES_NIVEL[clave[0]]} #{clave[1]} (eliminada)") for clave in claves}


def _nombres_de_usuarios(ids):
    from django.contrib.auth import get_user_model

    return {
        usuario.pk: usuario.get_full_name() or usuario.get_username()
        for usuario in get_user_model().objects.filter(pk__in={i for i in ids if i})
    }


def _nota_de_carga(fecha, momento):
    """Si el cambio rige desde antes de cuando se cargo (carga por instrumento), lo aclara."""
    return [f"Cargado el {momento:%d/%m/%Y}, vigente desde el {fecha:%d/%m/%Y}"] if fecha != momento.date() else []


def _local(momento):
    from django.utils import timezone

    return timezone.localtime(momento) if timezone.is_aware(momento) else momento


def _eventos_propios(unidad, carga=None):
    """Cambios de la propia unidad; con `carga`, solo los hechos en esa carga por instrumento."""
    nivel = unidad.NIVEL
    vigencias = _vigencias()
    historico = getattr(type(unidad), f"{nivel}_history").model
    campos_padre = [f"{campo}_id" for campo in CAMPOS_PADRE[nivel]]
    campo_resp = f"{nivel}_responsabilidadprimaria"
    tiene_resp = any(f.name == campo_resp for f in historico._meta.fields)
    columnas = [
        "history_type", "history_date", "history_change_reason", "history_user_id", "history_carga_id", "activo", "fecha_baja",
        f"{nivel}_nombre", f"{nivel}_cuof", f"{nivel}_ungi", *campos_padre, *([campo_resp] if tiene_resp else []),
    ]
    registros = list(historico.objects.filter(id=unidad.pk).order_by("history_date", "history_id").values(*columnas))

    crudos = []  # (registro, tipo, titulo, detalles, clave_padre_a_nombrar)
    anterior = None
    for registro in registros:
        padre = _clave_padre_historica(nivel, registro)
        if registro["history_type"] == "+":
            crudos.append((registro, "alta", "Alta de la unidad", [], padre))
        elif registro["history_type"] == "~" and anterior is not None:
            detalles = []
            for campo, etiqueta in ((f"{nivel}_nombre", "Nombre"), (f"{nivel}_cuof", "CUOF"), (f"{nivel}_ungi", "UNGI")):
                if (anterior[campo] or "") != (registro[campo] or ""):
                    detalles.append(f"{etiqueta}: {anterior[campo] or '—'} → {registro[campo] or '—'}")
            if tiene_resp and (anterior[campo_resp] or "") != (registro[campo_resp] or ""):
                detalles.append("Se modificó la responsabilidad primaria")
            padre_anterior = _clave_padre_historica(nivel, anterior)
            if padre != padre_anterior:
                crudos.append((registro, "dependencia", None, [], (padre, padre_anterior)))
            if anterior["activo"] and not registro["activo"]:
                fecha_baja = registro["fecha_baja"]
                crudos.append((registro, "baja", "Baja de la unidad", [f"Con fecha {fecha_baja:%d/%m/%Y}"] if fecha_baja else [], None))
            elif not anterior["activo"] and registro["activo"]:
                crudos.append((registro, "reactivacion", "Reactivación de la unidad", [], None))
            if detalles:
                crudos.append((registro, "datos", "Cambio de datos", detalles, None))
        anterior = registro

    claves = set()
    for _, tipo, _, _, extra in crudos:
        if tipo == "alta" and extra:
            claves.add(extra)
        elif tipo == "dependencia":
            claves.update(c for c in extra if c)
    nombres = _nombres_de_unidades(claves)
    usuarios = _nombres_de_usuarios(r["history_user_id"] for r, *_ in crudos)

    eventos = []
    for registro, tipo, titulo, detalles, extra in crudos:
        if tipo == "alta" and extra:
            detalles = [f"Dependiente de {nombres[extra]}"]
        elif tipo == "dependencia":
            nuevo, viejo = extra
            titulo = f"Pasa a depender de {nombres[nuevo]}" if nuevo else "Deja de depender de otra unidad"
            detalles = [f"Antes: {nombres[viejo]}"] if viejo else []
        if carga is not None and registro["history_carga_id"] != carga.pk:
            continue
        momento = _local(registro["history_date"])
        fecha = fecha_efectiva(registro, vigencias)
        eventos.append(EventoHistorial(
            tipo=tipo, titulo=titulo, detalles=detalles + _nota_de_carga(fecha, momento), fecha=fecha, momento=momento,
            motivo=_motivo_visible(registro["history_change_reason"]),
            usuario=usuarios.get(registro["history_user_id"], ""),
        ))
    return eventos


def _eventos_de_designaciones(unidad):
    designaciones = list(unidad.designaciones().select_related(
        "designacion_agente", "designacion_resolucion", "designacion_decreto",
    ))
    inicios = {d.designacion_desde for d in designaciones}
    eventos = []
    for d in designaciones:
        agente = d.designacion_agente.agente_nombreyapellido
        detalles = [str(d.instrumento) if d.instrumento else "Sin instrumento cargado"]
        if d.designacion_importada:
            detalles.append("Fecha aproximada: ya estaba a cargo al iniciar el registro de designaciones")
        if d.designacion_observaciones:
            detalles.append(d.designacion_observaciones)
        eventos.append(EventoHistorial(
            tipo="designacion", titulo=f"{agente} a cargo ({d.get_designacion_caracter_display()})",
            fecha=d.designacion_desde, detalles=detalles,
        ))
        # Si la cerro una designacion nueva, el evento de esa ya lo dice.
        if d.designacion_hasta and d.designacion_hasta + timedelta(days=1) not in inicios:
            eventos.append(EventoHistorial(tipo="cese", titulo=f"Cesa {agente}", fecha=d.designacion_hasta))
    return eventos


def _eventos_de_dependientes(unidad):
    clave_unidad = (unidad.NIVEL, unidad.pk)
    crudos = []  # (registro, titulo, (texto, clave de la otra unidad) o None)
    for nivel in niveles_inferiores(unidad.NIVEL):
        campos = [c for c in CAMPOS_PADRE[nivel] if c.split("_", 1)[1] == unidad.NIVEL]
        if not campos:
            continue
        historico = getattr(MODELOS_POR_NIVEL[nivel], f"{nivel}_history").model
        filtro = Q()
        for campo in campos:
            filtro |= Q(**{f"{campo}_id": unidad.pk})
        ids = historico.objects.filter(filtro).values_list("id", flat=True).distinct()
        columnas = ["id", "history_type", "history_date", "history_change_reason", "history_user_id", "history_carga_id",
                    "activo", f"{nivel}_nombre", *[f"{c}_id" for c in CAMPOS_PADRE[nivel]]]
        anterior = None
        for registro in historico.objects.filter(id__in=ids).order_by("id", "history_date", "history_id").values(*columnas):
            if anterior is not None and anterior["id"] != registro["id"]:
                anterior = None
            padre = _clave_padre_historica(nivel, registro)
            dentro = padre == clave_unidad
            nombre = f"{NOMBRES_NIVEL[nivel]} {registro[f'{nivel}_nombre']}"
            if registro["history_type"] == "+":
                if dentro:
                    crudos.append((registro, f"Se crea {nombre} como dependiente", None))
            elif registro["history_type"] == "~" and anterior is not None:
                padre_anterior = _clave_padre_historica(nivel, anterior)
                estaba = padre_anterior == clave_unidad
                if dentro and not estaba:
                    crudos.append((registro, f"{nombre} pasa a depender de esta unidad", ("Venía de", padre_anterior) if padre_anterior else None))
                elif estaba and not dentro:
                    crudos.append((registro, f"{nombre} deja de depender de esta unidad", ("Pasa a", padre) if padre else None))
                elif dentro and anterior["activo"] and not registro["activo"]:
                    crudos.append((registro, f"Baja de {nombre}", None))
                elif dentro and not anterior["activo"] and registro["activo"]:
                    crudos.append((registro, f"Reactivación de {nombre}", None))
            anterior = registro

    nombres = _nombres_de_unidades({otro[1] for *_, otro in crudos if otro})
    vigencias = _vigencias()
    usuarios = _nombres_de_usuarios(r["history_user_id"] for r, *_ in crudos)
    eventos = []
    for registro, titulo, otro in crudos:
        momento = _local(registro["history_date"])
        detalles = [f"{otro[0]} {nombres[otro[1]]}"] if otro else []
        fecha = fecha_efectiva(registro, vigencias)
        eventos.append(EventoHistorial(
            tipo="dependiente", titulo=titulo, detalles=detalles + _nota_de_carga(fecha, momento), fecha=fecha, momento=momento,
            motivo=_motivo_visible(registro["history_change_reason"]),
            usuario=usuarios.get(registro["history_user_id"], ""),
        ))
    return eventos


def _eventos_de_agentes(unidad):
    """Agentes que entraron a la unidad o salieron de ella (por traslado, alta o baja del
    agente), agrupados: un traslado de varios agentes a la vez es un solo evento."""
    oficinas = set(unidad.oficinas_propias().values_list("pk", flat=True))
    if not oficinas:
        return []
    historico = Agente.agente_history.model
    ids = historico.objects.filter(oficina_id__in=oficinas).values_list("id", flat=True).distinct()
    columnas = ["id", "history_type", "history_date", "history_change_reason", "history_user_id", "history_carga_id",
                "activo", "oficina_id", "agente_apellidos", "agente_nombres"]
    vigencias = _vigencias()
    grupos = {}  # clave -> [registro, [nombres]]
    anterior = None
    for registro in historico.objects.filter(id__in=ids).order_by("id", "history_date", "history_id").values(*columnas):
        if anterior is not None and anterior["id"] != registro["id"]:
            anterior = None
        presente = registro["activo"] and registro["oficina_id"] in oficinas
        if registro["history_type"] == "+":
            cambio = ("entra", "alta") if presente else None
        elif registro["history_type"] == "~" and anterior is not None:
            estaba = anterior["activo"] and anterior["oficina_id"] in oficinas
            cambio = None
            if presente and not estaba:
                otra = anterior["oficina_id"] if anterior["oficina_id"] not in oficinas else None
                cambio = ("entra", otra or "alta")
            elif estaba and not presente:
                otra = registro["oficina_id"] if registro["oficina_id"] not in oficinas else None
                cambio = ("sale", otra or "baja")
        else:
            cambio = None
        if cambio:
            momento = _local(registro["history_date"]).replace(second=0, microsecond=0)
            clave = (momento, *cambio, registro["history_change_reason"] or "", registro["history_user_id"], registro["history_carga_id"])
            grupo = grupos.setdefault(clave, [registro, []])
            grupo[1].append(f"{registro['agente_apellidos']}, {registro['agente_nombres']}")
        anterior = registro

    otras = {clave[2] for clave in grupos if isinstance(clave[2], int)}
    nombres_oficina = {o.pk: str(o.nodo or o) for o in Oficina.objects.filter(pk__in=otras).select_related(
        "cargo_directorio", "cargo_gerencia", "cargo_direccion", "cargo_departamento")}
    usuarios = _nombres_de_usuarios(clave[4] for clave in grupos)
    eventos = []
    for (momento, sentido, otra, motivo, usuario, _carga), (registro, nombres) in grupos.items():
        cantidad = len(nombres)
        agentes = "1 agente" if cantidad == 1 else f"{cantidad} agentes"
        if otra == "alta":
            titulo = f"Alta de {agentes} en la unidad"
        elif otra == "baja":
            titulo = f"Baja de {agentes} de la unidad"
        elif sentido == "entra":
            titulo = f"Ingresan {agentes} desde {nombres_oficina.get(otra, 'otra oficina')}"
        else:
            titulo = f"Salen {agentes} hacia {nombres_oficina.get(otra, 'otra oficina')}"
        nombres = sorted(nombres)
        detalles = ["; ".join(nombres[:MAX_NOMBRES_POR_EVENTO]) + (f" y {cantidad - MAX_NOMBRES_POR_EVENTO} más" if cantidad > MAX_NOMBRES_POR_EVENTO else "")]
        fecha = fecha_efectiva(registro, vigencias)
        eventos.append(EventoHistorial(
            tipo="agentes", titulo=titulo, detalles=detalles + _nota_de_carga(fecha, momento), fecha=fecha, momento=momento,
            motivo=_motivo_visible(motivo), usuario=usuarios.get(usuario, ""),
        ))
    return eventos


def historial_unidad(unidad):
    """Linea de tiempo de la unidad, del evento mas reciente al mas antiguo: sus cambios
    (alta, datos, dependencia, baja), sus autoridades, sus dependientes y los movimientos de
    sus agentes. Sale de los historiales (simple_history) y del registro de designaciones."""
    eventos = (
        _eventos_propios(unidad) + _eventos_de_designaciones(unidad)
        + _eventos_de_dependientes(unidad) + _eventos_de_agentes(unidad)
    )
    return sorted(eventos, key=lambda e: e.orden, reverse=True)


# --- Organigrama a una fecha ---

HISTORIALES = {
    Directorio: "directorio_history", Gerencia: "gerencia_history", Direccion: "direccion_history",
    Departamento: "departamento_history", Oficina: "cargos_history", Agente: "agente_history",
}


def _historico(modelo):
    return getattr(modelo, HISTORIALES[modelo]).model


def _fin_del_dia(fecha):
    """Primer instante del dia siguiente a `fecha` (hora local): lo registrado antes de
    eso es el estado al cerrar ese dia."""
    from datetime import datetime, time

    from django.utils import timezone

    return timezone.make_aware(datetime.combine(fecha + timedelta(days=1), time.min))


def _inicio_historial(modelos):
    from django.db.models import Min

    fechas = [f for f in (_historico(m).objects.aggregate(m=Min("history_date"))["m"] for m in modelos) if f]
    return _local(min(fechas)).date() if fechas else None


def inicio_registro_organigrama():
    """Primer dia del que hay registro de las unidades: no se puede reconstruir antes."""
    return _inicio_historial(MODELOS_POR_NIVEL.values())


def inicio_registro_agentes():
    """Antes de este dia los agentes de cada unidad son aproximados (su primer registro)."""
    return _inicio_historial([Agente])


def _vigencias():
    """{pk de carga: fecha de vigencia} de las cargas por instrumento."""
    return dict(CargaOrganigrama.objects.values_list("pk", "carga_vigencia"))


def fecha_efectiva(registro, vigencias):
    """Desde cuando rige un registro de historial (dict de .values()): la vigencia de su
    carga por instrumento, o el dia en que se registro."""
    carga = registro.get("history_carga_id")
    if carga in vigencias:
        return vigencias[carga]
    return _local(registro["history_date"]).date()


def _estado_en(modelo, fecha, columnas=None):
    """Registros de `modelo` como estaban al final de `fecha`, desde su historial.

    Se reconstruye campo por campo: cada registro aporta solo los campos que cambio
    respecto del anterior, y rige desde su fecha efectiva (la vigencia de su carga por
    instrumento, o el dia en que se registro). Asi un cambio cargado despues con vigencia
    anterior no lo pisa una edicion posterior que no toco ese campo. Un cambio nunca rige
    antes que el valor que reemplaza.

    Lo que ya existia antes de tener historial (su primer registro es una modificacion,
    no un alta) se toma con ese primer registro, que es lo mas cercano que hay. Lo que no
    tiene ningun registro se toma como esta hoy.

    Sin `columnas` devuelve instancias del modelo; con `columnas`, dicts."""
    historico = _historico(modelo)
    campos = list(columnas) if columnas else [f.attname for f in modelo._meta.concrete_fields]
    if "id" not in campos:
        campos.insert(0, "id")
    vigencias = _vigencias()
    inicio = (date.min, datetime.min.replace(tzinfo=dt_timezone.utc), 0)
    registros = historico.objects.order_by("id", "history_date", "history_id").values(
        *campos, "history_type", "history_date", "history_id", "history_carga_id",
    )

    filas = []

    def cerrar(eventos, existencia):
        # Estado al final de `fecha`: el ultimo evento (por clave efectiva) de cada campo.
        def valor_en(lista):
            vigentes = [e for e in lista if e[0][0] <= fecha]
            return max(vigentes, key=lambda e: e[0])[1] if vigentes else None
        if eventos and valor_en(existencia):
            filas.append({campo: valor_en(lista) for campo, lista in eventos.items()})

    actual, anterior, eventos, existencia, ultima_clave = None, None, {}, [], {}
    for registro in registros:
        if registro["id"] != actual:
            if actual is not None:
                cerrar(eventos, existencia)
            actual, anterior, eventos, existencia, ultima_clave = registro["id"], None, {}, [], {}
        clave = (fecha_efectiva(registro, vigencias), registro["history_date"], registro["history_id"])

        def anotar(campo, valor):
            # No rige antes que el valor que reemplaza (ej. una unidad creada despues de la
            # vigencia de la carga que la mueve).
            previa = ultima_clave.get(campo)
            k = max(clave, (previa[0], clave[1], clave[2])) if previa else clave
            eventos.setdefault(campo, []).append((k, valor))
            ultima_clave[campo] = k

        tipo = registro["history_type"]
        if tipo == "-":
            previa = existencia[-1][0] if existencia else clave
            existencia.append((max(clave, (previa[0], clave[1], clave[2])), False))
        elif tipo == "+" or anterior is None:
            k = clave if tipo == "+" else inicio
            existencia.append((k, True))
            for campo in campos:
                eventos.setdefault(campo, []).append((k, registro[campo]))
                ultima_clave[campo] = k
        else:
            for campo in campos:
                if registro[campo] != anterior[campo]:
                    anotar(campo, registro[campo])
        anterior = registro
    if actual is not None:
        cerrar(eventos, existencia)

    sin_historial = modelo.objects.exclude(pk__in=historico.objects.values("id"))
    if columnas:
        return filas + list(sin_historial.values(*campos))
    return [modelo(**fila) for fila in filas] + list(sin_historial)


def elegir_designacion(designaciones, fecha):
    """La designacion vigente en `fecha` entre las de una unidad (ordenadas por desde, pk),
    con el mismo criterio que UnidadOrganica.autoridad_en."""
    vigentes = [
        d for d in designaciones
        if d.designacion_desde <= fecha and (d.designacion_hasta is None or d.designacion_hasta >= fecha)
    ]
    if vigentes:
        return vigentes[-1]
    if designaciones and designaciones[0].designacion_importada and fecha < designaciones[0].designacion_desde:
        return designaciones[0]
    return None


def designaciones_en(fecha):
    """{(nivel, pk): designacion vigente en `fecha`} de todas las unidades."""
    por_unidad = {}
    for d in DesignacionAutoridad.objects.select_related(
        "designacion_agente", "designacion_resolucion", "designacion_decreto",
    ).order_by("designacion_desde", "pk"):
        for nivel in NIVELES_ORGANIGRAMA:
            pk = getattr(d, f"designacion_{nivel}_id")
            if pk:
                por_unidad.setdefault((nivel, pk), []).append(d)
                break
    vigentes = {clave: elegir_designacion(lista, fecha) for clave, lista in por_unidad.items()}
    return {clave: d for clave, d in vigentes.items() if d is not None}


# --- Unidades vacantes ---

@dataclass
class Vacante:
    nodo: NodoOrganigrama
    ultima: object = None   # ultima designacion que tuvo (ya cerrada), si hubo
    desde: object = None    # dia desde el que esta vacante, si se sabe


def vacantes(fecha=None):
    """Unidades activas sin autoridad designada (hoy, o a `fecha`), en el orden del arbol,
    con la ultima designacion que tuvieron y desde cuando estan vacantes."""
    from django.utils import timezone

    dia = fecha or timezone.localdate()
    por_unidad = {}
    for d in DesignacionAutoridad.objects.select_related("designacion_agente").order_by("designacion_desde", "pk"):
        for nivel in NIVELES_ORGANIGRAMA:
            pk = getattr(d, f"designacion_{nivel}_id")
            if pk:
                por_unidad.setdefault((nivel, pk), []).append(d)
                break

    resultado = []

    def recorrer(nodos):
        for nodo in nodos:
            designaciones = por_unidad.get((nodo.nivel, nodo.unidad.pk), [])
            if fecha is None:
                vacante = not any(d.designacion_hasta is None for d in designaciones)
            else:
                vacante = nodo.designacion is None
            if vacante:
                anteriores = [d for d in designaciones if d.designacion_desde <= dia and d.designacion_hasta and d.designacion_hasta < dia]
                ultima = anteriores[-1] if anteriores else None
                resultado.append(Vacante(
                    nodo=nodo, ultima=ultima,
                    desde=ultima.designacion_hasta + timedelta(days=1) if ultima else None,
                ))
            recorrer(nodo.hijos)

    recorrer(arbol_organigrama(fecha=fecha))
    return resultado


# --- Carga por instrumento ---

_carga_activa = contextvars.ContextVar("carga_organigrama", default=None)


@contextmanager
def en_carga(carga):
    """Mientras dura, todo registro de historial del organigrama (unidades, oficinas, agentes,
    designaciones) queda asociado a `carga`: rige desde su vigencia y, si no tenia un motivo
    propio, lleva el instrumento como motivo."""
    token = _carga_activa.set(carga)
    try:
        yield carga
    finally:
        _carga_activa.reset(token)


@receiver(pre_create_historical_record)
def _registrar_carga(sender, history_instance, **kwargs):
    carga = _carga_activa.get()
    if carga is None or not hasattr(history_instance, "history_carga_id"):
        return
    history_instance.history_carga = carga
    motivo = history_instance.history_change_reason
    if not motivo or _motivo_visible(motivo) == "":
        history_instance.history_change_reason = str(carga.instrumento)[:100]


def iniciar_carga(usuario, *, vigencia, resolucion=None, decreto=None, texto=""):
    from django.utils import timezone

    if vigencia > timezone.localdate():
        raise ValidationError("La vigencia no puede ser posterior a hoy.")
    if bool(resolucion) + bool(decreto) + bool(texto.strip()) != 1:
        raise ValidationError("Indicá un instrumento: una resolución, un decreto u otro (texto).")
    carga = CargaOrganigrama(
        carga_usuario=usuario, carga_vigencia=vigencia, carga_resolucion=resolucion,
        carga_decreto=decreto, carga_instrumento_texto=texto.strip(),
    )
    carga.full_clean()
    carga.save()
    return carga


def terminar_carga(carga):
    from django.utils import timezone

    if carga.carga_fin is None:
        carga.carga_fin = timezone.now()
        carga.save(update_fields=["carga_fin"])
    return carga


def resumen_carga(carga):
    """Lo que se cargo con `carga`, para revisarlo contra el instrumento: los cambios de
    cada unidad, los traslados de agentes (agrupados por origen y destino) y las
    designaciones."""
    unidades = []
    for nivel, modelo in MODELOS_POR_NIVEL.items():
        ids = _historico(modelo).objects.filter(history_carga=carga).values_list("id", flat=True).distinct()
        for unidad in modelo.objects.filter(pk__in=ids):
            eventos = [e for e in _eventos_propios(unidad, carga=carga)]
            if eventos:
                unidades.append((NodoOrganigrama(unidad=unidad, nivel=nivel), eventos))
    orden = {nivel: i for i, nivel in enumerate(NIVELES_ORGANIGRAMA)}
    unidades.sort(key=lambda par: (orden[par[0].nivel], str(par[0].unidad).lower()))

    # Traslados: oficina antes y despues de cada registro de agente de la carga.
    historico = _historico(Agente)
    registros = list(historico.objects.filter(history_carga=carga).order_by("history_date", "history_id")
                     .values("id", "history_date", "history_id", "oficina_id", "activo", "agente_apellidos", "agente_nombres"))
    previos = {}
    for registro in registros:
        anterior = (
            historico.objects.filter(id=registro["id"], history_date__lte=registro["history_date"])
            .exclude(history_id=registro["history_id"]).order_by("-history_date", "-history_id")
            .values("oficina_id").first()
        )
        previos[registro["history_id"]] = anterior["oficina_id"] if anterior else None
    oficinas = {
        o.pk: str(o.nodo or o) for o in Oficina.objects.filter(
            pk__in={r["oficina_id"] for r in registros} | set(previos.values()),
        ).select_related("cargo_directorio", "cargo_gerencia", "cargo_direccion", "cargo_departamento")
    }
    traslados = {}
    for registro in registros:
        desde, hacia = previos[registro["history_id"]], registro["oficina_id"]
        if desde != hacia:
            clave = (oficinas.get(desde, "sin oficina"), oficinas.get(hacia, "sin oficina"))
            traslados.setdefault(clave, set()).add(f"{registro['agente_apellidos']}, {registro['agente_nombres']}")

    designaciones = list(
        DesignacionAutoridad.objects.filter(
            pk__in=_historico_designaciones().filter(history_carga=carga, history_type="+").values("id"),
        ).select_related("designacion_agente", "designacion_directorio", "designacion_gerencia",
                         "designacion_direccion", "designacion_departamento").order_by("designacion_desde", "pk")
    )
    return {
        "unidades": unidades,
        "traslados": [(desde, hacia, sorted(nombres)) for (desde, hacia), nombres in sorted(traslados.items())],
        "designaciones": designaciones,
    }


def _historico_designaciones():
    return DesignacionAutoridad.designacion_history.model.objects
