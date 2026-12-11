from django import forms
from django.contrib import admin, messages
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.core.exceptions import ValidationError
from django.template.response import TemplateResponse
from django.utils import timezone
from import_export.admin import ImportExportMixin
from simple_history.admin import SimpleHistoryAdmin
from django.contrib.auth.admin import UserAdmin

from core.admin_mixins import StrSelectRelatedAdminMixin
from personalizador.models import *
from personalizador.resources import *

class SinGruposFilter(admin.SimpleListFilter):
    """Filtro para encontrar las altas automaticas por LDAP.

    Un usuario que entro por LDAP sin tener CustomUser queda creado sin ningun
    grupo, y por lo tanto sin ningun permiso: no ve nada util hasta que alguien
    se lo asigne. Ese "alguien" tiene que poder encontrarlo, y sin este filtro
    la unica forma seria mirar la lista entera de a uno.
    """
    title = "grupos asignados"
    parameter_name = "sin_grupos"

    def lookups(self, request, model_admin):
        return [("si", "Sin grupos (alta automática pendiente de permisos)"), ("no", "Con grupos")]

    def queryset(self, request, queryset):
        if self.value() == "si":
            return queryset.filter(groups__isnull=True)
        if self.value() == "no":
            return queryset.filter(groups__isnull=False).distinct()
        return queryset


class CustomUserAdmin(UserAdmin):
    model = CustomUser
    list_display = ['username', 'email', 'usuario_dni', 'ad_username', 'ad_sin_cuenta_red', 'date_joined']
    # Para encontrar rapido a quien falta vincular y a quien declaro no tener
    # cuenta de red (esos son los que hay que revisar a mano).
    list_filter = UserAdmin.list_filter + ('ad_sin_cuenta_red', SinGruposFilter)

    fieldsets = UserAdmin.fieldsets + (
        (None, {'fields': ('usuario_dni',)}),
        ('Cuenta de red (AD)', {
            'fields': ('ad_username', 'ad_vinculado_en', 'ad_sin_cuenta_red'),
            'description': (
                'Normalmente lo completa el propio usuario desde /cuenta/vincular-red/, '
                'probando sus credenciales contra el directorio del IPDUV. Editarlo a mano '
                'saltea esa verificación: sólo para casos que no se pueden resolver solos.'
            ),
        }),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        (None, {'fields': ('usuario_dni',)}),
    )
    readonly_fields = ('ad_vinculado_en',)

admin.site.register(CustomUser, CustomUserAdmin)

class AgenteInstrumentoInline(admin.TabularInline):
    model = AgenteInstrumento
    extra = 0
    raw_id_fields = ["resolucion", "decreto", "externo"]

class AgenteAdmin(StrSelectRelatedAdminMixin, ImportExportMixin, SimpleHistoryAdmin):
    resource_class = AgenteResource
    list_display = ["agente_nombreyapellido", "dni", "n_legajo", "categoria", "oficina", "agente_escalafon"]
    list_select_related = ["categoria", "oficina__cargo_directorio", "oficina__cargo_gerencia", "oficina__cargo_direccion", "oficina__cargo_departamento"]
    search_fields = ["agente_nombres", "agente_apellidos", "dni", "cuil"]
    list_filter = ["sexo", "categoria", "agente_verificado_contra_padron", "agente_es_inpector_obra", "agente_personal_transitorio", "agente_personal_de_gabinete", "agente_escalafon"]
    autocomplete_fields = [
        "agente_usuario",
        "sexo",
        "titulo_profesional",
        "categoria",
        "denominacion_cargo",
        "cargo_interno",
        "apartado",
        "ceic",
        "grupo",
        "actividad_especifica",
        "oficina",
        "domicilio_localidad",
    ]
    inlines = [AgenteInstrumentoInline]

class InstrumentoAgenteAdmin(SimpleHistoryAdmin):
    list_display = ["instrumentoagente_tipo", "instrumentoagente_organismo", "instrumentoagente_numero", "instrumentoagente_fecha"]
    list_filter = ["instrumentoagente_tipo"]
    search_fields = ["instrumentoagente_numero", "instrumentoagente_organismo", "instrumentoagente_descripcion"]

