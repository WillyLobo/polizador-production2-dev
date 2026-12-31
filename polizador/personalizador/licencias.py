"""Cálculo de saldos de licencias y permisos (Ley 645-A).

Funciones puras que no dependen de vistas: reciben un `Agente` y devuelven la
cantidad de días/horas correspondientes, usados y disponibles para un tipo de
licencia/permiso en un año calendario dado.

Los 3 tipos "año-vencido" (Anual, Anual Proporcional y Anual de Invierno) anclan su
año a un `PeriodoLicencia` explícito (`personalizador.models.PeriodoLicencia`), que se
resuelve a partir de la fecha de la licencia con `periodo_para_fecha`. Anual y Anual
Proporcional además COMPARTEN el mismo `PeriodoLicencia` de un año dado: Anual
Proporcional (Art. 10) no tiene cupo propio, adelanta días del mismo pozo de la Anual
Ordinaria (Art. 7) — ver `periodo_objetivo`. El resto de los tipos (Permisos, Motivos
de Salud, etc.) sigue infiriendo el año directamente de `fecha_desde.year`, como antes.
"""
from datetime import date, timedelta

from django.core.exceptions import ValidationError

from personalizador.models import CorteLicencia, LicenciaPermiso, PeriodoLicencia, PeriodoLicenciaAgente, TipoLicenciaPermiso

LICENCIA_ANUAL_ORDINARIA_NOMBRE = "Anual"
LICENCIA_ANUAL_INVIERNO_NOMBRE = "Anual de Invierno"
LICENCIA_ANUAL_ADELANTADA_NOMBRE = "Anual Proporcional"

# Prefijo de licenciapermiso_motivo que marca un registro generado por
# personalizador.management.commands.importar_control_licencias (en vez de
# cargado a mano): permite reconocerlos para el datatable y para reejecutar
# el import sin duplicar. Vive aca (no en el comando) para poder importarlo
# tanto desde el comando como desde las vistas sin depender de un modulo de
# management command.
LICENCIA_IMPORTADA_MOTIVO_PREFIJO = "[Importado control_licencias.xlsx]"
# Idem para personalizador.management.commands.importar_registro_licencias (registro
# día a día exportado del sistema de asistencia, con fechas reales y DNI).
LICENCIA_REGISTRO_MOTIVO_PREFIJO = "[Importado registro_licencias.xlsx]"
LICENCIAS_IMPORTADAS_PREFIJOS = (LICENCIA_IMPORTADA_MOTIVO_PREFIJO, LICENCIA_REGISTRO_MOTIVO_PREFIJO)

# tipo.tipolicenciapermiso_nombre -> PeriodoLicencia.categoria. "Año vencido": el
# período <año> recién abre el 15/12/<año> y se goza mayormente en <año + 1>, pero
# sigue siendo el período <año> -- por eso una Anual (Art. 7) va al período ya
# abierto a su fecha_desde (ver `periodo_para_fecha`), mientras que Anual Proporcional
# (Art. 10, el adelanto que se toma ANTES de esa apertura) e Invierno van al período
# de su propio fecha_desde.year. Anual Proporcional es un adelanto sobre el mismo pozo
# de Anual -- por eso comparten categoría LOR_ANUAL en vez de tener cupo propio;
# Invierno usa su propia categoría porque no comparte ese pozo.
_MAPEO_CATEGORIA = {
    LICENCIA_ANUAL_ORDINARIA_NOMBRE: "LOR_ANUAL",
    LICENCIA_ANUAL_ADELANTADA_NOMBRE: "LOR_ANUAL",
    LICENCIA_ANUAL_INVIERNO_NOMBRE: "LOR_INVIERNO",
}


def _tipo_anual_adelantada():
    return TipoLicenciaPermiso.objects.filter(
        tipolicenciapermiso_categoria="LOR", tipolicenciapermiso_nombre=LICENCIA_ANUAL_ADELANTADA_NOMBRE,
    ).first()


