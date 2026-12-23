import os
import re
from django.db import models
from django.db.models import Q
from django.core.exceptions import ValidationError
from simple_history.models import HistoricalRecords
from core.history import M2MHistoricalRecords
from django.core.validators import MinValueValidator
from django.contrib.auth.models import AbstractUser
from django.utils import timezone
from django.urls import reverse
from django.utils.functional import cached_property
from core.validators import FileValidator, CuitValidator
from dateutil.relativedelta import relativedelta
from uuid_utils import compat
from personalizador.instrumentos import CAMPO_POR_TIPO, CONCEPTO_CHOICES, CONCEPTOS, CONCEPTOS_POR_CLAVE, TIPO_LABELS, tipo_heredado, url_documento

class ConcatOp(models.Func):
    arg_joiner = " || "
    function = None
    output_field = models.TextField()
    template = "%(expressions)s"

def abreviatura_default_por_sexo(sexo):
    """Sr./Sra. según GeneroAgente, usado como default cuando no se carga
    una abreviatura explícita (mismo criterio Masculino/Femenino que ya se
    usa en el resto del código para "el"/"la")."""
    return "Sr." if sexo.generoagente_nombre == "Masculino" else "Sra."

class HistorialDeCarga(models.Model):
    """Base de los historiales del organigrama (unidades, oficinas, agentes y designaciones):
    cada registro guarda la carga por instrumento en la que se hizo, si la hubo. Su fecha de
    vigencia es desde cuando rige el cambio; history_date sigue siendo cuando se cargo."""
    history_carga = models.ForeignKey(
        "personalizador.CargaOrganigrama", verbose_name="Carga por instrumento",
        on_delete=models.PROTECT, related_name="+", blank=True, null=True,
    )

    class Meta:
        abstract = True


class CustomUser(AbstractUser):
    first_name = models.CharField("Nombre", max_length=128)
    last_name = models.CharField("Apellido", max_length=128)
    usuario_dni = models.DecimalField(
        "DNI:", max_digits=9, decimal_places=0,
         validators=[MinValueValidator(0)],
         unique=True,
         null=True,
         blank=True
         )
    # --- Vinculo con el Active Directory del IPDUV ---
    # El username de polizador casi nunca coincide con la cuenta de red: de 29
    # usuarios activos, 13 tienen apodos ("Fali", "Rocco26") o hasta direcciones
    # personales de correo (ver "manage.py auditar_usuarios_ad"). En vez de
    # adivinar el mapeo o renombrar a la gente, cada usuario vincula su propia
    # cuenta desde core/views_vincular_ad.py: entra como siempre y escribe sus
    # credenciales de red, y el bind contra el AD prueba que las dos identidades
    # son suyas. Aca se guarda el sAMAccountName que devolvio el AD, no lo que
    # el usuario tipeo.
    #
    # unique con null=True (no blank=""): Postgres permite muchos NULL bajo una
    # restriccion unica pero un solo "", asi que con cadena vacia el segundo
    # usuario sin vincular reventaria.
    ad_username = models.CharField(
        "Usuario de red (AD)", max_length=150, unique=True, null=True, blank=True,
        help_text="sAMAccountName confirmado contra el Active Directory del IPDUV.",
    )
    ad_vinculado_en = models.DateTimeField("Vinculado el", null=True, blank=True)
    # Salida para quien no tiene cuenta de red: sin esto la vinculacion seria un
    # muro para esa gente. Marca al usuario para que un administrador lo revise,
    # en vez de insistirle en cada login.
    ad_sin_cuenta_red = models.BooleanField("Declara no tener cuenta de red", default=False)

    usuario_history = M2MHistoricalRecords(m2m_fields=["groups", "user_permissions"])

    @property
    def solo_ldap(self):
        """El usuario ya no tiene contrasena local: su unica via de entrada es la
        cuenta de red. Es el estado en el que lo deja
        "manage.py retirar_password_local".

        Tener ad_username no alcanza: durante la transicion mucha gente esta
        vinculada y todavia conserva su contrasena de polizador, y a esa gente el
        cambio de contrasena le tiene que seguir funcionando como siempre. Lo que
        hay que bloquear es volver a abrir la puerta local despues de haberla
        cerrado, porque eso anularia el sentido de cerrarla: que desactivar a
        alguien en el AD le quite el acceso.
        """
        return bool(self.ad_username) and not self.has_usable_password()

# Tipos de los instrumentos heredados (columnas de texto de Agente, ver instrumentos.py).
INSTRUMENTO_TIPO = (
    ("RES", "Resolución"),
    ("DEC", "Decreto"),
    ("DIS", "Disposición"),
)

class Agente(models.Model):
    class Meta:
        verbose_name = "Agente"
        verbose_name_plural = "Agentes"
        ordering = ("agente_apellidos","agente_nombres")
        constraints = [
            # Retirado/jubilado/fallecido son excluyentes con activo (no entre si).
            models.CheckConstraint(
                condition=~(Q(activo=True) & (Q(retirado=True) | Q(jubilado=True) | Q(fallecido=True))),
                name="agente_activo_excluye_baja",
            ),
        ]

    agente_usuario = models.OneToOneField(CustomUser, on_delete=models.CASCADE, blank=True, null=True)
    agente_nombres = models.CharField("Nombres", max_length=120)
    agente_apellidos = models.CharField("Apellidos", max_length=120)
    agente_nombreyapellido = models.GeneratedField(
        expression=ConcatOp(models.F("agente_nombres"), models.Value(" "), models.F("agente_apellidos")),
        output_field=models.CharField("Nombre y Apellido", max_length=256, editable=False),
        db_persist=True
    )
    agente_apellidoynombre_coma = models.GeneratedField(
        expression=ConcatOp(models.F("agente_apellidos"), models.Value(", "), models.F("agente_nombres")),
        output_field=models.CharField("Apellido y Nombres", max_length=256, editable=False),
        db_persist=True
    )
    n_legajo = models.IntegerField("Numero de legajo", blank=True, null=True)
    # Datos Personales
    sexo = models.ForeignKey("GeneroAgente", on_delete=models.CASCADE)
    abreviatura = models.CharField("Abreviatura", max_length=10, blank=True, null=True, help_text="Sr./Sra.")
    telefono = models.CharField("Telefono", max_length=20, blank=True, null=True)
    email = models.EmailField("Email", blank=True,null=True)
    titulo_profesional = models.ManyToManyField("TituloProfesional", blank=True)
    matricula = models.CharField("Matricula Profesional", max_length=10, blank=True, null=True)
    dni = models.DecimalField("DNI:", max_digits=9, decimal_places=0, unique=True, validators=[MinValueValidator(0)])
    cuil = models.CharField("CUIT", max_length=13, validators=[CuitValidator()])
    fecha_nacimiento = models.DateField("Fecha de Nacimiento", blank=True, null=True)
    # Datos Dependencia
    fecha_ingreso = models.DateField("Fecha de Ingreso", blank=True, null=True)
    fecha_pase_a_planta = models.DateField("Fecha de pase a planta permanente", blank=True, null=True) # fecha utilizada para el computo de antiguedad.
    # Instrumentos legales: filas de AgenteInstrumento (varias por concepto), ver
    # personalizador/instrumentos.py::CONCEPTOS. Las columnas de texto (n_decreto,
    # instrumento_*, ...) son datos heredados que todavia no se pudieron vincular: no se
    # editan desde el form y se vacian al vincularlas (comando vincular_instrumentos_agente).
    n_decreto = models.CharField(max_length=10, blank=True, null=True, editable=False, help_text="Dato heredado sin vincular: instrumento de pase a planta permanente")
    instrumento_bonificacion_tipo = models.CharField("Tipo de instrumento", max_length=3, choices=INSTRUMENTO_TIPO, blank=True, null=True, editable=False)
    instrumento_bonificacion = models.CharField(max_length=13, blank=True, null=True, editable=False, help_text="Dato heredado sin vincular: instrumento que aprueba la bonificacion por titulo")
    porcentaje_bonificacion = models.DecimalField(max_digits=5, decimal_places=2, blank=True, null=True)
    instrumento_contrato_de_servicio_tipo = models.CharField("Tipo de instrumento", max_length=3, choices=INSTRUMENTO_TIPO, blank=True, null=True, editable=False)
    instrumento_contrato_de_servicio = models.CharField(max_length=13, blank=True, null=True, editable=False, help_text="Dato heredado sin vincular: instrumento que aprueba el contrato de servicio")
    categoria = models.ForeignKey("Categoria", on_delete=models.CASCADE, blank=True, null=True)
    denominacion_cargo = models.ForeignKey("DenominacionCargo", related_name="agente_denominacion_cargo", on_delete=models.CASCADE, blank=True, null=True)
    cargo_interno = models.ForeignKey(
        "Oficina", verbose_name="Designación Temporal", related_name="agente_designacion_temporal",
        on_delete=models.PROTECT, blank=True, null=True,
        help_text="Oficina a la que el agente esta designado transitoriamente, distinta de su oficina habitual.",
    )
    instrumento_cargo_interno_tipo = models.CharField("Tipo de instrumento", max_length=3, choices=INSTRUMENTO_TIPO, blank=True, null=True, editable=False)
    instrumento_cargo_interno = models.CharField("Instrumento de designación temporal", max_length=13, blank=True, null=True, editable=False, help_text="Dato heredado sin vincular: instrumento de designación temporal")
    apartado = models.ForeignKey("ApartadoCargo", on_delete=models.CASCADE, blank=True, null=True)
    ceic = models.ForeignKey("CEIC", on_delete=models.CASCADE, blank=True, null=True)
    grupo = models.ForeignKey("GrupoCargo", on_delete=models.CASCADE, blank=True, null=True)
    activdad_central = models.CharField(max_length=1, default="1")
    actividad_especifica = models.ForeignKey("ActividadEspecifica", on_delete=models.CASCADE, blank=True, null=True)
    oficina = models.ForeignKey("Oficina", on_delete=models.PROTECT, blank=True, null=True)
    n_decreto_transferencia_definitiva = models.CharField(max_length=10, blank=True, null=True, editable=False, help_text="Dato heredado sin vincular: decreto de transferencia definitiva")
    domicilio_direccion = models.CharField("Dirección", max_length=500, blank=True, null=True)
    domicilio_barrio = models.CharField("Barrio", max_length=300, blank=True, null=True)
    domicilio_localidad = models.ForeignKey("carga.Localidad", on_delete=models.CASCADE, blank=True, null=True)
    domicilio_provincia = models.ForeignKey("carga.Provincia", on_delete=models.CASCADE, blank=True, null=True)
    # Instrumentos de aportes heredados (texto). La antigüedad reconocida (años/meses/dias)
    # esta en cada AgenteInstrumento de aportes.
    aportes_ley_resolucion_tipo = models.CharField("Tipo de instrumento", max_length=3, choices=INSTRUMENTO_TIPO, blank=True, null=True, editable=False)
    aportes_ley_resolucion = models.CharField(max_length=13, blank=True, null=True, editable=False, help_text="Dato heredado sin vincular: instrumento que establece los aportes")
    aportes_anses = models.CharField(max_length=13, blank=True, null=True, editable=False, help_text="Dato heredado sin vincular: instrumento que establece los aportes")
    # FLAGS
    activo = models.BooleanField("Activo", default=True)
    retirado = models.BooleanField("Retirado", default=False, help_text="Excluyente con Activo")
    jubilado = models.BooleanField("Jubilado", default=False, help_text="Excluyente con Activo")
    fallecido = models.BooleanField("Fallecido", default=False, help_text="Excluyente con Activo")
    con_errores = models.BooleanField(
        "Con errores de carga", default=False,
        help_text="Se marca automaticamente al importar personal_gral.xlsx si la fila tuvo algun aviso.",
    )
    agente_verificado_contra_padron = models.BooleanField("Chequeado",default=False, help_text="Los datos fueron verificados contra el padrón electoral")
    agente_es_inpector_obra = models.BooleanField("Inspector de Obra",default=False, help_text="El agente es inspector de obra")
    agente_personal_transitorio = models.BooleanField("Personal Transitorio",default=False, help_text="Tildar si el agente es personal transitorio")
    agente_personal_de_gabinete = models.BooleanField("Personal de Gabinete",default=False, help_text="Tildar si el agente es personal de gabinete")
    ESCALAFON_CHOICES = (
        (1, "I"),
        (2, "II"),
        (3, "III"),
        (4, "IV"),
    )
    agente_escalafon = models.PositiveSmallIntegerField("Escalafón", choices=ESCALAFON_CHOICES, default=2, help_text="Escalafón (I-IV) usado para calcular el viático diario. Las autoridades del Directorio usan el escalafón configurado en Reglas de Cálculo de Viáticos, independientemente de este valor.")
    # Otros
    agente_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    agente_history = M2MHistoricalRecords(m2m_fields=[titulo_profesional], bases=[HistorialDeCarga])

    @property
    def edad(self):
        if not self.fecha_nacimiento:
            return None
        return relativedelta(timezone.localdate(), self.fecha_nacimiento).years

    @property
    def antiguedad(self):
        """Antigüedad total: años/meses/días desde fecha_ingreso hasta hoy, más los
        reconocidos por cada instrumento de aportes (Ley/Resolución y ANSES). Convención de
        cómputo de aportes: 30 días = 1 mes, 12 meses = 1 año.

        Usa instrumentos_legales.all() para aprovechar un prefetch_related (listados)."""
        if not self.fecha_ingreso:
            return None

        delta = relativedelta(timezone.localdate(), self.fecha_ingreso)
        anios, meses, dias = delta.years, delta.months, delta.days
        for fila in self.instrumentos_legales.all():
            anios += fila.anios
            meses += fila.meses
            dias += fila.dias

        meses += dias // 30
        dias %= 30
        anios += meses // 12
        meses %= 12

        return {"anios": anios, "meses": meses, "dias": dias}

    @cached_property
    def instrumentos(self):
        """{clave de concepto: {"label", "filas", "heredado", "heredado_tipo"}} para la ficha:
        filas son los AgenteInstrumento del concepto (con link al PDF o a la edicion de cada
        instrumento) y heredado, el texto viejo todavia sin vincular."""
        filas = {}
        for fila in self.instrumentos_legales.all():
            filas.setdefault(fila.concepto, []).append(fila)
        return {
            concepto.clave: {
                "label": concepto.label,
                "filas": filas.get(concepto.clave, []),
                "heredado": getattr(self, concepto.heredado),
                "heredado_tipo": dict(INSTRUMENTO_TIPO).get(tipo_heredado(self, concepto)),
            }
            for concepto in CONCEPTOS
        }

    @staticmethod
    def q_instrumentos_sin_vincular():
        """Q de los agentes con algun instrumento heredado (texto) todavia sin vincular."""
        q = Q()
        for concepto in CONCEPTOS:
            q |= Q(**{f"{concepto.heredado}__gt": ""})
        return q

    BAJAS = ("retirado", "jubilado", "fallecido")

    @property
    def bajas(self):
        """Etiquetas de los flags de baja marcados (ej. ["Jubilado", "Fallecido"])."""
        return [self._meta.get_field(flag).verbose_name for flag in self.BAJAS if getattr(self, flag)]

    def clean(self):
        super().clean()
        if self.activo and self.bajas:
            raise ValidationError({"activo": f"Un agente activo no puede estar marcado como {', '.join(self.bajas).lower()}."})
        # No se puede asignar una oficina dada de baja (si el agente ya estaba en ella, p. ej.
        # un jubilado en una oficina que despues se cerro, se la deja como estaba).
        anterior = Agente.objects.filter(pk=self.pk).values("oficina_id", "cargo_interno_id").first() if self.pk else {}
        for campo in ("oficina", "cargo_interno"):
            oficina = getattr(self, campo)
            if oficina is not None and not oficina.activo and (anterior or {}).get(f"{campo}_id") != oficina.pk:
                raise ValidationError({campo: f"La oficina '{oficina}' está dada de baja."})

    def __str__(self):
        if self.agente_personal_transitorio:
            return f"(C){self.agente_nombreyapellido} - DNI Nº{self.dni}"
        else:
            return f"{self.agente_nombreyapellido} - DNI Nº{self.dni}"

    def save(self, *args, **kwargs):
        if not self.abreviatura:
            self.abreviatura = abreviatura_default_por_sexo(self.sexo)
        super().save(*args, **kwargs)

