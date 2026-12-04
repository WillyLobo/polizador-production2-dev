import logging
import re
import unicodedata
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from personalizador.licencias import (
    LICENCIA_ANUAL_ADELANTADA_NOMBRE, LICENCIA_ANUAL_ORDINARIA_NOMBRE,
    LICENCIA_IMPORTADA_MOTIVO_PREFIJO, LICENCIA_REGISTRO_MOTIVO_PREFIJO as TAG,
    LICENCIAS_IMPORTADAS_PREFIJOS, get_periodo,
)
from personalizador.models import Agente, LicenciaPermiso, TipoLicenciaPermiso

logger = logging.getLogger(__name__)

DEFAULT_PATH = settings.BASE_DIR.parent / "env" / ".snipets" / "registro_licencias.xlsx"

# Jornada laboral estandar del organismo (6:30 hs), para pasar a horas los tipos
# con unidad HS (Art. 50 inc. 4), que el registro trae como dias completos. Mismo
# criterio que importar_control_licencias.
HORAS_POR_JORNADA = 6.5

ENCABEZADO = ("NOMBRE", "ID", "TIPO DE PERMISO")

# Rotulo de "Tipo de permiso" del registro (normalizado con _clave) -> clave natural
# (categoria, nombre) de TipoLicenciaPermiso. "L.O.A <año>" y "Art 52 53" se
# resuelven aparte (ver _resolver_tipo) porque dependen de la fila/agente.
MAPEO_TIPOS = {
    "LICENCIA ANUAL INVIERNO": ("LOR", "Anual de Invierno"),
    "MOTIVOS SALUD 14A": ("LOR", "Motivos de Salud (Enfermedad o lesión común)"),
    "MOTIVOS SALUD 14B": ("LOR", "Motivos de Salud (Enfermedad prolongada o lesión grave)"),
    "MOTIVOS SALUD 14C": ("LOR", "Motivos de Salud (Accidente de trabajo o enfermedad ocupacional)"),
    "MOTIVOS SALUD 14D": ("LOR", "Motivos de Salud (Atención de familiar enfermo)"),
    "MOTIVOS SALUD 14E": ("LOR", "Motivos de Salud (Enfermedad o lesión grave de familiar)"),
    # "Maternidad Art. 13 A" en la hoja de Motivos de Salud de control_licencias.xlsx.
    "MOTIVOS SALUD 13 A": ("LOR", "Maternidad o Gravidez"),
    "PERMISO DE MATERNIDAD": ("LOR", "Maternidad o Gravidez"),
    "ART 50 INC1 FALLECIMIENTO": ("PER", "Fallecimiento de Familiar"),
    "PERMISO POR DEFUNCION": ("PER", "Fallecimiento de Familiar"),
    "ART 50 INC2 SINIESTROS O HECHOS": ("PER", "Siniestro o Hecho de Extrema Gravedad"),
    "ART 50 INC3 DONACION DE SANGRE": ("PER", "Donación de Sangre"),
    "ART 50 INC4 RAZONES PARTICULARES": ("PER", "Razones Particulares"),
    "ART 50 INC8 NATALICIO": ("PER", "Natalicio del Agente"),
    "ART 50 INC10 CITACION LEGAL": ("PER", "Citación Legal con Acreditación de Comparecencia"),
    "ART 50 INC11 FLIAR INCAPACITADO": ("PER", "Atención a Familiar Incapacitado o Discapacitado"),
    "ART 54 INCB NIETO": ("PER", "Adopción (nieto)"),
    "PATERNIDAD AGENTE VARON(ART 54)": ("LEX", "Nacimiento"),
    "PERMISO EXAMEN ART. 36": ("LEX", "Permiso por Exámenes"),
    "LICENCIA MATRIMONIO": ("LEX", "Matrimonio"),
    "LICENCIA DEPORTIVA (ART 42)": ("LEX", "Actividades Deportivas"),
    "LICENCIA POR ESTUDIO ART 32": ("LEX", "Estudios de Interés General"),
}

# Rotulos que no son licencias/permisos de la Ley 645-A y se ignoran a proposito
# (solo se cuentan en el resumen, no generan aviso).
NO_IMPORTAR = {
    "COMISION DE SERVICIOS": "comision de servicio (se gestiona en secretariador)",
    "PLANILLA PRESTAC SERVICIOS": "planilla mensual de prestacion de servicios",
}

RE_LOA = re.compile(r"^L\.?O\.?A\.? *(\d{4})$")
CLAVE_ART_52_53 = "ART 52 53"