def _tipo_anual_ordinaria():
    return TipoLicenciaPermiso.objects.filter(
        tipolicenciapermiso_categoria="LOR", tipolicenciapermiso_nombre=LICENCIA_ANUAL_ORDINARIA_NOMBRE,
    ).first()


def periodo_objetivo(tipo_nombre, anio_base):
    """(categoria, anio) del PeriodoLicencia que corresponde a `tipo_nombre` cuando
    `anio_base` es el año del período (el `anio` de un caller de reporting como
    balance_tipo/dias_usados). Para resolverlo a partir de la fecha de una licencia
    usar `periodo_para_fecha`. Devuelve None si `tipo_nombre` no es uno de los 3
    tipos año-vencido."""
    categoria = _MAPEO_CATEGORIA.get(tipo_nombre)
    if categoria is None:
        return None
    return categoria, anio_base


def get_periodo(categoria, anio):
    """PeriodoLicencia existente para (categoria, anio), o None. No crea nada."""
    return PeriodoLicencia.objects.filter(
        periodolicencia_categoria=categoria, periodolicencia_anio=anio,
    ).first()


def apertura_periodo_anual(anio):
    """Fecha de apertura del período LOR_ANUAL <anio>: la cargada en el
    PeriodoLicencia si existe, si no la de la ley (15/12/<anio>)."""
    periodo = get_periodo("LOR_ANUAL", anio)
    if periodo and periodo.periodolicencia_apertura:
        return periodo.periodolicencia_apertura
    return date(anio, 12, 15)


def periodo_para_fecha(tipo_nombre, fecha):
    """(categoria, anio) del PeriodoLicencia al que corresponde una licencia de
    `tipo_nombre` que empieza en `fecha`, o None si no es un tipo año-vencido.

    Una Anual (Art. 7) se goza con el período ya abierto a esa fecha: el de
    fecha.year si su apertura ya pasó (ej. 20/12/2025 -> 2025), si no el del año
    anterior (ej. 10/03/2026 -> 2025). Anual Proporcional (Art. 10) es justamente el
    adelanto del período de fecha.year antes de que abra, e Invierno no cruza de año:
    ambos van al período de fecha.year."""
    resultado = periodo_objetivo(tipo_nombre, fecha.year)
    if resultado is None:
        return None
    categoria, anio = resultado
    if tipo_nombre == LICENCIA_ANUAL_ORDINARIA_NOMBRE and fecha < apertura_periodo_anual(anio):
        anio -= 1
    return categoria, anio


def get_or_create_periodo_agente(agente, periodo):
    """Congelado perezoso del cupo por antigüedad de `agente` contra `periodo`
    (solo tiene sentido para periodo.categoria == "LOR_ANUAL": Invierno no tiene
    cupo por antigüedad). La primera vez que se necesita, se calcula con
    `dias_licencia_ordinaria_correspondientes` y se guarda; llamadas siguientes
    siempre devuelven el valor ya guardado, sin recalcular -- para que una
    corrección posterior de `agente.fecha_ingreso` no altere retroactivamente
    balances de períodos ya otorgados.

    Sin `agente.fecha_ingreso` no se congela nada (devuelve el snapshot existente o
    None): el cálculo daría 0 días y quedaría fijo aunque después se cargue la fecha."""
    if not agente.fecha_ingreso:
        existente = PeriodoLicenciaAgente.objects.filter(
            periodolicenciaagente_agente=agente, periodolicenciaagente_periodo=periodo,
        ).first()
        return existente, False
    return PeriodoLicenciaAgente.objects.get_or_create(
        periodolicenciaagente_agente=agente,
        periodolicenciaagente_periodo=periodo,
        defaults={
            "periodolicenciaagente_dias_correspondientes": dias_licencia_ordinaria_correspondientes(
                agente, periodo.periodolicencia_anio,
            ),
        },
    )[0]