class AgenteInstrumento(models.Model):
    """Instrumento legal de un Agente para un concepto (pase a planta, bonificacion, aportes...,
    ver personalizador/instrumentos.py::CONCEPTOS). Un agente puede tener varios por concepto.

    Apunta a lo sumo a un instrumento: Resolucion/Decreto del IPDUV (secretariador) o
    InstrumentoAgente (otros organismos). En los conceptos de aportes cada fila reconoce
    años/meses/dias de antigüedad, y puede no tener instrumento (tiempo reconocido cuyo
    respaldo todavia no se cargo)."""
    class Meta:
        verbose_name = "Instrumento legal del agente"
        verbose_name_plural = "Instrumentos legales del agente"
        ordering = ("agente", "concepto", "id")
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(resolucion__isnull=True, decreto__isnull=True)
                    | Q(resolucion__isnull=True, externo__isnull=True)
                    | Q(decreto__isnull=True, externo__isnull=True)
                ),
                name="agenteinstrumento_un_solo_instrumento",
            ),
        ]

    agente = models.ForeignKey(Agente, on_delete=models.CASCADE, related_name="instrumentos_legales")
    concepto = models.CharField("Concepto", max_length=30, choices=CONCEPTO_CHOICES)
    resolucion = models.ForeignKey("secretariador.InstrumentosLegalesResoluciones", verbose_name="Resolución", related_name="agentes_instrumentos", on_delete=models.PROTECT, blank=True, null=True)
    decreto = models.ForeignKey("secretariador.InstrumentosLegalesDecretos", verbose_name="Decreto", related_name="agentes_instrumentos", on_delete=models.PROTECT, blank=True, null=True)
    externo = models.ForeignKey("InstrumentoAgente", verbose_name="Instrumento externo", related_name="agentes_instrumentos", on_delete=models.PROTECT, blank=True, null=True)
    anios = models.PositiveIntegerField("Años reconocidos", default=0, blank=True)
    meses = models.PositiveIntegerField("Meses reconocidos", default=0, blank=True)
    dias = models.PositiveIntegerField("Días reconocidos", default=0, blank=True)
    agenteinstrumento_history = HistoricalRecords()

    @property
    def concepto_def(self):
        return CONCEPTOS_POR_CLAVE[self.concepto]

    @property
    def tipo(self):
        """RES/DEC/EXT del instrumento cargado, o None."""
        for tipo, campo in CAMPO_POR_TIPO.items():
            if getattr(self, f"{campo}_id"):
                return tipo
        return None

    @property
    def tipo_label(self):
        return TIPO_LABELS.get(self.tipo)

    @property
    def instrumento(self):
        tipo = self.tipo
        return getattr(self, CAMPO_POR_TIPO[tipo]) if tipo else None

    @cached_property
    def documento(self):
        """(url, es_pdf) del instrumento (ver instrumentos.url_documento), o (None, False)."""
        instrumento = self.instrumento
        return url_documento(instrumento) if instrumento else (None, False)

    @property
    def tiene_tiempo(self):
        return bool(self.anios or self.meses or self.dias)

    def clean(self):
        super().clean()
        concepto = CONCEPTOS_POR_CLAVE.get(self.concepto)
        if concepto is None:
            return
        cargados = [tipo for tipo, campo in CAMPO_POR_TIPO.items() if getattr(self, f"{campo}_id")]
        if len(cargados) > 1:
            raise ValidationError("Solo se puede vincular un instrumento legal por fila.")
        if cargados and cargados[0] not in concepto.tipos:
            raise ValidationError(f"{concepto.label}: no admite instrumentos de tipo {TIPO_LABELS[cargados[0]].lower()}.")
        if not concepto.con_tiempo:
            self.anios = self.meses = self.dias = 0
        if not cargados and not self.tiene_tiempo:
            mensaje = "Cargá el instrumento o los años/meses/días reconocidos." if concepto.con_tiempo else "Cargá el instrumento."
            raise ValidationError(mensaje)

    def __str__(self):
        instrumento = self.instrumento
        return f"{self.get_concepto_display()}: {instrumento if instrumento else 'sin instrumento'}"

def generate_name_instrumentoagente(instance, filename):
    numero = "".join(c if c.isalnum() else "-" for c in instance.instrumentoagente_numero)
    return os.path.join("instrumentosagentes/", f"{instance.instrumentoagente_tipo}-{numero}-{instance.instrumentoagente_uuid}.pdf")

class InstrumentoAgente(models.Model):
    """Instrumento legal de otro organismo (Disposiciones de la caja previsional, resoluciones
    de ANSES, decretos de otras jurisdicciones...) referenciado desde un Agente. Los
    instrumentos propios del IPDUV son InstrumentosLegalesResoluciones/Decretos
    (secretariador). La numeracion se guarda tal cual, como texto."""
    class Meta:
        verbose_name = "Instrumento Externo"
        verbose_name_plural = "Instrumentos Externos"
        ordering = ("instrumentoagente_tipo", "instrumentoagente_organismo", "instrumentoagente_numero")
        constraints = [
            models.UniqueConstraint(
                fields=["instrumentoagente_tipo", "instrumentoagente_organismo", "instrumentoagente_numero"],
                name="unique_instrumentoagente_1",
            ),
        ]

    TIPO = (
        ("DIS", "Disposición"),
        ("RES", "Resolución"),
        ("DEC", "Decreto"),
        ("OTR", "Otro"),
    )

    instrumentoagente_tipo = models.CharField("Tipo", max_length=3, choices=TIPO, default="DIS")
    instrumentoagente_organismo = models.CharField("Organismo", max_length=120, blank=True, default="", help_text="Organismo emisor (ej. ANSES, InSSSeP)")
    instrumentoagente_numero = models.CharField("Número", max_length=60, help_text="Numeración tal cual figura en el instrumento (ej. 5160/19)")
    instrumentoagente_fecha = models.DateField("Fecha", blank=True, null=True)
    instrumentoagente_descripcion = models.CharField("Descripción", max_length=600, blank=True, default="")
    instrumentoagente = models.FileField("Documento digitalizado", upload_to=generate_name_instrumentoagente, max_length=500, validators=[FileValidator(max_size=14*1024*1024, min_size=None, content_types=("application/pdf",))], null=True, blank=True)
    instrumentoagente_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    instrumentoagente_history = HistoricalRecords()

    def __str__(self):
        organismo = f" ({self.instrumentoagente_organismo})" if self.instrumentoagente_organismo else ""
        return f"{self.get_instrumentoagente_tipo_display()} {self.instrumentoagente_numero}{organismo}"

    def get_absolute_url(self):
        return reverse("personalizador:update-instrumentoagente", kwargs={"pk": self.pk})