# Hojas de control_licencias.xlsx cuyo contenido (totales sinteticos al 1/1) describe
# las mismas licencias que este registro trae dia a dia: para los agentes presentes en
# el registro, esos sinteticos se anulan para no contar dos veces los mismos dias.
HOJAS_REEMPLAZADAS = ("L.O.A. 2025", "MOTIVOS DE SALUD 2026")
NOTA_REEMPLAZO = "[Anulado: reemplazado por el detalle de registro_licencias.xlsx]"


def _clave(raw):
    """Mayusculas, sin tildes, espacios colapsados: los rotulos del registro traen
    espacios dobles/iniciales inconsistentes (ej. ' PLANILLA ...', 'Motivos  Salud')."""
    texto = unicodedata.normalize("NFKD", " ".join(str(raw or "").split()).upper())
    return "".join(c for c in texto if not unicodedata.combining(c))


def _parse_fecha(raw):
    if isinstance(raw, date):
        return raw
    return date.fromisoformat(str(raw).strip()[:10])


def _dias_habiles(desde, hasta):
    """Lunes a viernes entre ambas fechas inclusive (no hay tabla de feriados)."""
    return sum(1 for i in range((hasta - desde).days + 1) if (desde + timedelta(days=i)).weekday() < 5)


def _cantidad(tipo, desde, hasta):
    unidad = tipo.tipolicenciapermiso_unidad
    if unidad == "DH":
        return _dias_habiles(desde, hasta)
    if unidad == "HS":
        return round(_dias_habiles(desde, hasta) * HORAS_POR_JORNADA)
    return (hasta - desde).days + 1