def cupo_congelado(agente, anio):
    """Compara el cupo congelado de `agente` en el período Anual `anio` con el que
    corresponde según su legajo actual. Devuelve None si no hay nada congelado (en ese
    caso el cupo ya se calcula en vivo).

    `desactualizado` es siempre False sin `agente.fecha_ingreso`: el cálculo daría 0
    días y no es un cupo válido por el cual reemplazar al congelado."""
    snapshot = PeriodoLicenciaAgente.objects.filter(
        periodolicenciaagente_agente=agente,
        periodolicenciaagente_periodo__periodolicencia_categoria="LOR_ANUAL",
        periodolicenciaagente_periodo__periodolicencia_anio=anio,
    ).select_related("periodolicenciaagente_periodo").first()
    if snapshot is None:
        return None
    guardado = snapshot.periodolicenciaagente_dias_correspondientes
    calculado = dias_licencia_ordinaria_correspondientes(agente, anio)
    return {
        "snapshot": snapshot,
        "guardado": guardado,
        "calculado": calculado,
        "desactualizado": bool(agente.fecha_ingreso) and guardado != calculado,
    }


def cupos_desactualizados():
    """Cupos congelados (de todos los períodos Anual) que no coinciden con el legajo
    actual del agente, del período más reciente al más viejo. Mismo criterio que
    `cupo_congelado`: los agentes sin fecha de ingreso quedan afuera."""
    snapshots = PeriodoLicenciaAgente.objects.filter(
        periodolicenciaagente_periodo__periodolicencia_categoria="LOR_ANUAL",
        periodolicenciaagente_agente__fecha_ingreso__isnull=False,
    ).select_related(
        "periodolicenciaagente_agente", "periodolicenciaagente_periodo",
    ).prefetch_related(
        "periodolicenciaagente_agente__instrumentos_legales",
    ).order_by(
        "-periodolicenciaagente_periodo__periodolicencia_anio",
        "periodolicenciaagente_agente__agente_apellidos", "periodolicenciaagente_agente__agente_nombres",
    )
    filas = []
    for snapshot in snapshots:
        agente = snapshot.periodolicenciaagente_agente
        anio = snapshot.periodolicenciaagente_periodo.periodolicencia_anio
        guardado = snapshot.periodolicenciaagente_dias_correspondientes
        calculado = dias_licencia_ordinaria_correspondientes(agente, anio)
        if guardado != calculado:
            anios, meses = divmod(antiguedad_meses(agente, date(anio, 12, 31)), 12)
            filas.append({
                "agente": agente, "anio": anio, "guardado": guardado, "calculado": calculado,
                "antiguedad_anios": anios, "antiguedad_meses": meses,
            })
    return filas


def vencimiento_saldo_corte(licencia):
    """Vencimiento por defecto del saldo pendiente de un corte de `licencia`: el
    día anterior al inicio del período siguiente de la misma categoría (Anual N ->
    día anterior a la apertura del período N+1, ej. 14/12/N+1; Invierno N -> día
    anterior al Turno 1 de Invierno N+1). None si no se puede determinar (licencia
    sin período, o período de Invierno siguiente todavía no cargado)."""
    periodo = licencia.licenciapermiso_periodo
    if periodo is None:
        return None
    siguiente = periodo.periodolicencia_anio + 1
    if periodo.periodolicencia_categoria == "LOR_ANUAL":
        return apertura_periodo_anual(siguiente) - timedelta(days=1)
    invierno = get_periodo("LOR_INVIERNO", siguiente)
    if invierno and invierno.periodolicencia_turno1_desde:
        return invierno.periodolicencia_turno1_desde - timedelta(days=1)
    return None


def resolver_periodo_para_licencia(tipo, fecha_desde):
    """Usado desde `LicenciaPermiso.clean()` para completar
    `licenciapermiso_periodo`. Si `tipo` no es uno de los 3 tipos año-vencido,
    devuelve None sin levantar error (el campo queda sin usar para ese tipo). Si lo
    es, resuelve el `PeriodoLicencia` correspondiente; si todavía no existe, levanta
    ValidationError pidiendo crearlo primero -- no se autocrea, porque apertura/
    fecha límite (o los turnos de Invierno) son datos legales reales que el sistema
    no debe inventar en silencio."""
    if tipo.tipolicenciapermiso_categoria != "LOR":
        return None
    resultado = periodo_para_fecha(tipo.tipolicenciapermiso_nombre, fecha_desde)
    if resultado is None:
        return None
    categoria, anio = resultado
    periodo = get_periodo(categoria, anio)
    if periodo is None:
        categoria_display = dict(PeriodoLicencia.CATEGORIA).get(categoria, categoria)
        raise ValidationError(
            f"No existe el período de licencia '{categoria_display} {anio}'. Debe crearlo "
            "primero en Licencias > Períodos antes de cargar esta licencia."
        )
    return periodo