class GeneroAgente(models.Model):
    class Meta:
        verbose_name = "Género"
        verbose_name_plural = "Géneros"

    generoagente_nombre = models.CharField(max_length=20, unique=True)
    generoagente_history = HistoricalRecords()

    def __str__(self):
        return self.generoagente_nombre

class TituloProfesional(models.Model):
    class Meta:
        verbose_name = "Título Profesional"
        verbose_name_plural = "Títulos Profesionales"
   
    tituloprofesional_nombre = models.CharField(max_length=200, help_text="Nombre del título profesional sin abreviaturas. Ej. Técnico Superior en Administración, NO Tec. Sup. en Adm.")
    tituloprofesional_abreviatura = models.CharField(max_length=10, null=True, blank=True)
    tituloprofesional_grado = models.CharField(max_length=50, help_text="Grado académico del título, ej: Universitario, Terciario, etc.")
    tituloprofesional_history = HistoricalRecords()

    def __str__(self):
        return self.tituloprofesional_nombre

class Categoria(models.Model):
    class Meta:
        verbose_name = "Categoría"
        verbose_name_plural = "Categorías"

    categoria_codigo = models.DecimalField(max_digits=2, decimal_places=0)
    categoria_nombre = models.CharField(max_length=100)
    categoria_history = HistoricalRecords()

    def __str__(self):
        return f"{self.categoria_codigo} - {self.categoria_nombre}"

class DenominacionCargo(models.Model):
    class Meta:
        verbose_name = "Denominación de Cargo"
        verbose_name_plural = "Denominaciones de Cargos"

    denominacion = models.CharField(max_length=100)
    denominacioncargo_history = HistoricalRecords()

    def __str__(self):
        return self.denominacion

class ApartadoCargo(models.Model):
    class Meta:
        verbose_name = "Apartado"
        verbose_name_plural = "Apartados"

    apartadocargo_denominacion = models.CharField(max_length=1, unique=True)
    apartadocargo_history = HistoricalRecords()

    def __str__(self):
        return self.apartadocargo_denominacion

class CEIC(models.Model):
    class Meta:
        verbose_name = "CEIC"
        verbose_name_plural = "CEIC"

    ceic = models.CharField(max_length=10, unique=True)
    ceic_history = HistoricalRecords()

    def __str__(self):
        return self.ceic

class GrupoCargo(models.Model):
    class Meta:
        verbose_name = "Grupo de Cargos"
        verbose_name_plural = "Grupos de Cargos"

    grupo_numero = models.DecimalField(max_digits=1, decimal_places=0, unique=True)
    grupocargo_history = HistoricalRecords()

    def __str__(self):
        return str(self.grupo_numero)
class ActividadEspecifica(models.Model):
    class Meta:
        verbose_name = "Actividad Específica"
        verbose_name_plural = "Actividades Específicas"

    actividad_especifica_codigo = models.DecimalField(max_digits=2, decimal_places=0)
    actividad_especifica_nombre = models.CharField(max_length=100)
    actividad_especifica_history = HistoricalRecords()

    def __str__(self):
        return self.actividad_especifica_nombre

NIVELES_ORGANIGRAMA = ("directorio", "gerencia", "direccion", "departamento")
MOTIVO_SINCRONIZACION = "Sincronización de jerarquía del organigrama"


class UnidadOrganica(models.Model):
    """Base de los niveles del organigrama (Directorio > Gerencia > Direccion >
    Departamento) y de Oficina, el nodo del arbol al que se asignan los agentes.

    Cuando cambia el organigrama las unidades no se eliminan: se dan de baja
    (activo=False), para que viaticos, licencias, resoluciones y el historial de los
    agentes sigan apuntando a la unidad que existia en ese momento. Una unidad dada de
    baja no se ofrece al elegir oficina o dependencia."""
    NIVEL = None  # uno de NIVELES_ORGANIGRAMA (None en Oficina)

    activo = models.BooleanField("Activa", default=True)
    fecha_baja = models.DateField("Fecha de baja", blank=True, null=True)

    class Meta:
        abstract = True

    def unidad_padre(self):
        """Unidad de la que depende directamente (la mas especifica cargada), o None."""
        return None

    def niveles(self):
        """{nivel: unidad} de esta unidad y sus ancestros, siguiendo siempre el padre mas
        especifico (ej. la Gerencia de un Departamento sale de su Direccion, no de la
        copia guardada en el propio Departamento)."""
        padre = self.unidad_padre()
        niveles = padre.niveles() if padre else {}
        niveles[self.NIVEL] = self
        return niveles

    def dependientes_directos(self):
        """Querysets de las unidades que dependen directamente de esta."""
        return []

    def oficinas_propias(self):
        """Oficinas cuyo nivel mas especifico es esta unidad."""
        mas_especificos = NIVELES_ORGANIGRAMA[NIVELES_ORGANIGRAMA.index(self.NIVEL) + 1:]
        return Oficina.objects.filter(
            **{f"cargo_{self.NIVEL}": self},
            **{f"cargo_{nivel}__isnull": True for nivel in mas_especificos},
        )

    def bloqueos_baja(self):
        """Motivos por los que esta unidad todavia no se puede dar de baja."""
        bloqueos = []
        for queryset in self.dependientes_directos():
            activas = list(queryset.filter(activo=True))
            if activas:
                bloqueos.append(
                    f"{queryset.model._meta.verbose_name_plural.lower()} sin dar de baja "
                    f"({', '.join(map(str, activas))})"
                )
        oficinas = self.oficinas_propias()
        agentes = Agente.objects.filter(activo=True).filter(
            Q(oficina__in=oficinas) | Q(cargo_interno__in=oficinas)
        ).distinct().count()
        if agentes:
            bloqueos.append(f"{agentes} agente(s) activo(s) asignado(s)")
        return bloqueos

    def clean(self):
        super().clean()
        if self.activo:
            padre = self.unidad_padre()
            if padre is not None and not padre.activo:
                raise ValidationError({
                    "activo": f"No puede estar activa: {padre._meta.verbose_name.lower()} '{padre}' está de baja.",
                })
        elif self.pk:
            bloqueos = self.bloqueos_baja()
            if bloqueos:
                raise ValidationError({
                    "activo": f"No se puede dar de baja mientras tenga {'; '.join(bloqueos)}. "
                    "Reasígnelos (acción 'Reestructurar' en Oficinas) o délos de baja primero.",
                })

    def save(self, *args, **kwargs):
        if self.activo:
            self.fecha_baja = None
        elif not self.fecha_baja:
            self.fecha_baja = timezone.localdate()
        creada = self._state.adding
        super().save(*args, **kwargs)
        if creada and self.NIVEL and not self.oficinas_propias().exists():
            # Toda unidad tiene su Oficina (el nodo al que se asignan agentes): se crea con
            # ella, en vez de tener que crearla aparte o correr crear_oficinas.
            Oficina.objects.create(**{f"cargo_{self.NIVEL}": self}, activo=self.activo)
        if not self.activo:
            # Las oficinas de la unidad son solo su nodo en el arbol: se dan de baja con ella
            # (clean() ya verifico que no tengan agentes activos).
            for oficina in self.oficinas_propias().filter(activo=True):
                oficina.activo = False
                oficina.fecha_baja = self.fecha_baja
                oficina.save()
        self.sincronizar_dependientes()

    def oficina_principal(self):
        """La Oficina activa de esta unidad (la mas antigua, si por error hubiera mas de una)."""
        return self.oficinas_propias().filter(activo=True).order_by("pk").first()

    def designaciones(self):
        """Designaciones de autoridad de esta unidad, de la mas reciente a la mas antigua."""
        return DesignacionAutoridad.objects.filter(**{f"designacion_{self.NIVEL}": self}).order_by(
            "-designacion_desde", "-pk",
        )

    def designacion_vigente(self):
        return self.designaciones().filter(designacion_hasta__isnull=True).first()

    def autoridad_en(self, fecha):
        """Agente a cargo de la unidad en `fecha` (para firmas de documentos de esa fecha).

        Las designaciones importadas (las autoridades que ya estaban cargadas al crear el
        registro de designaciones) tienen un "desde" aproximado: la persona ya estaba antes.
        Por eso, para una fecha anterior a la primera designacion, si esa primera es
        importada se la toma como vigente; asi los documentos viejos salen como siempre."""
        designaciones = self.designaciones().select_related("designacion_agente")
        designacion = designaciones.filter(
            Q(designacion_hasta__isnull=True) | Q(designacion_hasta__gte=fecha), designacion_desde__lte=fecha,
        ).first()
        if designacion is None:
            primera = designaciones.order_by("designacion_desde", "pk").first()
            if primera is not None and primera.designacion_importada and fecha < primera.designacion_desde:
                designacion = primera
        return designacion.designacion_agente if designacion else None

    def sincronizar_dependientes(self):
        """Las Oficinas guardan copia de todos sus niveles (cargo_directorio, cargo_gerencia...)
        para poder filtrar por cualquiera. Si esta unidad cambio de quien depende, actualiza
        esa copia en las Oficinas que cuelgan de ella, en vez de tener que recrearlas."""
        niveles = self.niveles()
        ancestros = NIVELES_ORGANIGRAMA[:NIVELES_ORGANIGRAMA.index(self.NIVEL)]
        if not ancestros:
            return
        desactualizada = Q()
        for nivel in ancestros:
            esperado = niveles.get(nivel)
            if esperado is None:
                desactualizada |= Q(**{f"cargo_{nivel}__isnull": False})
            else:
                desactualizada |= ~Q(**{f"cargo_{nivel}": esperado}) | Q(**{f"cargo_{nivel}__isnull": True})
        for oficina in Oficina.objects.filter(desactualizada, **{f"cargo_{self.NIVEL}": self}):
            oficina.sincronizar_jerarquia()