class GeneroAgenteAdmin(ImportExportMixin, SimpleHistoryAdmin):
    resource_class = GeneroAgenteResource
    list_display = ["generoagente_nombre"]
    ordering = ["generoagente_nombre"]
    search_fields = ["generoagente_nombre"]

class TituloProfesionalAdmin(ImportExportMixin, SimpleHistoryAdmin):
    resource_class = TituloProfesionalResource
    list_display = ["tituloprofesional_nombre", "tituloprofesional_grado"]
    ordering = ["tituloprofesional_nombre"]
    search_fields = ["tituloprofesional_nombre"]
    list_filter = ["tituloprofesional_grado"]

class CategoriaAdmin(ImportExportMixin, SimpleHistoryAdmin):
    resource_class = CategoriaResource
    list_display = ["categoria_codigo", "categoria_nombre"]
    ordering = ["categoria_codigo"]
    search_fields = ["categoria_nombre", "categoria_codigo"]

class DenominacionCargoAdmin(ImportExportMixin, SimpleHistoryAdmin):
    resource_class = DenominacionCargoResource
    list_display = ["denominacion"]
    ordering = ["denominacion"]
    search_fields = ["denominacion"]

class ApartadoCargoAdmin(ImportExportMixin, SimpleHistoryAdmin):
    resource_class = ApartadoCargoResource
    list_display = ["apartadocargo_denominacion"]
    ordering = ["apartadocargo_denominacion"]
    search_fields = ["apartadocargo_denominacion"]

class CEICAdmin(ImportExportMixin, SimpleHistoryAdmin):
    resource_class = CEICResource
    list_display = ["ceic"]
    ordering = ["ceic"]
    search_fields = ["ceic"]

class GrupoCargoAdmin(ImportExportMixin, SimpleHistoryAdmin):
    resource_class = GrupoCargoResource
    list_display = ["grupo_numero"]
    ordering = ["grupo_numero"]
    search_fields = ["grupo_numero"]

class ActividadEspecificaAdmin(ImportExportMixin, SimpleHistoryAdmin):
    resource_class = ActividadEspecificaResource
    list_display = ["actividad_especifica_codigo", "actividad_especifica_nombre"]
    ordering = ["actividad_especifica_codigo"]
    search_fields = ["actividad_especifica_nombre", "actividad_especifica_codigo"]

class UnidadOrganicaAdminMixin:
    """Admins del organigrama: las unidades dadas de baja se siguen listando (filtro
    "Activa"), pero no se ofrecen en los autocompletes de otros formularios."""

    def get_search_results(self, request, queryset, search_term):
        queryset, may_have_duplicates = super().get_search_results(request, queryset, search_term)
        if request.path.endswith("/autocomplete/"):
            queryset = queryset.filter(activo=True)
        return queryset, may_have_duplicates


class ReestructurarOficinasForm(forms.Form):
    destino = forms.ModelChoiceField(
        label="Oficina de destino", queryset=Oficina.objects.none(),
        help_text="Recibe a los agentes activos de las oficinas seleccionadas.",
    )
    motivo = forms.CharField(
        label="Motivo / instrumento", max_length=100,
        help_text="Queda en el historial de cada agente y oficina. Ej.: Resolución 1234/2026.",
    )
    fecha = forms.DateField(label="Fecha de baja", widget=forms.DateInput(attrs={"type": "date"}))
    dar_de_baja_unidades = forms.BooleanField(
        label="Dar de baja también la unidad del organigrama de cada oficina de origen, si queda vacía",
        required=False, initial=True,
    )

    def __init__(self, *args, origenes, **kwargs):
        super().__init__(*args, **kwargs)
        destinos = (
            Oficina.objects.filter(activo=True).exclude(pk__in=[o.pk for o in origenes])
            .select_related("cargo_directorio", "cargo_gerencia", "cargo_direccion", "cargo_departamento")
        )
        self.fields["destino"].queryset = destinos
        self.fields["destino"].choices = [("", "---------")] + sorted(
            ((o.pk, str(o)) for o in destinos), key=lambda opcion: opcion[1]
        )