def antiguedad_meses(agente, hasta):
    """Antigüedad del agente (en meses completos) a la fecha `hasta`: los meses
    completos desde `agente.fecha_ingreso` más los aportes reconocidos por sus
    instrumentos legales (Ley/Resolución y ANSES; 30 días = 1 mes, como en
    `Agente.antiguedad`). El tramo propio se cuenta en meses calendario completos, sin
    redondear sus días sueltos: si no, 5 meses y 30 días superarían los 6 meses del
    Art. 8. Devuelve 0 si no hay fecha de ingreso cargada."""
    ingreso = agente.fecha_ingreso
    if not ingreso:
        return 0
    meses = (hasta.year - ingreso.year) * 12 + (hasta.month - ingreso.month)
    if hasta.day < ingreso.day:
        meses -= 1
    meses = max(meses, 0)
    aportes_meses = aportes_dias = 0
    for fila in agente.instrumentos_legales.all():
        aportes_meses += fila.anios * 12 + fila.meses
        aportes_dias += fila.dias
    return meses + aportes_meses + aportes_dias // 30


def dias_licencia_ordinaria_correspondientes(agente, anio):
    """Días corridos de Licencia Anual Ordinaria según la antigüedad acreditada al
    31/12 del año (Art. 8, Ley 645-A)."""
    meses = antiguedad_meses(agente, date(anio, 12, 31))
    if meses < 6:
        return 0
    anios = meses / 12
    if anios <= 5:
        return 23
    if anios <= 10:
        return 28
    if anios <= 18:
        return 42
    return 49


def dias_computados(registro):
    """Días que un LicenciaPermiso descuenta del cupo de su período: su
    `licenciapermiso_cantidad`, salvo que tenga un CorteLicencia. En ese caso cuentan
    los días gozados MÁS el saldo pendiente: ese saldo queda reservado en el corte
    para las fracciones que lo consumen (que por eso no vuelven a descontar), así
    que no vuelve al pozo del período. Solo vuelve al pozo lo que el corte no
    reservó (cantidad - gozados - pendientes)."""
    corte = getattr(registro, "corte", None)
    if corte is not None:
        return corte.cortelicencia_dias_gozados + corte.cortelicencia_dias_pendientes
    return registro.licenciapermiso_cantidad


def _cantidad_registrada(agente, tipo, anio):
    """Suma cruda de LicenciaPermiso no anuladas de `tipo` cuya fecha_desde cae en
    `anio`, sin aplicar ninguna regla de re-imputación entre años calendario. Se usa
    para los tipos que NO son año-vencido (no tienen PeriodoLicencia); para los 3
    que sí lo son, usar `_cantidad_registrada_periodo`.

    Las fracciones que consumen el saldo de un CorteLicencia (`licenciapermiso_saldo_de_corte`)
    quedan afuera: no consumen el cupo del año en que se usan, sino el saldo ya
    descontado del cupo del año de la licencia original (ver `dias_computados`)."""
    registros = LicenciaPermiso.objects.filter(
        licenciapermiso_agente=agente,
        licenciapermiso_tipo=tipo,
        licenciapermiso_anulada=False,
        licenciapermiso_saldo_de_corte__isnull=True,
        licenciapermiso_fecha_desde__year=anio,
    ).select_related("corte")
    return sum(dias_computados(registro) for registro in registros)