class Oficina(UnidadOrganica):
    class Meta:
        verbose_name = "Oficina"
        verbose_name_plural = "Oficinas"
    
    cargo_directorio = models.ForeignKey("Directorio", on_delete=models.PROTECT, blank=True, null=True)
    cargo_gerencia = models.ForeignKey("Gerencia", on_delete=models.PROTECT, blank=True, null=True)
    cargo_direccion = models.ForeignKey("Direccion", on_delete=models.PROTECT, blank=True, null=True)
    cargo_departamento = models.ForeignKey("Departamento", on_delete=models.PROTECT, blank=True, null=True)
    sucesora = models.ForeignKey(
        "self", verbose_name="Reemplazada por", related_name="predecesoras",
        on_delete=models.PROTECT, blank=True, null=True,
        help_text="Oficina que absorbió a esta (y a sus agentes) cuando se la dio de baja.",
    )
    cargos_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    cargos_history = HistoricalRecords(bases=[HistorialDeCarga])

    def __str__(self):
        parts = [
            str(nivel) for nivel in
            (self.cargo_directorio, self.cargo_gerencia, self.cargo_direccion, self.cargo_departamento)
            if nivel
        ]
        return " - ".join(parts) if parts else f"Oficina {self.pk}"

    @property
    def nodo(self):
        """Unidad mas especifica elegida: la Oficina se ubica en ese punto del arbol."""
        return self.cargo_departamento or self.cargo_direccion or self.cargo_gerencia or self.cargo_directorio

    def unidad_padre(self):
        return self.nodo

    def oficinas_propias(self):
        return Oficina.objects.filter(pk=self.pk)

    def sincronizar_dependientes(self):
        pass

    def jerarquia_esperada(self):
        """{nivel: unidad o None} derivado del nodo, para todos los niveles."""
        nodo = self.nodo
        niveles = nodo.niveles() if nodo else {}
        return {nivel: niveles.get(nivel) for nivel in NIVELES_ORGANIGRAMA}

    def sincronizar_jerarquia(self):
        """Corrige los niveles copiados si no coinciden con el nodo. Devuelve si cambio algo."""
        esperada = self.jerarquia_esperada()
        if all(getattr(self, f"cargo_{nivel}_id") == (unidad.pk if unidad else None) for nivel, unidad in esperada.items()):
            return False
        self._change_reason = MOTIVO_SINCRONIZACION
        self.save()
        return True

    def clean(self):
        """Una Oficina es un nodo del arbol Directorio > Gerencia > Direccion > Departamento:
        se ubica en el nivel mas profundo que se le asigne (cargo_departamento, si no
        cargo_direccion, si no cargo_gerencia) y los niveles superiores se derivan de ese
        nodo en vez de elegirse por separado, para que no puedan quedar inconsistentes
        entre si (ej. una Direccion que en realidad depende de otra Gerencia)."""
        nodo = self.nodo
        if nodo is not None:
            for nivel, esperado in self.jerarquia_esperada().items():
                field_name = f"cargo_{nivel}"
                actual_id = getattr(self, f"{field_name}_id")
                if actual_id and actual_id != (esperado.pk if esperado else None):
                    raise ValidationError({
                        field_name: (
                            f"No coincide con la jerarquia del nivel mas especifico elegido (deberia ser '{esperado}')."
                            if esperado else f"'{nodo}' no depende de esta unidad: deje el campo vacío."
                        )
                    })
                setattr(self, field_name, esperado)
        super().clean()

    def save(self, *args, **kwargs):
        # Fuera de los formularios (imports, comandos, la API) tambien se deriva la jerarquia
        # del nodo, igual que en clean().
        if self.nodo is not None:
            for nivel, unidad in self.jerarquia_esperada().items():
                setattr(self, f"cargo_{nivel}", unidad)
        super().save(*args, **kwargs)

class CargoTipo(models.Model):
    class Meta:
        # Ej. "Personal Transitorio, Contrato de Servicio, Planta Permanente, Gabinete, etc."
        verbose_name = "Tipo de Cargo"
        verbose_name_plural = "Tipos de Cargos"
    
    cargotipo = models.CharField("Tipo de Cargo", max_length=120)
    cargotipo_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    cargotipo_history = HistoricalRecords()

    def __str__(self):
        return self.cargotipo

class Directorio(UnidadOrganica):
    class Meta:
        # Ej. Presidencia, Vocalia 1, Vocalia 2, etc.
        verbose_name = "Directorio"
        verbose_name_plural = "Directorios"
    
    directorio_nombre = models.CharField("Directorio", max_length=200)
    directorio_autoridad_a_cargo = models.CharField("Autoridad a Cargo", max_length=200, null=True, blank=True)
    directorio_autoridad_a_cargo_fk = models.ForeignKey("Agente", on_delete=models.SET_NULL, null=True, blank=True)
    directorio_cuof = models.CharField("CUOF", max_length=10)
    directorio_ungi = models.CharField("UNGI", max_length=10, null=True, blank=True)
    directorio_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    directorio_history = HistoricalRecords(bases=[HistorialDeCarga])

    NIVEL = "directorio"

    def __str__(self):
        return self.directorio_nombre

    def dependientes_directos(self):
        return [
            Gerencia.objects.filter(gerencia_directorio=self),
            Direccion.objects.filter(direccion_directorio=self, direccion_gerencia__isnull=True),
            Departamento.objects.filter(
                departamento_directorio=self, departamento_gerencia__isnull=True, departamento_direccion__isnull=True,
            ),
        ]

class Gerencia(UnidadOrganica):
    class Meta:
        verbose_name = "Gerencia"
        verbose_name_plural = "Gerencias"

    gerencia_directorio = models.ForeignKey("Directorio", on_delete=models.PROTECT)
    gerencia_nombre = models.CharField("Gerencia", max_length=200)
    gerencia_autoridad_a_cargo = models.CharField("Autoridad a Cargo", max_length=200, null=True, blank=True)
    gerencia_autoridad_a_cargo_fk = models.ForeignKey("Agente", on_delete=models.SET_NULL, null=True, blank=True)
    gerencia_cuof = models.CharField("CUOF", max_length=10)
    gerencia_ungi = models.CharField("UNGI", max_length=10, null=True, blank=True)
    gerencia_responsabilidadprimaria = models.TextField("Responsabilidad Primaria", null=True, blank=True)
    gerencia_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    gerencia_history = HistoricalRecords(bases=[HistorialDeCarga])

    NIVEL = "gerencia"

    def __str__(self):
        return self.gerencia_nombre

    def unidad_padre(self):
        return self.gerencia_directorio

    def dependientes_directos(self):
        return [
            Direccion.objects.filter(direccion_gerencia=self),
            Departamento.objects.filter(departamento_gerencia=self, departamento_direccion__isnull=True),
        ]

class Direccion(UnidadOrganica):
    class Meta:
        verbose_name = "Dirección"
        verbose_name_plural = "Direcciones"

    direccion_directorio = models.ForeignKey("Directorio", on_delete=models.PROTECT, null=True, blank=True)
    direccion_gerencia = models.ForeignKey("Gerencia", on_delete=models.PROTECT, null=True, blank=True)
    direccion_nombre = models.CharField("Direccion", max_length=200)
    direccion_autoridad_a_cargo = models.CharField("Autoridad a Cargo", max_length=200, null=True, blank=True)
    direccion_autoridad_a_cargo_fk = models.ForeignKey("Agente", on_delete=models.SET_NULL, null=True, blank=True)
    direccion_cuof = models.CharField("CUOF", max_length=10)
    direccion_ungi = models.CharField("UNGI", max_length=10, null=True, blank=True)
    direccion_responsabilidadprimaria = models.TextField("Responsabilidad Primaria", null=True, blank=True)
    direccion_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    direccion_history = HistoricalRecords(bases=[HistorialDeCarga])

    NIVEL = "direccion"

    def __str__(self):
        return self.direccion_nombre

    def unidad_padre(self):
        return self.direccion_gerencia or self.direccion_directorio

    def dependientes_directos(self):
        return [Departamento.objects.filter(departamento_direccion=self)]

    def sincronizar_dependientes(self):
        # Los Departamentos guardan copia de la Gerencia de su Direccion.
        if self.direccion_gerencia_id:
            desactualizados = Q(departamento_gerencia__isnull=True) | ~Q(departamento_gerencia_id=self.direccion_gerencia_id)
        else:
            desactualizados = Q(departamento_gerencia__isnull=False)
        for departamento in Departamento.objects.filter(desactualizados, departamento_direccion=self):
            departamento._change_reason = MOTIVO_SINCRONIZACION
            departamento.save()
        super().sincronizar_dependientes()

class Departamento(UnidadOrganica):
    class Meta:
        verbose_name = "Departamento"
        verbose_name_plural = "Departamentos"
    
    departamento_directorio = models.ForeignKey("Directorio", on_delete=models.PROTECT, null=True, blank=True)
    departamento_gerencia = models.ForeignKey("Gerencia", on_delete=models.PROTECT, null=True, blank=True)
    departamento_direccion = models.ForeignKey("Direccion", on_delete=models.PROTECT, null=True, blank=True)
    departamento_nombre = models.CharField("Departamento", max_length=200)
    departamento_autoridad_a_cargo = models.CharField("Autoridad a Cargo", max_length=200, null=True, blank=True)
    departamento_autoridad_a_cargo_fk = models.ForeignKey("Agente", on_delete=models.SET_NULL, null=True, blank=True)
    departamento_cuof = models.CharField("CUOF", max_length=10)
    departamento_ungi = models.CharField("UNGI", max_length=10, null=True, blank=True)
    departamento_responsabilidadprimaria = models.TextField("Responsabilidad Primaria", null=True, blank=True)
    departamento_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    departamento_history = HistoricalRecords(bases=[HistorialDeCarga])

    NIVEL = "departamento"

    def __str__(self):
        return self.departamento_nombre

    def unidad_padre(self):
        return self.departamento_direccion or self.departamento_gerencia or self.departamento_directorio

    def save(self, *args, **kwargs):
        # departamento_gerencia es copia de la Gerencia de su Direccion (se usa para filtrar).
        if self.departamento_direccion_id:
            self.departamento_gerencia_id = self.departamento_direccion.direccion_gerencia_id
        super().save(*args, **kwargs)
    
class CargaOrganigrama(models.Model):
    """Una sesion de carga de cambios del organigrama dispuestos por un instrumento (ej. un
    decreto que aprueba una estructura nueva). Mientras esta abierta, los cambios hechos desde
    el editor del organigrama llevan ese instrumento como motivo y rigen desde la fecha de
    vigencia (ver personalizador.organigrama.en_carga), aunque se carguen despues."""

    class Meta:
        verbose_name = "Carga por instrumento"
        verbose_name_plural = "Cargas por instrumento"
        ordering = ("-carga_inicio",)
        constraints = [
            models.CheckConstraint(
                condition=Q(carga_resolucion__isnull=True) | Q(carga_decreto__isnull=True),
                name="cargaorganigrama_un_solo_instrumento",
            ),
        ]

    carga_resolucion = models.ForeignKey("secretariador.InstrumentosLegalesResoluciones", verbose_name="Resolución", related_name="cargas_organigrama", on_delete=models.PROTECT, blank=True, null=True)
    carga_decreto = models.ForeignKey("secretariador.InstrumentosLegalesDecretos", verbose_name="Decreto", related_name="cargas_organigrama", on_delete=models.PROTECT, blank=True, null=True)
    carga_instrumento_texto = models.CharField(
        "Otro instrumento", max_length=200, blank=True, default="",
        help_text="Si el instrumento no está cargado en el sistema (ej. un decreto provincial).",
    )
    carga_vigencia = models.DateField("Vigencia desde", help_text="Desde cuándo rigen los cambios.")
    carga_usuario = models.ForeignKey(CustomUser, verbose_name="Usuario", related_name="cargas_organigrama", on_delete=models.PROTECT, blank=True, null=True)
    carga_inicio = models.DateTimeField("Inicio", auto_now_add=True)
    carga_fin = models.DateTimeField("Fin", blank=True, null=True)

    @property
    def instrumento(self):
        return self.carga_resolucion or self.carga_decreto or self.carga_instrumento_texto

    @property
    def abierta(self):
        return self.carga_fin is None

    def __str__(self):
        return f"{self.instrumento} (vigente desde {self.carga_vigencia:%d/%m/%Y})"