@admin.action(description="Reestructurar: mover agentes a otra oficina y dar de baja las seleccionadas")
def reestructurar_oficinas(modeladmin, request, queryset):
    from personalizador.organigrama import agentes_afectados, reestructurar_oficinas as reestructurar

    origenes = list(queryset.select_related(
        "cargo_directorio", "cargo_gerencia", "cargo_direccion", "cargo_departamento",
    ))
    inactivas = [o for o in origenes if not o.activo]
    if inactivas:
        modeladmin.message_user(
            request, f"Ya están dadas de baja: {', '.join(map(str, inactivas))}.", messages.ERROR,
        )
        return None

    if "aplicar" in request.POST:
        form = ReestructurarOficinasForm(request.POST, origenes=origenes)
        if form.is_valid():
            try:
                resultado = reestructurar(
                    origenes, form.cleaned_data["destino"],
                    motivo=form.cleaned_data["motivo"], fecha=form.cleaned_data["fecha"],
                    dar_de_baja_unidades=form.cleaned_data["dar_de_baja_unidades"],
                )
            except ValidationError as e:
                form.add_error(None, e)
            else:
                modeladmin.message_user(request, (
                    f"Reestructuración aplicada: {len(resultado.agentes_movidos)} agente(s) y "
                    f"{len(resultado.designaciones_movidas)} designación(es) temporal(es) movidos a "
                    f"'{form.cleaned_data['destino']}'; {len(resultado.oficinas_dadas_de_baja)} oficina(s) dadas de baja."
                ), messages.SUCCESS)
                for unidad in resultado.unidades_dadas_de_baja:
                    modeladmin.message_user(
                        request, f"Dada de baja {unidad._meta.verbose_name.lower()} '{unidad}'.", messages.SUCCESS,
                    )
                for unidad, bloqueos in resultado.unidades_que_siguen_activas:
                    modeladmin.message_user(request, (
                        f"{unidad._meta.verbose_name} '{unidad}' sigue activa porque tiene {'; '.join(bloqueos)}."
                    ), messages.WARNING)
                return None
    else:
        form = ReestructurarOficinasForm(origenes=origenes, initial={"fecha": timezone.localdate()})

    agentes = list(agentes_afectados(origenes))
    ids = {o.pk for o in origenes}
    return TemplateResponse(request, "admin/personalizador/oficina/reestructurar.html", {
        **modeladmin.admin_site.each_context(request),
        "title": "Reestructurar oficinas",
        "opts": modeladmin.model._meta,
        "form": form,
        "origenes": origenes,
        "agentes_habituales": [a for a in agentes if a.oficina_id in ids],
        "agentes_designados": [a for a in agentes if a.cargo_interno_id in ids],
        "seleccionados": [o.pk for o in origenes],
        "action_checkbox_name": ACTION_CHECKBOX_NAME,
    })


class DesignacionAutoridadInline(admin.TabularInline):
    """Solo lectura: las designaciones se cargan desde "Designaciones de autoridad"."""
    model = DesignacionAutoridad
    extra = 0
    max_num = 0
    can_delete = False
    fields = ["designacion_agente", "designacion_caracter", "designacion_desde", "designacion_hasta", "designacion_resolucion", "designacion_decreto"]
    readonly_fields = fields
    show_change_link = True


class DesignacionAutoridadAdminForm(forms.ModelForm):
    class Meta:
        model = DesignacionAutoridad
        fields = "__all__"

    def clean(self):
        from personalizador.organigrama import validar_designacion

        datos = super().clean()
        if self.instance.pk:
            return datos
        unidades = [datos.get(f"designacion_{n}") for n in DesignacionAutoridad.NIVELES]
        unidades = [u for u in unidades if u is not None]
        if len(unidades) != 1:
            raise ValidationError("Elija exactamente una unidad (directorio, gerencia, dirección o departamento).")
        if datos.get("designacion_agente") and datos.get("designacion_desde"):
            validar_designacion(
                unidades[0], datos["designacion_agente"], desde=datos["designacion_desde"],
                resolucion=datos.get("designacion_resolucion"), decreto=datos.get("designacion_decreto"),
            )
        return datos