class Command(BaseCommand):
    help = (
        "Importa el registro de licencias exportado por el sistema de asistencia de RRHH "
        "(registro_licencias.xlsx: una fila por licencia con Nombre, ID=DNI, Tipo de permiso, "
        "fechas de inicio/fin y Comentario). Matchea el agente por DNI, traduce el rotulo a "
        "TipoLicenciaPermiso (ver MAPEO_TIPOS) y crea un LicenciaPermiso por fila con "
        f"licenciapermiso_motivo empezando con '{TAG}' (re-ejecutable: actualiza por "
        "agente+tipo+fecha_desde+prefijo en vez de duplicar). 'L.O.A <N>' va al PeriodoLicencia "
        "LOR_ANUAL <N>: como 'Anual' si empieza en o despues de la apertura de ese periodo, y "
        "si no como 'Anual Proporcional' (adelanto Art. 10); si el periodo que resuelve el "
        "modelo para esa fecha no es <N>, la fila queda como aviso. Saltea las filas que se superponen "
        "con una licencia cargada a mano del mismo agente, y anula los totales sinteticos de "
        f"control_licencias.xlsx de las hojas {', '.join(HOJAS_REEMPLAZADAS)} para los agentes "
        "presentes en el registro (mismos dias, ahora con fecha real). Cada registro pasa por "
        "LicenciaPermiso.full_clean(); los rechazos, rotulos sin tipo y comentarios de corte "
        "quedan en un xlsx de avisos para revision manual."
    )

    def add_arguments(self, parser):
        parser.add_argument("--file", default=str(DEFAULT_PATH), help="Ruta al xlsx a importar (default: %(default)s)")
        parser.add_argument("--dry-run", action="store_true", help="No guarda cambios en la base de datos, solo informa.")
        parser.add_argument(
            "--errores-file", default=None,
            help="Ruta del xlsx de avisos (default: el archivo de entrada con sufijo '_errores').",
        )

    def handle(self, *args, **options):
        import openpyxl

        path = options["file"]
        dry_run = options["dry_run"]
        self.verbosity = options["verbosity"]
        try:
            wb = openpyxl.load_workbook(path, data_only=True)
        except FileNotFoundError:
            raise CommandError(f"No se encontro el archivo: {path}")
        ws = wb.active

        filas, encabezado = self._leer_filas(ws)
        self.stats = defaultdict(int)
        self.avisos = []
        self._tipos = {
            (t.tipolicenciapermiso_categoria, t.tipolicenciapermiso_nombre): t
            for t in TipoLicenciaPermiso.objects.all()
        }

        dnis = {f["dni"] for f in filas if f["dni"] is not None}
        agentes = {int(a.dni): a for a in Agente.objects.filter(dni__in=dnis).select_related("sexo")}

        with transaction.atomic():
            self._anular_sinteticos(agentes.values())

            items = []
            for fila in filas:
                item = self._preparar(fila, agentes)
                if item:
                    items.append(item)

            # Las "Anual" primero y despues los adelantos Art. 10 en orden cronologico:
            # la validacion de cupo del Art. 10 depende de lo ya registrado.
            items.sort(key=lambda i: (i["tipo"].tipolicenciapermiso_nombre == LICENCIA_ANUAL_ADELANTADA_NOMBRE, i["desde"]))
            for item in items:
                self._guardar(item)

            if dry_run:
                transaction.set_rollback(True)

        self._resumen(dry_run)
        if self.avisos:
            ruta = options["errores_file"] or str(Path(path).with_name(f"{Path(path).stem}_errores.xlsx"))
            self._exportar_avisos(encabezado, ruta)
            self.stdout.write(self.style.NOTICE(f"Filas con avisos exportadas a: {ruta}"))

    # --- lectura ---

    def _leer_filas(self, ws):
        """Busca la fila de encabezado (el export trae varias filas de titulo arriba)
        y devuelve las filas de datos como dicts, con su numero de fila del xlsx."""
        fila_encabezado = None
        for n, row in enumerate(ws.iter_rows(max_row=30, values_only=True), start=1):
            if tuple(_clave(v) for v in row[:3]) == ENCABEZADO:
                fila_encabezado, encabezado = n, list(row)
                break
        if fila_encabezado is None:
            raise CommandError(f"No se encontro el encabezado {ENCABEZADO} en las primeras 30 filas.")

        filas = []
        for n, row in enumerate(ws.iter_rows(min_row=fila_encabezado + 1, values_only=True), start=fila_encabezado + 1):
            if not any(row):
                continue
            digitos = re.sub(r"\D", "", str(row[1] or ""))
            comentario = (str(row[5]).strip() if row[5] is not None else "")
            filas.append({
                "n": n, "raw": row, "nombre": row[0], "dni": int(digitos) if digitos else None,
                "rotulo": row[2], "desde_raw": row[3], "hasta_raw": row[4],
                "comentario": "" if comentario == "-" else comentario,
            })
        return filas, encabezado

    def _aviso(self, fila, msg, silencioso=False):
        self.avisos.append({"fila": fila, "msg": msg, "silencioso": silencioso})

    # --- reemplazo de sinteticos de control_licencias.xlsx ---

    def _anular_sinteticos(self, agentes):
        hojas = Q.create(
            [("licenciapermiso_motivo__contains", f"hoja '{h}'") for h in HOJAS_REEMPLAZADAS], connector=Q.OR,
        )
        sinteticos = LicenciaPermiso.objects.filter(
            hojas, licenciapermiso_agente__in=list(agentes), licenciapermiso_anulada=False,
            licenciapermiso_motivo__startswith=LICENCIA_IMPORTADA_MOTIVO_PREFIJO,
        )
        for licencia in sinteticos:
            licencia.licenciapermiso_anulada = True
            licencia.licenciapermiso_motivo = f"{licencia.licenciapermiso_motivo} {NOTA_REEMPLAZO}"
            # save() directo, sin full_clean(): solo se marca la anulacion de un dato
            # historico, no se revalida contra las reglas actuales.
            licencia.save(update_fields=["licenciapermiso_anulada", "licenciapermiso_motivo"])
            self.stats["sinteticos_anulados"] += 1

    # --- traduccion de cada fila ---

    def _resolver_tipo(self, fila, agente, desde):
        """(tipo, anio_periodo_anual) o (None, motivo_de_salteo). anio_periodo_anual
        solo se completa para 'L.O.A <N>' (el PeriodoLicencia LOR_ANUAL al que va)."""
        clave = _clave(fila["rotulo"])

        match = RE_LOA.match(clave)
        if match:
            anio = int(match.group(1))
            periodo = get_periodo("LOR_ANUAL", anio)
            if periodo is None:
                return None, f"no existe el PeriodoLicencia 'Anual {anio}'"
            apertura = periodo.periodolicencia_apertura or date(anio, 12, 15)
            nombre = LICENCIA_ANUAL_ORDINARIA_NOMBRE if desde >= apertura else LICENCIA_ANUAL_ADELANTADA_NOMBRE
            return self._tipos.get(("LOR", nombre)), anio

        if clave == CLAVE_ART_52_53:
            sexo = _clave(agente.sexo.generoagente_nombre)
            if sexo == "FEMENINO":
                return self._tipos.get(("LEX", "Examen de Papanicolau y/o Mamografía")), None
            if sexo == "MASCULINO":
                return self._tipos.get(("LEX", "Exámenes de Control PSA")), None
            return None, f"'Art 52 53' ambiguo para un agente de sexo '{agente.sexo}'"

        if clave in MAPEO_TIPOS:
            tipo = self._tipos.get(MAPEO_TIPOS[clave])
            if tipo is None:
                return None, f"no existe el TipoLicenciaPermiso {MAPEO_TIPOS[clave]} en el catalogo"
            return tipo, None

        return None, f"tipo de permiso '{fila['rotulo']}' sin equivalente en el catalogo"

    def _preparar(self, fila, agentes):
        desc = f"'{fila['nombre']}' ({fila['dni']})"
        clave = _clave(fila["rotulo"])
        if clave in NO_IMPORTAR:
            self.stats[f"ignorado: {NO_IMPORTAR[clave]}"] += 1
            return None

        agente = agentes.get(fila["dni"])
        if agente is None:
            self.stats["agente_no_encontrado"] += 1
            self._aviso(fila, f"{desc}: no hay Agente con ese DNI.")
            return None

        try:
            desde, hasta = _parse_fecha(fila["desde_raw"]), _parse_fecha(fila["hasta_raw"])
        except (TypeError, ValueError):
            self.stats["fecha_invalida"] += 1
            self._aviso(fila, f"{desc}: fechas invalidas ({fila['desde_raw']!r} - {fila['hasta_raw']!r}).")
            return None

        tipo, extra = self._resolver_tipo(fila, agente, desde)
        if tipo is None:
            self.stats["sin_tipo"] += 1
            self._aviso(fila, f"{desc}: {extra}, fila salteada.")
            return None

        if "CORTE" in _clave(fila["comentario"]):
            self.stats["comentario_corte"] += 1
            self._aviso(fila, f"{desc}: el comentario menciona un corte, cargar el CorteLicencia a mano.", silencioso=True)

        return {
            "fila": fila, "desc": desc, "agente": agente, "tipo": tipo, "desde": desde, "hasta": hasta,
            "anio_periodo": extra, "cantidad": _cantidad(tipo, desde, hasta),
        }

    # --- guardado ---

    def _superpuesta_manual(self, item):
        """Licencia no importada (cargada a mano) y vigente del mismo agente que se
        superpone en fechas con la fila: se respeta la carga manual."""
        no_importada = ~Q.create(
            [("licenciapermiso_motivo__startswith", p) for p in LICENCIAS_IMPORTADAS_PREFIJOS], connector=Q.OR,
        )
        return LicenciaPermiso.objects.filter(
            no_importada | Q(licenciapermiso_motivo__isnull=True),
            licenciapermiso_agente=item["agente"], licenciapermiso_anulada=False,
            licenciapermiso_fecha_desde__lte=item["hasta"],
        ).filter(
            Q(licenciapermiso_fecha_hasta__gte=item["desde"])
            | Q(licenciapermiso_fecha_hasta__isnull=True, licenciapermiso_fecha_desde__gte=item["desde"])
        ).select_related("licenciapermiso_tipo").first()

    def _guardar(self, item):
        fila, tipo = item["fila"], item["tipo"]
        manual = self._superpuesta_manual(item)
        if manual:
            self.stats["superpuesta_manual"] += 1
            self._aviso(fila, (
                f"{item['desc']}: se superpone con la licencia cargada a mano '{manual.licenciapermiso_tipo.tipolicenciapermiso_nombre}' "
                f"del {manual.licenciapermiso_fecha_desde} (pk={manual.pk}), no se importa."
            ), silencioso=True)
            return

        motivo = f"{TAG} {' '.join(str(fila['rotulo']).split())}" + (f". {fila['comentario']}" if fila["comentario"] else "")
        existente = LicenciaPermiso.objects.filter(
            licenciapermiso_agente=item["agente"], licenciapermiso_tipo=tipo,
            licenciapermiso_fecha_desde=item["desde"], licenciapermiso_motivo__startswith=TAG,
        ).first()
        if existente:
            sin_cambios = (
                existente.licenciapermiso_fecha_hasta == item["hasta"]
                and existente.licenciapermiso_cantidad == item["cantidad"]
                and existente.licenciapermiso_motivo == motivo
            )
            if sin_cambios:
                self.stats["sin_cambios"] += 1
                return
            licencia = existente
        else:
            licencia = LicenciaPermiso(
                licenciapermiso_agente=item["agente"], licenciapermiso_tipo=tipo,
                licenciapermiso_fecha_desde=item["desde"], licenciapermiso_fecha_otorgamiento=item["desde"],
            )
        licencia.licenciapermiso_fecha_hasta = item["hasta"]
        licencia.licenciapermiso_cantidad = item["cantidad"]
        licencia.licenciapermiso_motivo = motivo

        try:
            licencia.full_clean()
        except ValidationError as exc:
            self.stats["rechazados"] += 1
            mensajes = "; ".join(exc.messages)
            self._aviso(fila, f"{item['desc']}: {tipo.tipolicenciapermiso_nombre} {item['desde']} (cantidad={item['cantidad']}) rechazada: {mensajes}")
            return

        # clean() resolvio el periodo a partir de la fecha; si no es el del rotulo
        # "L.O.A <N>" (ej. una L.O.A 2025 gozada despues de que abrio el periodo 2026)
        # el registro no es coherente y queda para revision manual.
        periodo = licencia.licenciapermiso_periodo
        if item["anio_periodo"] and periodo.periodolicencia_anio != item["anio_periodo"]:
            self.stats["rechazados"] += 1
            self._aviso(fila, (
                f"{item['desc']}: '{fila['rotulo']}' del {item['desde']} corresponde al periodo "
                f"{periodo}, no al del rotulo; no se importa."
            ))
            return

        # Se guarda tambien en dry-run (el rollback de handle() lo deshace): la
        # validacion de cupo del Art. 10 depende de lo ya guardado antes.
        licencia.save()
        self.stats["actualizados" if existente else "creados"] += 1

    # --- salida ---

    def _resumen(self, dry_run):
        s = self.stats
        self.stdout.write("")
        if dry_run:
            self.stdout.write(self.style.NOTICE("Modo dry-run: no se guardo ningun cambio en la base de datos."))
        self.stdout.write(self.style.MIGRATE_HEADING("Resumen:"))
        self.stdout.write(self.style.SUCCESS(f"    LicenciaPermiso creadas: {s['creados']}"))
        self.stdout.write(self.style.SUCCESS(f"    LicenciaPermiso actualizadas: {s['actualizados']}"))
        self.stdout.write(f"    LicenciaPermiso sin cambios: {s['sin_cambios']}")
        self.stdout.write(f"    Totales sinteticos de control_licencias.xlsx anulados: {s['sinteticos_anulados']}")
        for clave in sorted(k for k in s if k.startswith("ignorado: ")):
            self.stdout.write(f"    Filas ignoradas ({clave[10:]}): {s[clave]}")
        self.stdout.write(self.style.WARNING(f"    Filas superpuestas con licencias cargadas a mano (salteadas): {s['superpuesta_manual']}"))
        self.stdout.write(self.style.WARNING(f"    Filas sin tipo equivalente: {s['sin_tipo']}"))
        self.stdout.write(self.style.WARNING(f"    Filas sin Agente (DNI): {s['agente_no_encontrado']}"))
        self.stdout.write(self.style.WARNING(f"    Filas con fechas invalidas: {s['fecha_invalida']}"))
        self.stdout.write(self.style.WARNING(f"    Rechazadas por validacion del modelo: {s['rechazados']}"))
        self.stdout.write(self.style.WARNING(f"    Comentarios que mencionan un corte (revisar a mano): {s['comentario_corte']}"))

        visibles = [a for a in self.avisos if not a["silencioso"]]
        if visibles and self.verbosity >= 2:
            self.stdout.write("")
            self.stdout.write(self.style.MIGRATE_HEADING(f"Avisos ({len(visibles)}):"))
            for aviso in visibles:
                self.stdout.write(f"    fila {aviso['fila']['n']}: {self.style.WARNING(aviso['msg'])}")

    def _exportar_avisos(self, encabezado, ruta):
        """Una fila por fila del registro con avisos: las columnas originales + fila
        del xlsx + avisos concatenados."""
        import openpyxl
        from openpyxl.styles import Font

        por_fila = defaultdict(list)
        filas = {}
        for aviso in self.avisos:
            por_fila[aviso["fila"]["n"]].append(aviso["msg"])
            filas[aviso["fila"]["n"]] = aviso["fila"]["raw"]

        wb = openpyxl.Workbook()
        hoja = wb.active
        hoja.title = "Avisos"
        hoja.append([*(encabezado[:6]), "Fila xlsx", "Avisos"])
        for celda in hoja[1]:
            celda.font = Font(bold=True)
        for n in sorted(por_fila):
            hoja.append([*(filas[n][:6]), n, "; ".join(por_fila[n])])
        hoja.auto_filter.ref = hoja.dimensions
        wb.save(ruta)