class DesignacionAutoridad(models.Model):
    """Designacion de un agente a cargo de una unidad del organigrama (Directorio, Gerencia,
    Direccion o Departamento), con el instrumento que la dispuso.

    Una designacion sigue vigente hasta que se designa a otra persona en la misma unidad: ahi
    se cierra sola (designacion_hasta). Los instrumentos no suelen fijar un plazo, por eso no
    se carga una fecha de fin. La designacion vigente se copia en el campo *_autoridad_a_cargo_fk
    (y en el texto *_autoridad_a_cargo) de la unidad, que es lo que leen las firmas de
    certificados y resoluciones. Se crean con personalizador.organigrama.designar_autoridad."""

    CARACTER_TITULAR = "TIT"
    CARACTER_INTERINO = "INT"
    CARACTER_A_CARGO = "ACA"
    CARACTER_CHOICES = [
        (CARACTER_TITULAR, "Titular"),
        (CARACTER_INTERINO, "Interino"),
        (CARACTER_A_CARGO, "A cargo"),
    ]

    class Meta:
        verbose_name = "Designación de autoridad"
        verbose_name_plural = "Designaciones de autoridad"
        ordering = ("-designacion_desde", "-pk")
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(designacion_directorio__isnull=False, designacion_gerencia__isnull=True, designacion_direccion__isnull=True, designacion_departamento__isnull=True)
                    | Q(designacion_directorio__isnull=True, designacion_gerencia__isnull=False, designacion_direccion__isnull=True, designacion_departamento__isnull=True)
                    | Q(designacion_directorio__isnull=True, designacion_gerencia__isnull=True, designacion_direccion__isnull=False, designacion_departamento__isnull=True)
                    | Q(designacion_directorio__isnull=True, designacion_gerencia__isnull=True, designacion_direccion__isnull=True, designacion_departamento__isnull=False)
                ),
                name="designacionautoridad_una_sola_unidad",
            ),
            models.CheckConstraint(
                condition=Q(designacion_resolucion__isnull=True) | Q(designacion_decreto__isnull=True),
                name="designacionautoridad_un_solo_instrumento",
            ),
        ]

    designacion_directorio = models.ForeignKey("Directorio", verbose_name="Directorio", related_name="designaciones_autoridad", on_delete=models.PROTECT, blank=True, null=True)
    designacion_gerencia = models.ForeignKey("Gerencia", verbose_name="Gerencia", related_name="designaciones_autoridad", on_delete=models.PROTECT, blank=True, null=True)
    designacion_direccion = models.ForeignKey("Direccion", verbose_name="Dirección", related_name="designaciones_autoridad", on_delete=models.PROTECT, blank=True, null=True)
    designacion_departamento = models.ForeignKey("Departamento", verbose_name="Departamento", related_name="designaciones_autoridad", on_delete=models.PROTECT, blank=True, null=True)
    designacion_agente = models.ForeignKey("Agente", verbose_name="Agente", related_name="designaciones_autoridad", on_delete=models.PROTECT)
    designacion_caracter = models.CharField("Carácter", max_length=3, choices=CARACTER_CHOICES, default=CARACTER_TITULAR)
    designacion_desde = models.DateField("Desde")
    designacion_hasta = models.DateField("Hasta", blank=True, null=True, editable=False, help_text="Se completa sola al designar a otra persona en la unidad.")
    designacion_resolucion = models.ForeignKey("secretariador.InstrumentosLegalesResoluciones", verbose_name="Resolución", related_name="designaciones_autoridad", on_delete=models.PROTECT, blank=True, null=True)
    designacion_decreto = models.ForeignKey("secretariador.InstrumentosLegalesDecretos", verbose_name="Decreto", related_name="designaciones_autoridad", on_delete=models.PROTECT, blank=True, null=True)
    designacion_observaciones = models.TextField("Observaciones", blank=True, default="")
    designacion_importada = models.BooleanField(
        "Importada", default=False, editable=False,
        help_text="Creada a partir de la autoridad que ya estaba cargada; la fecha desde es aproximada (sale del historial).",
    )
    designacion_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    designacion_history = HistoricalRecords(bases=[HistorialDeCarga])

    NIVELES = ("directorio", "gerencia", "direccion", "departamento")

    @property
    def unidad(self):
        return next((getattr(self, f"designacion_{n}") for n in self.NIVELES if getattr(self, f"designacion_{n}_id")), None)

    @property
    def instrumento(self):
        return self.designacion_resolucion or self.designacion_decreto

    def __str__(self):
        return f"{self.designacion_agente} - {self.get_designacion_caracter_display()} de {self.unidad} desde {self.designacion_desde:%d/%m/%Y}"


class RepresentanteTecnico(models.Model):
    class Meta:
        verbose_name = "Representante Técnico"
        verbose_name_plural = "Representantes Técnicos"
        ordering = ("representantetecnico_apellido", "representantetecnico_nombre")
    
    representantetecnico_nombre = models.CharField("Nombre", max_length=200)
    representantetecnico_apellido = models.CharField("Apellido", max_length=200)
    representantetecnico_dni = models.DecimalField("DNI:", max_digits=9, decimal_places=0, unique=True, validators=[MinValueValidator(0)])
    representantetecnico_cuil = models.CharField("CUIT", max_length=13, validators=[CuitValidator()])
    representantetecnico_email = models.EmailField("Email", max_length=200, null=True, blank=True)
    representantetecnico_telefono = models.CharField("Telefono", max_length=200, null=True, blank=True)
    representantetecnico_profesion = models.ForeignKey("TituloProfesional", on_delete=models.CASCADE)
    representantetecnico_matricula = models.CharField("Matricula", max_length=10)
    representantetecnico_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    representantetecnico_history = HistoricalRecords()

    def __str__(self):
        return f"{self.representantetecnico_profesion.tituloprofesional_abreviatura} {self.representantetecnico_nombre} {self.representantetecnico_apellido}"

class ComisionadoExterno(models.Model):
    """Persona externa al Instituto (de otro organismo, contratada puntualmente,
    etc.) que puede ser comisionada a viajar en una Solicitud de viáticos, sin
    ser un empleado (personalizador.Agente) — no debe aparecer en reportes de
    RRHH/organigrama/nómina. Expone los mismos nombres de atributo que Agente
    para el subconjunto de datos que necesita el circuito de viáticos
    (secretariador.ComisionadoSolicitud.persona)."""
    class Meta:
        verbose_name = "Comisionado Externo"
        verbose_name_plural = "Comisionados Externos"
        ordering = ("agente_apellidos", "agente_nombres")

    agente_nombres = models.CharField("Nombres", max_length=120)
    agente_apellidos = models.CharField("Apellidos", max_length=120)
    agente_nombreyapellido = models.GeneratedField(
        expression=ConcatOp(models.F("agente_nombres"), models.Value(" "), models.F("agente_apellidos")),
        output_field=models.CharField("Nombre y Apellido", max_length=256, editable=False),
        db_persist=True
    )
    abreviatura = models.CharField("Abreviatura", max_length=10, blank=True, null=True, help_text="Sr./Sra.")
    sexo = models.ForeignKey("GeneroAgente", on_delete=models.CASCADE)
    dni = models.DecimalField("DNI:", max_digits=9, decimal_places=0, unique=True, validators=[MinValueValidator(0)])
    cuil = models.CharField("CUIT", max_length=13, validators=[CuitValidator()])
    institucion_origen = models.CharField("Institución de origen", max_length=200, blank=True, null=True, help_text="Organismo/empresa al que pertenece.")
    comisionadoexterno_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    comisionadoexterno_history = HistoricalRecords()

    def __str__(self):
        return f"(Externo) {self.agente_nombreyapellido} - DNI Nº{self.dni}"

    def save(self, *args, **kwargs):
        if not self.abreviatura:
            self.abreviatura = abreviatura_default_por_sexo(self.sexo)
        super().save(*args, **kwargs)

def generate_name_licenciapermiso(instance, filename):
    """Genera el nombre de archivo para el adjunto (certificado/comunicación) de una
    LicenciaPermiso."""
    directorio = "licencias/adjuntos/"
    extension = os.path.splitext(filename)[1]
    name = os.path.join(directorio, f"{instance.licenciapermiso_uuid}{extension}")
    return name

class PeriodoLicencia(models.Model):
    """Ancla explícita de año calendario para los 3 tipos "año-vencido" de Licencia
    Anual (Art. 7, Art. 10 y Anual de Invierno, Ley 645-A). Reemplaza la inferencia
    implícita de año que antes vivía en personalizador.licencias (via fecha_desde.year
    +/- corrimientos hardcodeados). Art. 7 y Art. 10 comparten el mismo período de un
    año dado (categoria LOR_ANUAL): Art. 10 no tiene cupo propio, adelanta días del
    mismo cupo de Art. 7. Anual de Invierno usa su propia categoría, con su propia
    estructura de fechas (2 turnos fijos por decreto, sin apertura/límite de estilo
    LOR_ANUAL)."""
    class Meta:
        verbose_name = "Período de Licencia"
        verbose_name_plural = "Períodos de Licencia"
        ordering = ("-periodolicencia_anio", "periodolicencia_categoria")
        constraints = [
            models.UniqueConstraint(
                fields=["periodolicencia_categoria", "periodolicencia_anio"],
                name="unique_periodolicencia_1"
            ),
        ]

    CATEGORIA = (
        ("LOR_ANUAL", "Anual / Anual Proporcional"),
        ("LOR_INVIERNO", "Anual de Invierno"),
    )

    periodolicencia_categoria = models.CharField("Categoría", max_length=15, choices=CATEGORIA)
    periodolicencia_anio = models.PositiveIntegerField("Año")
    # Específicos de LOR_ANUAL. Nullable a nivel DB (una fila LOR_INVIERNO no los usa),
    # pero clean() los exige cuando periodolicencia_categoria == "LOR_ANUAL".
    periodolicencia_apertura = models.DateField("Apertura", blank=True, null=True, help_text="Por ley: 15/12 del propio año.")
    periodolicencia_fecha_limite_solicitud = models.DateField(
        "Fecha límite de solicitud", blank=True, null=True,
        help_text="Por ley: 31/03 del año siguiente inclusive. Dato de referencia, no bloquea la carga de licencias fuera de esta ventana.",
    )
    # Específicos de LOR_INVIERNO: siempre 2 turnos de fechas fijas por decreto, sin
    # fórmula (varían año a año, se cargan a mano). Nullable a nivel DB por el mismo
    # motivo; clean() los exige cuando periodolicencia_categoria == "LOR_INVIERNO".
    periodolicencia_turno1_desde = models.DateField("Turno 1 - Desde", blank=True, null=True)
    periodolicencia_turno1_hasta = models.DateField("Turno 1 - Hasta", blank=True, null=True)
    periodolicencia_turno2_desde = models.DateField("Turno 2 - Desde", blank=True, null=True)
    periodolicencia_turno2_hasta = models.DateField("Turno 2 - Hasta", blank=True, null=True)
    periodolicencia_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    periodolicencia_history = HistoricalRecords()

    def clean(self):
        super().clean()
        if self.periodolicencia_categoria == "LOR_ANUAL":
            if not self.periodolicencia_apertura or not self.periodolicencia_fecha_limite_solicitud:
                raise ValidationError("Apertura y fecha límite de solicitud son obligatorias para un período Anual.")
        elif self.periodolicencia_categoria == "LOR_INVIERNO":
            turnos = (self.periodolicencia_turno1_desde, self.periodolicencia_turno1_hasta,
                      self.periodolicencia_turno2_desde, self.periodolicencia_turno2_hasta)
            if not all(turnos):
                raise ValidationError("Los 4 campos de Turno 1 y Turno 2 son obligatorios para un período de Invierno.")
            if self.periodolicencia_turno1_hasta < self.periodolicencia_turno1_desde:
                raise ValidationError({"periodolicencia_turno1_hasta": "No puede ser anterior al inicio del Turno 1."})
            if self.periodolicencia_turno2_hasta < self.periodolicencia_turno2_desde:
                raise ValidationError({"periodolicencia_turno2_hasta": "No puede ser anterior al inicio del Turno 2."})
            if self.periodolicencia_turno2_desde <= self.periodolicencia_turno1_hasta:
                raise ValidationError({"periodolicencia_turno2_desde": "El Turno 2 debe comenzar después de que termine el Turno 1."})

    def __str__(self):
        return f"{self.get_periodolicencia_categoria_display()} {self.periodolicencia_anio}"