class DesignacionAutoridadAdmin(SimpleHistoryAdmin):
    """Alta de designaciones con personalizador.organigrama.designar_autoridad: cierra la
    anterior, actualiza la autoridad a cargo de la unidad y la designacion temporal del
    agente. Una designacion ya cargada solo admite corregir instrumento y observaciones."""
    form = DesignacionAutoridadAdminForm
    list_display = ["designacion_agente", "designacion_caracter", "unidad", "designacion_desde", "designacion_hasta", "designacion_importada"]
    list_select_related = ["designacion_agente", "designacion_directorio", "designacion_gerencia", "designacion_direccion", "designacion_departamento"]
    list_filter = ["designacion_caracter", "designacion_importada", ("designacion_hasta", admin.EmptyFieldListFilter)]
    search_fields = [
        "designacion_agente__agente_apellidos", "designacion_agente__agente_nombres",
        "designacion_directorio__directorio_nombre", "designacion_gerencia__gerencia_nombre",
        "designacion_direccion__direccion_nombre", "designacion_departamento__departamento_nombre",
    ]
    autocomplete_fields = ["designacion_directorio", "designacion_gerencia", "designacion_direccion", "designacion_departamento", "designacion_agente"]
    raw_id_fields = ["designacion_resolucion", "designacion_decreto"]

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return []
        return [
            "designacion_directorio", "designacion_gerencia", "designacion_direccion", "designacion_departamento",
            "designacion_agente", "designacion_caracter", "designacion_desde", "designacion_hasta", "designacion_importada",
        ]

    def has_delete_permission(self, request, obj=None):
        # Borrar la vigente dejaria la unidad con una autoridad que ya no figura en ningun lado.
        return False

    def save_model(self, request, obj, form, change):
        if change:
            return super().save_model(request, obj, form, change)
        from personalizador.organigrama import designar_autoridad

        designada = designar_autoridad(
            obj.unidad, obj.designacion_agente, caracter=obj.designacion_caracter, desde=obj.designacion_desde,
            resolucion=obj.designacion_resolucion, decreto=obj.designacion_decreto,
            observaciones=obj.designacion_observaciones,
        )
        obj.pk = designada.pk
        obj._state.adding = False


class OficinaAdmin(UnidadOrganicaAdminMixin, StrSelectRelatedAdminMixin, ImportExportMixin, SimpleHistoryAdmin):
    resource_class = OficinaResource
    list_display = ["__str__", "cargo_directorio", "cargo_gerencia", "cargo_direccion", "cargo_departamento", "activo", "fecha_baja", "sucesora"]
    str_select_related = ["cargo_directorio", "cargo_gerencia", "cargo_direccion", "cargo_departamento"]
    list_select_related = [
        "cargo_directorio", "cargo_gerencia", "cargo_direccion", "cargo_departamento",
        "sucesora__cargo_directorio", "sucesora__cargo_gerencia", "sucesora__cargo_direccion", "sucesora__cargo_departamento",
    ]
    actions = [reestructurar_oficinas]
    ordering = ["cargo_directorio__directorio_nombre", "cargo_gerencia__gerencia_nombre", "cargo_direccion__direccion_nombre", "cargo_departamento__departamento_nombre"]
    search_fields = ["cargo_gerencia__gerencia_nombre", "cargo_direccion__direccion_nombre", "cargo_departamento__departamento_nombre"]
    list_filter = ["activo", "cargo_gerencia"]
    autocomplete_fields = ["cargo_directorio", "cargo_gerencia", "cargo_direccion", "cargo_departamento", "sucesora"]

class CargoTipoAdmin(ImportExportMixin, SimpleHistoryAdmin):
    resource_class = CargoTipoResource
    list_display = ["cargotipo"]
    ordering = ["cargotipo"]
    search_fields = ["cargotipo"]

class DirectorioAdmin(UnidadOrganicaAdminMixin, ImportExportMixin, SimpleHistoryAdmin):
    resource_class = DirectorioResource
    list_display = ["directorio_nombre", "directorio_autoridad_a_cargo_fk", "directorio_cuof", "activo"]
    list_filter = ["activo"]
    list_select_related = ["directorio_autoridad_a_cargo_fk"]
    ordering = ["directorio_nombre"]
    search_fields = ["directorio_nombre"]
    readonly_fields = ["directorio_autoridad_a_cargo", "directorio_autoridad_a_cargo_fk"]
    inlines = [DesignacionAutoridadInline]