def _cantidad_registrada_periodo(agente, tipo, periodo):
    """Igual que `_cantidad_registrada`, pero filtrando por `licenciapermiso_periodo`
    en vez de `fecha_desde__year` -- usada para los 3 tipos año-vencido, que anclan
    su año a un PeriodoLicencia explícito en vez de inferirlo de la fecha."""
    registros = LicenciaPermiso.objects.filter(
        licenciapermiso_agente=agente,
        licenciapermiso_tipo=tipo,
        licenciapermiso_anulada=False,
        licenciapermiso_saldo_de_corte__isnull=True,
        licenciapermiso_periodo=periodo,
    ).select_related("corte")
    return sum(dias_computados(registro) for registro in registros)


def dias_usados(agente, tipo, anio):
    """Cantidad de `tipo` usada por `agente`, imputada al año `anio`. Para los 3
    tipos año-vencido se resuelve contra el `PeriodoLicencia` explícito (ver
    `periodo_objetivo`); si ese período todavía no existe, devuelve 0 (no puede
    haber ninguna `LicenciaPermiso` apuntando a un período inexistente). Para el
    resto de los tipos, sigue infiriendo por `fecha_desde__year`.

    Para la Licencia Anual Ordinaria, además de lo registrado directamente contra
    el período, suma los adelantos (Art. 10, tipo "Anual Proporcional") tomados
    contra ESE MISMO período: como Anual y Anual Proporcional comparten
    PeriodoLicencia, ya no hace falta ningún corrimiento de año a mano."""
    resultado = periodo_objetivo(tipo.tipolicenciapermiso_nombre, anio)
    if resultado is None:
        return _cantidad_registrada(agente, tipo, anio)

    categoria, anio_periodo = resultado
    periodo = get_periodo(categoria, anio_periodo)
    if periodo is None:
        return 0

    total = _cantidad_registrada_periodo(agente, tipo, periodo)

    if tipo.tipolicenciapermiso_categoria == "LOR" and tipo.tipolicenciapermiso_nombre == LICENCIA_ANUAL_ORDINARIA_NOMBRE:
        adelantada = _tipo_anual_adelantada()
        if adelantada:
            total += _cantidad_registrada_periodo(agente, adelantada, periodo)

    return total


def saldos_pendientes_agente(agente):
    """Cortes de licencia del agente con saldo > 0 aún sin usar, para alertar sobre
    vencimientos próximos en el control de licencias."""
    cortes = CorteLicencia.objects.filter(
        cortelicencia_licencia__licenciapermiso_agente=agente,
    ).select_related("cortelicencia_licencia", "cortelicencia_licencia__licenciapermiso_tipo")
    return [corte for corte in cortes if corte.dias_restantes > 0]


def _cupo_periodo(agente, periodo, anio_periodo):
    """Días correspondientes por antigüedad para `agente` en `periodo`: lee el
    snapshot congelado (PeriodoLicenciaAgente) si ya existe; si no, hace un
    fallback de SOLO LECTURA (no crea nada) al cálculo en vivo, para poder mostrar
    una estimación antes de que exista snapshot (el snapshot recién se crea desde
    `LicenciaPermiso.clean()`, al guardar la primera licencia contra ese período)."""
    snapshot = PeriodoLicenciaAgente.objects.filter(
        periodolicenciaagente_agente=agente, periodolicenciaagente_periodo=periodo,
    ).first()
    if snapshot:
        return snapshot.periodolicenciaagente_dias_correspondientes
    return dias_licencia_ordinaria_correspondientes(agente, anio_periodo)