class PeriodoLicenciaAgente(models.Model):
    """Cupo (días correspondientes por antigüedad) congelado para un agente en un
    PeriodoLicencia LOR_ANUAL dado, la primera vez que se necesita (ver
    personalizador.licencias.get_or_create_periodo_agente). Evita que una corrección
    posterior de Agente.fecha_ingreso altere retroactivamente balances de períodos ya
    otorgados. No se usa para LOR_INVIERNO (esa licencia no tiene cupo por antigüedad)."""
    class Meta:
        verbose_name = "Período de Licencia por Agente"
        verbose_name_plural = "Períodos de Licencia por Agente"
        constraints = [
            models.UniqueConstraint(
                fields=["periodolicenciaagente_agente", "periodolicenciaagente_periodo"],
                name="unique_periodolicenciaagente_1"
            ),
        ]

    periodolicenciaagente_agente = models.ForeignKey("Agente", verbose_name="Agente", on_delete=models.CASCADE)
    periodolicenciaagente_periodo = models.ForeignKey("PeriodoLicencia", verbose_name="Período", on_delete=models.CASCADE)
    periodolicenciaagente_dias_correspondientes = models.PositiveIntegerField(
        "Días correspondientes",
        help_text="Cupo congelado por antigüedad al momento en que se usó por primera vez este período. No se recalcula.",
    )
    periodolicenciaagente_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    periodolicenciaagente_history = HistoricalRecords()

    def __str__(self):
        return f"{self.periodolicenciaagente_agente} - {self.periodolicenciaagente_periodo} ({self.periodolicenciaagente_dias_correspondientes}d)"


class TipoLicenciaPermiso(models.Model):
    class Meta:
        verbose_name = "Tipo de Licencia/Permiso"
        verbose_name_plural = "Tipos de Licencias/Permisos"
        ordering = ("tipolicenciapermiso_categoria", "tipolicenciapermiso_nombre")
        constraints = [
            models.UniqueConstraint(
                fields=["tipolicenciapermiso_categoria", "tipolicenciapermiso_nombre"],
                name="unique_tipolicenciapermiso_1"
            ),
        ]

    CATEGORIA = (
        ("LOR", "Licencia Ordinaria"),
        ("LEX", "Licencia Extraordinaria"),
        ("PER", "Permiso"),
    )
    UNIDAD = (
        ("DC", "Días corridos"),
        ("DH", "Días hábiles"),
        ("HS", "Horas"),
    )
    TOPE_PERIODO = (
        ("ANI", "Por año calendario"),
        ("VEZ", "Por vez/evento"),
        ("TOT", "Total del beneficio"),
        ("VAR", "Variable"),
    )
    REMUNERADA = (
        ("SI", "Con goce de haberes"),
        ("NO", "Sin goce de haberes"),
        ("PA", "Parcial"),
    )

    tipolicenciapermiso_categoria = models.CharField("Categoría", max_length=3, choices=CATEGORIA)
    tipolicenciapermiso_nombre = models.CharField("Nombre", max_length=150)
    tipolicenciapermiso_articulo = models.CharField("Artículo (Ley 645-A)", max_length=20, blank=True, null=True)
    tipolicenciapermiso_unidad = models.CharField("Unidad", max_length=2, choices=UNIDAD, default="DC")
    tipolicenciapermiso_tope_cantidad = models.PositiveIntegerField("Tope", blank=True, null=True, help_text="Vacío cuando el tope no es un número fijo (ej. depende de la antigüedad o de junta médica).")
    tipolicenciapermiso_tope_periodo = models.CharField("Período del tope", max_length=3, choices=TOPE_PERIODO, default="ANI")
    tipolicenciapermiso_remunerada = models.CharField("Remunerada", max_length=2, choices=REMUNERADA, default="SI")
    tipolicenciapermiso_antiguedad_meses = models.PositiveIntegerField("Antigüedad mínima (meses)", default=0)
    tipolicenciapermiso_requiere_certificado = models.BooleanField("Requiere certificado", default=False)
    tipolicenciapermiso_compensacion_horaria = models.BooleanField("Requiere compensación de horario", default=False, help_text="Permisos que la ley obliga a devolver con horas de trabajo (ej. razones particulares, lactancia).")
    tipolicenciapermiso_observaciones = models.TextField("Observaciones", blank=True, null=True)
    tipolicenciapermiso_activo = models.BooleanField("Activo", default=True)
    tipolicenciapermiso_requiere_resolucion = models.BooleanField(
        "Requiere Resolución de Presidencia", default=False,
        help_text="Las licencias nuevas de este tipo se cargan con su N° de Actuación Electrónica y se aprueban por Resolución de Presidencia generada desde el sistema.",
    )
    tipolicenciapermiso_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    tipolicenciapermiso_history = HistoricalRecords()

    def __str__(self):
        return f"{self.tipolicenciapermiso_articulo} - {self.tipolicenciapermiso_nombre} ({self.get_tipolicenciapermiso_categoria_display()})"

# Campos cuyo cambio deja desactualizado el texto de la resolución guardado en
# `licenciapermiso_texto_resolucion` y, una vez vinculada la resolución, campos
# que ya no se pueden modificar (ver `LicenciaPermiso.clean`).
CAMPOS_RESOLUCION_LICENCIA = (
    "licenciapermiso_agente_id",
    "licenciapermiso_tipo_id",
    "licenciapermiso_fecha_desde",
    "licenciapermiso_fecha_hasta",
    "licenciapermiso_cantidad",
    "licenciapermiso_actuacion_jurisdiccion",
    "licenciapermiso_actuacion_ano",
    "licenciapermiso_actuacion_numero",
)


class LicenciaPermisoQuerySet(models.QuerySet):
    def pendientes_de_resolucion(self):
        """Solicitudes cargadas con N° de Actuación Electrónica que todavía no tienen
        la Resolución de Presidencia vinculada. Las licencias sin actuación (registro
        histórico/importado) nunca están pendientes."""
        return self.filter(
            licenciapermiso_actuacion_numero__isnull=False,
            licenciapermiso_instrumento_resolucion__isnull=True,
            licenciapermiso_anulada=False,
        )