class GerenciaAdmin(UnidadOrganicaAdminMixin, ImportExportMixin, SimpleHistoryAdmin):
    resource_class = GerenciaResource
    list_display = ["gerencia_nombre", "gerencia_directorio", "gerencia_autoridad_a_cargo_fk", "gerencia_cuof", "activo"]
    list_select_related = ["gerencia_directorio", "gerencia_autoridad_a_cargo_fk"]
    ordering = ["gerencia_nombre"]
    search_fields = ["gerencia_nombre"]
    list_filter = ["activo", "gerencia_directorio"]
    autocomplete_fields = ["gerencia_directorio"]
    readonly_fields = ["gerencia_autoridad_a_cargo", "gerencia_autoridad_a_cargo_fk"]
    inlines = [DesignacionAutoridadInline]

class DireccionAdmin(UnidadOrganicaAdminMixin, ImportExportMixin, SimpleHistoryAdmin):
    resource_class = DireccionResource
    list_display = ["direccion_nombre", "direccion_directorio", "direccion_gerencia", "direccion_autoridad_a_cargo_fk", "direccion_cuof", "activo"]
    list_select_related = ["direccion_directorio", "direccion_gerencia", "direccion_autoridad_a_cargo_fk"]
    ordering = ["direccion_nombre"]
    search_fields = ["direccion_nombre"]
    list_filter = ["activo", "direccion_gerencia"]
    autocomplete_fields = ["direccion_directorio", "direccion_gerencia"]
    readonly_fields = ["direccion_autoridad_a_cargo", "direccion_autoridad_a_cargo_fk"]
    inlines = [DesignacionAutoridadInline]

class DepartamentoAdmin(UnidadOrganicaAdminMixin, ImportExportMixin, SimpleHistoryAdmin):
    resource_class = DepartamentoResource
    list_display = ["departamento_nombre", "departamento_direccion", "departamento_autoridad_a_cargo_fk", "departamento_cuof", "activo"]
    list_select_related = ["departamento_direccion", "departamento_autoridad_a_cargo_fk"]
    ordering = ["departamento_nombre"]
    search_fields = ["departamento_nombre"]
    list_filter = ["activo", "departamento_gerencia", "departamento_direccion"]
    autocomplete_fields = ["departamento_directorio", "departamento_gerencia", "departamento_direccion"]
    readonly_fields = ["departamento_autoridad_a_cargo", "departamento_autoridad_a_cargo_fk"]
    inlines = [DesignacionAutoridadInline]

class RepresentanteTecnicoAdmin(StrSelectRelatedAdminMixin, ImportExportMixin, SimpleHistoryAdmin):
    resource_class = RepresentanteTecnicoResource
    str_select_related = ["representantetecnico_profesion"]
    list_display = ["representantetecnico_nombre", "representantetecnico_apellido", "representantetecnico_cuil", "representantetecnico_matricula"]
    search_fields = ["representantetecnico_nombre", "representantetecnico_apellido", "representantetecnico_dni", "representantetecnico_cuil"]
    list_filter = ["representantetecnico_profesion"]
    autocomplete_fields = ["representantetecnico_profesion"]

class ComisionadoExternoAdmin(ImportExportMixin, SimpleHistoryAdmin):
    resource_class = ComisionadoExternoResource
    list_display = ["agente_nombreyapellido", "dni", "cuil", "institucion_origen"]
    search_fields = ["agente_nombres", "agente_apellidos", "dni", "cuil"]
    list_filter = ["sexo"]
    autocomplete_fields = ["sexo"]

class TipoLicenciaPermisoAdmin(SimpleHistoryAdmin):
    list_display = ["tipolicenciapermiso_articulo","tipolicenciapermiso_nombre", "tipolicenciapermiso_categoria", "tipolicenciapermiso_unidad", "tipolicenciapermiso_tope_cantidad", "tipolicenciapermiso_activo"]
    search_fields = ["tipolicenciapermiso_nombre"]
    list_filter = ["tipolicenciapermiso_categoria", "tipolicenciapermiso_activo"]

class PeriodoLicenciaAdmin(SimpleHistoryAdmin):
    list_display = ["periodolicencia_categoria", "periodolicencia_anio", "periodolicencia_apertura", "periodolicencia_fecha_limite_solicitud", "periodolicencia_turno1_desde", "periodolicencia_turno2_hasta"]
    list_filter = ["periodolicencia_categoria"]
    search_fields = ["periodolicencia_anio"]