def balance_tipo(agente, tipo, anio):
    """{correspondientes, usados, disponibles} para `tipo` en `anio`.
    `correspondientes`/`disponibles` quedan en `None` cuando el tope no es fijo.

    Para "Anual Proporcional" (Art. 10), `correspondientes` es el cupo de la Licencia
    Anual Ordinaria del MISMO período (`anio`, comparte pozo con "Anual") que
    todavía no esté comprometido por licencias "Anual" ya registradas contra ese
    período (los adelantos de este mismo `anio` se restan después, vía `usados`, con
    la fórmula genérica de `disponibles`)."""
    if tipo.tipolicenciapermiso_categoria == "LOR" and tipo.tipolicenciapermiso_nombre == LICENCIA_ANUAL_ORDINARIA_NOMBRE:
        categoria, anio_periodo = periodo_objetivo(tipo.tipolicenciapermiso_nombre, anio)
        periodo = get_periodo(categoria, anio_periodo)
        correspondientes = _cupo_periodo(agente, periodo, anio_periodo) if periodo else dias_licencia_ordinaria_correspondientes(agente, anio_periodo)
    elif tipo.tipolicenciapermiso_categoria == "LOR" and tipo.tipolicenciapermiso_nombre == LICENCIA_ANUAL_ADELANTADA_NOMBRE:
        categoria, anio_periodo = periodo_objetivo(tipo.tipolicenciapermiso_nombre, anio)
        periodo = get_periodo(categoria, anio_periodo)
        cupo_periodo = _cupo_periodo(agente, periodo, anio_periodo) if periodo else dias_licencia_ordinaria_correspondientes(agente, anio_periodo)
        tipo_anual = _tipo_anual_ordinaria()
        usado_periodo = _cantidad_registrada_periodo(agente, tipo_anual, periodo) if (tipo_anual and periodo) else 0
        correspondientes = max(cupo_periodo - usado_periodo, 0)
    elif tipo.tipolicenciapermiso_tope_cantidad is not None and tipo.tipolicenciapermiso_tope_periodo == "ANI":
        correspondientes = tipo.tipolicenciapermiso_tope_cantidad
    else:
        correspondientes = None

    usados = dias_usados(agente, tipo, anio)
    disponibles = (correspondientes - usados) if correspondientes is not None else None

    return {
        "tipo": tipo,
        "correspondientes": correspondientes,
        "usados": usados,
        "disponibles": disponibles,
    }


def resumen_agente(agente, anio):
    """Balance de todos los tipos activos para el agente, en el año dado."""
    tipos = TipoLicenciaPermiso.objects.filter(tipolicenciapermiso_activo=True)
    return [balance_tipo(agente, tipo, anio) for tipo in tipos]


def periodo_anual_vigente(hoy=None):
    """Año del período de Licencia Anual Ordinaria que se está gozando a la fecha `hoy`:
    el último PeriodoLicencia LOR_ANUAL ya abierto (apertura <= hoy). Si no hay ninguno
    cargado, aplica la regla de la ley (el período <año> abre el 15/12/<año>)."""
    hoy = hoy or date.today()
    periodo = PeriodoLicencia.objects.filter(
        periodolicencia_categoria="LOR_ANUAL", periodolicencia_apertura__lte=hoy,
    ).order_by("-periodolicencia_anio").first()
    if periodo:
        return periodo.periodolicencia_anio
    return hoy.year if hoy >= date(hoy.year, 12, 15) else hoy.year - 1


def disponibles_agente(agente, anio, tipo_anual=None, tipo_invierno=None):
    """Días de licencia disponibles del agente para el reporte por oficina:
    {"anual", "invierno"} (balances de balance_tipo del período `anio`, o None si el tipo
    no existe) y "saldo_cortes" (días restantes de cortes aún no vencidos)."""
    hoy = date.today()
    saldo_cortes = sum(
        corte.dias_restantes for corte in saldos_pendientes_agente(agente)
        if corte.cortelicencia_fecha_vencimiento >= hoy
    )
    return {
        "anual": balance_tipo(agente, tipo_anual, anio) if tipo_anual else None,
        "invierno": balance_tipo(agente, tipo_invierno, anio) if tipo_invierno else None,
        "saldo_cortes": saldo_cortes,
    }


def tipo_anual_invierno():
    """(tipo Anual Ordinaria, tipo Anual de Invierno); cualquiera puede ser None."""
    invierno = TipoLicenciaPermiso.objects.filter(
        tipolicenciapermiso_categoria="LOR", tipolicenciapermiso_nombre=LICENCIA_ANUAL_INVIERNO_NOMBRE,
    ).first()
    return _tipo_anual_ordinaria(), invierno