class LicenciaPermiso(models.Model):
    """Licencia/permiso de un agente. Dos modalidades de carga:

    - Registro del hecho consumado (histórico/importado o tipos que no requieren
      resolución): sin N° de Actuación, respaldado o no por un instrumento legal.
    - Solicitud con N° de Actuación Electrónica (tipos con `requiere_resolucion`):
      queda "pendiente de resolución" hasta que se vincula la Resolución de
      Presidencia firmada, cuyo texto se genera desde el sistema. Los días se
      computan desde la carga."""
    class Meta:
        verbose_name = "Licencia/Permiso"
        verbose_name_plural = "Licencias/Permisos"
        ordering = ("-licenciapermiso_fecha_desde",)
        constraints = [
            models.UniqueConstraint(
                fields=["licenciapermiso_actuacion_jurisdiccion", "licenciapermiso_actuacion_ano", "licenciapermiso_actuacion_numero"],
                name="unique_licenciapermiso_actuacion",
                violation_error_message="Ya existe una licencia cargada con ese N° de Actuación Electrónica.",
            ),
        ]

    objects = LicenciaPermisoQuerySet.as_manager()

    licenciapermiso_agente = models.ForeignKey("Agente", verbose_name="Agente", on_delete=models.CASCADE)
    licenciapermiso_tipo = models.ForeignKey("TipoLicenciaPermiso", verbose_name="Tipo", on_delete=models.CASCADE)
    licenciapermiso_fecha_otorgamiento = models.DateField(
        "Fecha de Otorgamiento", default=timezone.now, blank=True, null=True,
        help_text="En licencias con N° de Actuación se completa con la fecha de la Resolución al vincularla.",
    )
    # N° de Actuación Electrónica: mismo patrón que secretariador.Solicitud.solicitud_actuacion
    # ("E10-2026-123-AE"). Vacío en el registro histórico.
    licenciapermiso_actuacion_jurisdiccion = models.CharField("Jurisdicción", max_length=3, default="E10")
    licenciapermiso_actuacion_numero = models.DecimalField(
        "N° Actuación", max_digits=6, decimal_places=0, validators=[MinValueValidator(0)], blank=True, null=True,
        help_text="Solo el número de la actuación. Sin prefijo, sufijo o Año.",
    )
    licenciapermiso_actuacion_ano = models.DecimalField(
        "Año Actuación", max_digits=4, decimal_places=0, validators=[MinValueValidator(0)], blank=True, null=True,
    )
    licenciapermiso_actuacion = models.GeneratedField(
        expression=ConcatOp('licenciapermiso_actuacion_jurisdiccion', models.Value("-"), 'licenciapermiso_actuacion_ano', models.Value("-"), 'licenciapermiso_actuacion_numero', models.Value("-AE")),
        output_field=models.TextField("Actuación Electrónica", null=True),
        db_persist=True,
    )
    licenciapermiso_texto_resolucion = models.JSONField(
        "Texto de la Resolución", null=True, blank=True,
        help_text="Considerandos y Artículo 1º editados desde la web. Si está vacío, se generan automáticamente.",
    )
    licenciapermiso_fecha_desde = models.DateField("Fecha Desde")
    licenciapermiso_fecha_hasta = models.DateField("Fecha Hasta", blank=True, null=True)
    licenciapermiso_cantidad = models.PositiveIntegerField("Cantidad", help_text="En la unidad indicada por el tipo (días u horas).")
    licenciapermiso_motivo = models.TextField("Motivo", blank=True, null=True)
    licenciapermiso_anulada = models.BooleanField("Anulada", default=False, help_text="Si el registro se encuentra anulado, no se computa en los balances ni reportes.")
    licenciapermiso_saldo_de_corte = models.ForeignKey(
        "CorteLicencia", verbose_name="Usa saldo de corte", related_name="usos_saldo",
        on_delete=models.PROTECT, blank=True, null=True,
        help_text="Completar si esta licencia consume el saldo pendiente de un corte anterior, en vez de ser un otorgamiento nuevo.",
    )
    licenciapermiso_periodo = models.ForeignKey(
        "PeriodoLicencia", verbose_name="Período de Licencia",
        on_delete=models.PROTECT, blank=True, null=True,
        help_text="Se completa automáticamente para Anual / Anual Proporcional / Anual de Invierno.",
    )
    licenciapermiso_instrumento_resolucion = models.ForeignKey("secretariador.InstrumentosLegalesResoluciones", verbose_name="Resolución", on_delete=models.CASCADE, blank=True, null=True)
    licenciapermiso_instrumento_decreto = models.ForeignKey("secretariador.InstrumentosLegalesDecretos", verbose_name="Decreto", on_delete=models.CASCADE, blank=True, null=True)
    licenciapermiso_instrumento_memorandum = models.ForeignKey("secretariador.InstrumentosLegalesMemorandum", verbose_name="Memorandum", on_delete=models.CASCADE, blank=True, null=True)
    licenciapermiso_adjunto = models.FileField(
        "Adjunto (certificado/comunicación)", upload_to=generate_name_licenciapermiso, max_length=500,
        validators=[FileValidator(max_size=14*1024*1024, min_size=None, content_types=("application/pdf",))],
        blank=True, null=True,
    )
    licenciapermiso_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    licenciapermiso_history = HistoricalRecords()

    def get_absolute_url(self):
        return reverse("personalizador:ver-licenciapermiso", kwargs={"pk": self.pk})

    @property
    def tiene_actuacion(self):
        return self.licenciapermiso_actuacion_numero is not None

    @property
    def actuacion_display(self):
        """N° de Actuación armado en Python (el GeneratedField solo se refresca al
        recargar la instancia desde la base)."""
        if not self.tiene_actuacion:
            return None
        return f"{self.licenciapermiso_actuacion_jurisdiccion}-{self.licenciapermiso_actuacion_ano}-{self.licenciapermiso_actuacion_numero}-AE"

    @property
    def pendiente_resolucion(self):
        return (self.tiene_actuacion and not self.licenciapermiso_instrumento_resolucion_id
                and not self.licenciapermiso_anulada)

    def _valores_guardados(self):
        if not self.pk:
            return None
        return LicenciaPermiso.objects.filter(pk=self.pk).values(
            *CAMPOS_RESOLUCION_LICENCIA, "licenciapermiso_instrumento_resolucion_id").first()

    def _clean_resolucion(self):
        """Reglas del circuito de aprobación por Resolución de Presidencia."""
        tipo = self.licenciapermiso_tipo if self.licenciapermiso_tipo_id else None
        anterior = self._valores_guardados()
        tenia_actuacion = bool(anterior and anterior["licenciapermiso_actuacion_numero"] is not None)

        # La actuación es obligatoria para las licencias nuevas de tipos que
        # requieren resolución (y no se puede quitar a una que ya la tenía); el
        # registro histórico editado sigue sin exigirla.
        if (tipo and tipo.tipolicenciapermiso_requiere_resolucion and not self.licenciapermiso_anulada
                and not self.tiene_actuacion and (anterior is None or tenia_actuacion)):
            raise ValidationError({"licenciapermiso_actuacion_numero": "Este tipo de licencia se aprueba por Resolución de Presidencia: cargue el N° de Actuación Electrónica."})

        if self.tiene_actuacion and not self.licenciapermiso_actuacion_ano:
            raise ValidationError({"licenciapermiso_actuacion_ano": "Indique el año de la actuación."})

        if not self.tiene_actuacion:
            if not self.licenciapermiso_fecha_otorgamiento:
                raise ValidationError({"licenciapermiso_fecha_otorgamiento": "Indique la fecha de otorgamiento."})
            return

        if self.licenciapermiso_instrumento_decreto_id or self.licenciapermiso_instrumento_memorandum_id:
            raise ValidationError("Las licencias con N° de Actuación se aprueban por Resolución de Presidencia: no vincule un Decreto ni un Memorandum.")

        resolucion = self.licenciapermiso_instrumento_resolucion if self.licenciapermiso_instrumento_resolucion_id else None
        if resolucion is not None:
            if resolucion.instrumentolegalresoluciones_tipo != "P":
                raise ValidationError({"licenciapermiso_instrumento_resolucion": "Debe ser una Resolución de Presidencia."})
            # Bloqueo: con la resolución vinculada no se modifican los datos que
            # ella aprueba. Para corregir, primero se quita la resolución.
            if anterior and anterior["licenciapermiso_instrumento_resolucion_id"] and tenia_actuacion:
                cambiados = [c for c in CAMPOS_RESOLUCION_LICENCIA if anterior[c] != getattr(self, c)]
                if cambiados:
                    raise ValidationError("La licencia ya tiene vinculada su Resolución: no se pueden modificar agente, tipo, fechas, cantidad ni actuación. Para corregirlos, primero quite la resolución.")
            self.licenciapermiso_fecha_otorgamiento = resolucion.instrumentolegalresoluciones_fecha_aprobacion
        else:
            # Pendiente: todavía no fue otorgada.
            self.licenciapermiso_fecha_otorgamiento = None

    def save(self, *args, **kwargs):
        # El texto editado de la resolución describe los datos de la licencia: si
        # cambian, se descarta para que se vuelva a precargar (mismo criterio que
        # secretariador.signals para Solicitud).
        if self.pk and self.licenciapermiso_texto_resolucion:
            anterior = LicenciaPermiso.objects.filter(pk=self.pk).values(*CAMPOS_RESOLUCION_LICENCIA).first()
            if anterior and any(anterior[c] != getattr(self, c) for c in CAMPOS_RESOLUCION_LICENCIA):
                self.licenciapermiso_texto_resolucion = None
                update_fields = kwargs.get("update_fields")
                if update_fields is not None and "licenciapermiso_texto_resolucion" not in update_fields:
                    kwargs["update_fields"] = list(update_fields) + ["licenciapermiso_texto_resolucion"]
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        self._clean_resolucion()
        instrumentos = [
            self.licenciapermiso_instrumento_resolucion_id,
            self.licenciapermiso_instrumento_decreto_id,
            self.licenciapermiso_instrumento_memorandum_id,
        ]
        if sum(1 for i in instrumentos if i) > 1:
            raise ValidationError("Solo se puede vincular un instrumento legal (Resolución, Decreto o Memorandum).")
        if self.licenciapermiso_fecha_hasta and self.licenciapermiso_fecha_hasta < self.licenciapermiso_fecha_desde:
            raise ValidationError({"licenciapermiso_fecha_hasta": "No puede ser anterior a la fecha desde."})

        if self.licenciapermiso_saldo_de_corte_id:
            corte = self.licenciapermiso_saldo_de_corte
            licencia_original = corte.cortelicencia_licencia
            if self.licenciapermiso_agente_id and self.licenciapermiso_agente_id != licencia_original.licenciapermiso_agente_id:
                raise ValidationError({"licenciapermiso_saldo_de_corte": "El corte pertenece a otro agente."})
            if self.licenciapermiso_tipo_id and self.licenciapermiso_tipo_id != licencia_original.licenciapermiso_tipo_id:
                raise ValidationError({"licenciapermiso_saldo_de_corte": "El corte corresponde a otro tipo de licencia."})
            if self.licenciapermiso_fecha_desde and self.licenciapermiso_fecha_desde > corte.cortelicencia_fecha_vencimiento:
                raise ValidationError({"licenciapermiso_fecha_desde": f"El saldo del corte vence el {corte.cortelicencia_fecha_vencimiento}."})
            if self.licenciapermiso_cantidad is not None and not self.licenciapermiso_anulada:
                restante = corte.dias_restantes
                if self.pk:
                    anterior = LicenciaPermiso.objects.filter(pk=self.pk).values_list(
                        "licenciapermiso_cantidad", "licenciapermiso_anulada").first()
                    if anterior and not anterior[1]:
                        restante += anterior[0]
                if self.licenciapermiso_cantidad > restante:
                    raise ValidationError({"licenciapermiso_cantidad": f"Supera el saldo pendiente del corte ({restante})."})

        if (self.licenciapermiso_tipo_id and self.licenciapermiso_agente_id and self.licenciapermiso_fecha_desde
                and self.licenciapermiso_cantidad is not None and not self.licenciapermiso_anulada):
            from personalizador.licencias import (
                LICENCIA_ANUAL_ADELANTADA_NOMBRE, LICENCIA_ANUAL_ORDINARIA_NOMBRE, balance_tipo,
                dias_computados, resolver_periodo_para_licencia, get_or_create_periodo_agente,
            )

            tipo = self.licenciapermiso_tipo
            periodo = resolver_periodo_para_licencia(tipo, self.licenciapermiso_fecha_desde)
            if periodo is not None:
                self.licenciapermiso_periodo = periodo
                if periodo.periodolicencia_categoria == "LOR_ANUAL":
                    get_or_create_periodo_agente(self.licenciapermiso_agente, periodo)

            sin_fecha_ingreso = (
                "El agente no tiene cargada la fecha de ingreso, por lo que no se puede "
                "calcular su cupo de licencia anual. Cárguela en la ficha del agente y "
                "vuelva a intentar."
            )

            # Art. 7: una Anual no puede superar lo que queda del cupo de su período
            # (que comparte con los adelantos del Art. 10). Las fracciones de un
            # corte se validan arriba contra el saldo del corte, no contra el cupo.
            if (tipo.tipolicenciapermiso_categoria == "LOR" and tipo.tipolicenciapermiso_nombre == LICENCIA_ANUAL_ORDINARIA_NOMBRE
                    and periodo is not None and not self.licenciapermiso_saldo_de_corte_id):
                disponible = balance_tipo(self.licenciapermiso_agente, tipo, periodo.periodolicencia_anio)["disponibles"]
                if self.pk:
                    # Al editar, lo que este mismo registro ya descontaba del período vuelve al disponible.
                    anterior = LicenciaPermiso.objects.filter(pk=self.pk).select_related("corte").first()
                    if (anterior and not anterior.licenciapermiso_anulada and not anterior.licenciapermiso_saldo_de_corte_id
                            and anterior.licenciapermiso_periodo_id == periodo.pk):
                        disponible += dias_computados(anterior)
                if dias_computados(self) > disponible:
                    if not self.licenciapermiso_agente.fecha_ingreso:
                        raise ValidationError({"licenciapermiso_cantidad": sin_fecha_ingreso})
                    raise ValidationError({"licenciapermiso_cantidad": f"Supera el cupo disponible del período {periodo} ({max(disponible, 0)})."})

            if tipo.tipolicenciapermiso_categoria == "LOR" and tipo.tipolicenciapermiso_nombre == LICENCIA_ANUAL_ADELANTADA_NOMBRE:
                anio = self.licenciapermiso_fecha_desde.year
                disponible = balance_tipo(self.licenciapermiso_agente, tipo, anio)["disponibles"]
                if disponible is not None:
                    if self.pk:
                        anterior = LicenciaPermiso.objects.filter(pk=self.pk).values_list(
                            "licenciapermiso_cantidad", "licenciapermiso_anulada").first()
                        if anterior and not anterior[1]:
                            disponible += anterior[0]
                    if self.licenciapermiso_cantidad > disponible:
                        if not self.licenciapermiso_agente.fecha_ingreso:
                            raise ValidationError({"licenciapermiso_cantidad": sin_fecha_ingreso})
                        raise ValidationError({"licenciapermiso_cantidad": f"Supera el cupo disponible para adelantar ({disponible})."})

                # No permitir adelantar contra el período de este fecha_desde (P)
                # mientras quede saldo pendiente sin resolver de un corte de un
                # período LOR_ANUAL anterior a P -- evita acumular "deuda" de días
                # sin gozar mientras ya se está tomando un adelanto de goce más
                # próximo (no bloquea si el saldo pendiente es del propio período P).
                periodo_destino_anio = self.licenciapermiso_fecha_desde.year  # P
                cortes_pendientes = CorteLicencia.objects.filter(
                    cortelicencia_licencia__licenciapermiso_agente=self.licenciapermiso_agente,
                    cortelicencia_licencia__licenciapermiso_periodo__periodolicencia_categoria="LOR_ANUAL",
                    cortelicencia_licencia__licenciapermiso_periodo__periodolicencia_anio__lt=periodo_destino_anio,
                ).select_related("cortelicencia_licencia__licenciapermiso_periodo")
                pendiente = next((corte for corte in cortes_pendientes if corte.dias_restantes > 0), None)
                if pendiente:
                    raise ValidationError(
                        f"El agente tiene un saldo pendiente de {pendiente.dias_restantes} días del período "
                        f"{pendiente.cortelicencia_licencia.licenciapermiso_periodo}: debe resolverlo antes de "
                        "tomar un adelanto contra un período posterior."
                    )

    def __str__(self):
        return f"{self.licenciapermiso_tipo} - {self.licenciapermiso_agente} ({self.licenciapermiso_fecha_desde})"