class PeriodoLicenciaAgenteAdmin(StrSelectRelatedAdminMixin, SimpleHistoryAdmin):
    list_display = ["periodolicenciaagente_agente", "periodolicenciaagente_periodo", "periodolicenciaagente_dias_correspondientes"]
    str_select_related = ["periodolicenciaagente_agente", "periodolicenciaagente_periodo"]
    ordering = ["-periodolicenciaagente_periodo__periodolicencia_anio", "periodolicenciaagente_agente__agente_apellidos"]
    search_fields = ["periodolicenciaagente_agente__agente_nombreyapellido"]
    autocomplete_fields = ["periodolicenciaagente_agente", "periodolicenciaagente_periodo"]

class LicenciaPermisoAdmin(StrSelectRelatedAdminMixin, SimpleHistoryAdmin):
    list_display = ["licenciapermiso_agente", "licenciapermiso_tipo", "licenciapermiso_fecha_desde", "licenciapermiso_periodo", "licenciapermiso_anulada"]
    str_select_related = ["licenciapermiso_tipo", "licenciapermiso_agente"]
    list_select_related = ["licenciapermiso_periodo"]
    search_fields = ["licenciapermiso_agente__agente_nombreyapellido"]
    list_filter = ["licenciapermiso_anulada", "licenciapermiso_tipo__tipolicenciapermiso_categoria"]
    autocomplete_fields = ["licenciapermiso_agente", "licenciapermiso_tipo", "licenciapermiso_saldo_de_corte", "licenciapermiso_periodo"]

class CorteLicenciaAdmin(StrSelectRelatedAdminMixin, SimpleHistoryAdmin):
    list_display = ["cortelicencia_licencia", "cortelicencia_fecha_reintegro", "cortelicencia_dias_pendientes", "dias_restantes", "cortelicencia_fecha_vencimiento"]
    str_select_related = ["cortelicencia_licencia__licenciapermiso_tipo", "cortelicencia_licencia__licenciapermiso_agente"]
    ordering = ["-cortelicencia_fecha_reintegro"]
    search_fields = ["cortelicencia_licencia__licenciapermiso_agente__agente_nombreyapellido", "cortelicencia_nota_actuacion"]
    autocomplete_fields = ["cortelicencia_licencia"]

    def dias_restantes(self, obj):
        return obj.dias_restantes
    dias_restantes.short_description = "Días Restantes"

admin.site.register(Agente, AgenteAdmin)
admin.site.register(InstrumentoAgente, InstrumentoAgenteAdmin)
admin.site.register(GeneroAgente, GeneroAgenteAdmin)
admin.site.register(TituloProfesional, TituloProfesionalAdmin)
admin.site.register(Categoria, CategoriaAdmin)
admin.site.register(DenominacionCargo, DenominacionCargoAdmin)
admin.site.register(ApartadoCargo, ApartadoCargoAdmin)
admin.site.register(CEIC, CEICAdmin)
admin.site.register(GrupoCargo, GrupoCargoAdmin)
admin.site.register(ActividadEspecifica, ActividadEspecificaAdmin)
admin.site.register(Oficina, OficinaAdmin)
admin.site.register(DesignacionAutoridad, DesignacionAutoridadAdmin)
admin.site.register(CargoTipo, CargoTipoAdmin)
admin.site.register(Directorio, DirectorioAdmin)
admin.site.register(Gerencia, GerenciaAdmin)
admin.site.register(Direccion, DireccionAdmin)
admin.site.register(Departamento, DepartamentoAdmin)
admin.site.register(RepresentanteTecnico, RepresentanteTecnicoAdmin)
admin.site.register(ComisionadoExterno, ComisionadoExternoAdmin)
admin.site.register(TipoLicenciaPermiso, TipoLicenciaPermisoAdmin)
admin.site.register(PeriodoLicencia, PeriodoLicenciaAdmin)
admin.site.register(PeriodoLicenciaAgente, PeriodoLicenciaAgenteAdmin)
admin.site.register(LicenciaPermiso, LicenciaPermisoAdmin)
admin.site.register(CorteLicencia, CorteLicenciaAdmin)