def generate_name_cortelicencia(instance, filename):
    """Genera el nombre de archivo para el adjunto (nota) de un CorteLicencia."""
    directorio = "licencias/cortes/"
    extension = os.path.splitext(filename)[1]
    name = os.path.join(directorio, f"{instance.cortelicencia_uuid}{extension}")
    return name

class CorteLicencia(models.Model):
    """Interrupción de una Licencia Anual (Ordinaria o de Invierno) ya otorgada:
    el agente se reintegra a sus tareas por necesidades del organismo antes de agotar
    los días, y el saldo pendiente queda disponible para usarse después (total o
    fraccionado, ver `LicenciaPermiso.licenciapermiso_saldo_de_corte`) hasta la fecha
    de vencimiento."""
    class Meta:
        verbose_name = "Corte de Licencia"
        verbose_name_plural = "Cortes de Licencia"

    cortelicencia_licencia = models.OneToOneField(
        "LicenciaPermiso", verbose_name="Licencia interrumpida",
        on_delete=models.CASCADE, related_name="corte",
    )
    cortelicencia_fecha_reintegro = models.DateField("Fecha de Reintegro")
    cortelicencia_dias_gozados = models.PositiveIntegerField("Días Gozados", help_text="Días efectivamente usados antes del reintegro.")
    cortelicencia_dias_pendientes = models.PositiveIntegerField("Días Pendientes", help_text="Saldo a utilizar más adelante (total o fraccionado).")
    cortelicencia_fecha_vencimiento = models.DateField("Vence el", help_text="Fecha límite para usar el saldo pendiente.")
    cortelicencia_motivo = models.TextField("Motivo", blank=True, null=True, help_text='Ej. "Necesidades del organismo".')
    # Nota/actuación administrativa (no es un instrumento legal formal): mismo patrón
    # de campos que secretariador.Solicitud.solicitud_actuacion.
    cortelicencia_nota_jurisdiccion = models.CharField("Jurisdicción", max_length=3, default="E10")
    cortelicencia_nota_numero = models.DecimalField("N° Actuación", max_digits=6, decimal_places=0, validators=[MinValueValidator(0)], default=0)
    cortelicencia_nota_ano = models.DecimalField("Año Actuación", max_digits=4, decimal_places=0, validators=[MinValueValidator(0)], default=int(timezone.now().year))
    cortelicencia_nota_actuacion = models.GeneratedField(
        expression=ConcatOp('cortelicencia_nota_jurisdiccion', models.Value("-"), 'cortelicencia_nota_numero', models.Value("-"), 'cortelicencia_nota_ano'),
        output_field=models.CharField("N° Actuación", max_length=20, editable=False),
        db_persist=True,
    )
    cortelicencia_adjunto = models.FileField(
        "Adjunto (nota)", upload_to=generate_name_cortelicencia, max_length=500,
        validators=[FileValidator(max_size=14*1024*1024, min_size=None, content_types=("application/pdf",))],
        blank=True, null=True,
    )
    cortelicencia_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    cortelicencia_history = HistoricalRecords()

    def clean(self):
        super().clean()
        from personalizador.licencias import LICENCIA_ANUAL_ORDINARIA_NOMBRE, LICENCIA_ANUAL_INVIERNO_NOMBRE

        licencia = self.cortelicencia_licencia
        if self.cortelicencia_licencia_id:
            if licencia.licenciapermiso_tipo.tipolicenciapermiso_nombre not in (
                LICENCIA_ANUAL_ORDINARIA_NOMBRE, LICENCIA_ANUAL_INVIERNO_NOMBRE,
            ):
                raise ValidationError({"cortelicencia_licencia": "Solo se puede registrar un corte sobre una Licencia Anual (Ordinaria o de Invierno)."})

            if self.cortelicencia_fecha_reintegro:
                if self.cortelicencia_fecha_reintegro < licencia.licenciapermiso_fecha_desde:
                    raise ValidationError({"cortelicencia_fecha_reintegro": "No puede ser anterior a la fecha desde de la licencia."})
                if licencia.licenciapermiso_fecha_hasta and self.cortelicencia_fecha_reintegro > licencia.licenciapermiso_fecha_hasta:
                    raise ValidationError({"cortelicencia_fecha_reintegro": "No puede ser posterior a la fecha hasta de la licencia."})

            if self.cortelicencia_dias_gozados is not None and self.cortelicencia_dias_pendientes is not None:
                if self.cortelicencia_dias_gozados + self.cortelicencia_dias_pendientes > licencia.licenciapermiso_cantidad:
                    raise ValidationError("Días gozados + días pendientes no puede superar la cantidad total de la licencia.")

        if (self.cortelicencia_fecha_reintegro and self.cortelicencia_fecha_vencimiento
                and self.cortelicencia_fecha_vencimiento <= self.cortelicencia_fecha_reintegro):
            raise ValidationError({"cortelicencia_fecha_vencimiento": "Debe ser posterior a la fecha hasta del corte."})

    @property
    def dias_usados_saldo(self):
        return self.usos_saldo.filter(licenciapermiso_anulada=False).aggregate(
            total=models.Sum("licenciapermiso_cantidad"))["total"] or 0

    @property
    def dias_restantes(self):
        return self.cortelicencia_dias_pendientes - self.dias_usados_saldo

    @property
    def vencido(self):
        return self.dias_restantes > 0 and self.cortelicencia_fecha_vencimiento < timezone.localdate()

    def __str__(self):
        return f"Corte - {self.cortelicencia_licencia} ({self.cortelicencia_fecha_reintegro})"

class PlantillaResolucionLicencia(models.Model):
    """Texto base, definido por RRHH, de la Resolución de Presidencia de un tipo de
    licencia. Considerandos y artículos son bloques separados por una línea en
    blanco, con marcadores entre llaves (ver `personalizador.resolucion_licencia.MARCADORES`).
    Los tipos sin plantilla usan el texto automático del sistema. El "Por ello;"
    final y el artículo de cierre ("Regístrese, comuníquese y archívese.") son fijos."""
    class Meta:
        verbose_name = "Plantilla de Resolución de Licencia"
        verbose_name_plural = "Plantillas de Resolución de Licencia"
        ordering = ("plantilla_tipo__tipolicenciapermiso_nombre",)

    plantilla_tipo = models.OneToOneField(
        "TipoLicenciaPermiso", verbose_name="Tipo de Licencia/Permiso",
        on_delete=models.CASCADE, related_name="plantilla_resolucion",
    )
    plantilla_considerandos = models.TextField(
        "Considerandos", help_text="Un considerando por bloque, separados por una línea en blanco. El \"Por ello;\" final se agrega solo.",
    )
    plantilla_articulos = models.TextField(
        "Artículos", help_text="Del Artículo 1º al anteúltimo, uno por bloque separados por una línea en blanco (sin \"Artículo Nº:\"). El cierre \"Regístrese, comuníquese y archívese.\" se agrega solo.",
    )
    plantilla_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    plantilla_history = HistoricalRecords()

    @staticmethod
    def bloques(texto):
        return [b.strip() for b in re.split(r"\n\s*\n", texto or "") if b.strip()]

    def clean(self):
        super().clean()
        from personalizador.resolucion_licencia import marcadores_invalidos
        for campo in ("plantilla_considerandos", "plantilla_articulos"):
            invalidos = marcadores_invalidos(getattr(self, campo))
            if invalidos:
                raise ValidationError({campo: "Marcadores inexistentes: " + ", ".join("{" + m + "}" for m in invalidos)})
        if not self.bloques(self.plantilla_articulos):
            raise ValidationError({"plantilla_articulos": "Debe tener al menos el Artículo 1º."})

    def __str__(self):
        return f"Plantilla - {self.plantilla_tipo}"


class DevolucionHorasPermiso(models.Model):
    class Meta:
        verbose_name = "Devolución de Horas"
        verbose_name_plural = "Devoluciones de Horas"
        ordering = ("devolucionhoras_fecha",)

    devolucionhoras_licencia = models.ForeignKey("LicenciaPermiso", verbose_name="Licencia/Permiso", on_delete=models.CASCADE, related_name="devolucionhoras_set")
    devolucionhoras_fecha = models.DateField("Fecha")
    devolucionhoras_cantidad = models.PositiveIntegerField("Horas Devueltas")
    devolucionhoras_observaciones = models.CharField("Observaciones", max_length=300, blank=True, null=True)
    devolucionhoras_uuid = models.UUIDField(default=compat.uuid7, editable=False)
    devolucionhoras_history = HistoricalRecords()

    def __str__(self):
        return f"{self.devolucionhoras_cantidad}hs - {self.devolucionhoras_fecha}"