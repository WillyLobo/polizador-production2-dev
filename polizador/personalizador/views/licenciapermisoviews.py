from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.utils.decorators import method_decorator
from django.http import Http404, HttpResponse, HttpResponseServerError
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse_lazy
from django.utils import timezone
from django.views import generic

from personalizador.models import LicenciaPermiso, Agente, CorteLicencia
from personalizador.forms.licenciapermisoforms import LicenciaPermisoForm, DevolucionHorasPermisoFormset
from personalizador.licencias import (
	resumen_agente, saldos_pendientes_agente, get_periodo,
	LICENCIA_ANUAL_ORDINARIA_NOMBRE, LICENCIA_ANUAL_INVIERNO_NOMBRE,
)
from personalizador import resolucion_licencia
from secretariador.forms.textoactuacionform import ArticuloUnoForm, ParrafoFormSet
from secretariador.models import EncabezadoDocumento
from core.mixins import DeleteRelatedObjectsMixin, FormsetViewMixin

@method_decorator(login_required, name="dispatch")
class EliminarLicenciaPermiso(PermissionRequiredMixin, DeleteRelatedObjectsMixin, generic.DeleteView):
	permission_required = "personalizador.delete_licenciapermiso"

	model = LicenciaPermiso
	template_name = "generic/confirm_delete.html"
	success_url = reverse_lazy("personalizador:lista-licenciapermisos")


@method_decorator(login_required, name="dispatch")
class CrearLicenciaPermiso(PermissionRequiredMixin, FormsetViewMixin, generic.CreateView):
	permission_required = "personalizador.add_licenciapermiso"
	formset_name = DevolucionHorasPermisoFormset
	view_type = "create"

	model = LicenciaPermiso
	template_name = "licenciapermiso/crear-licenciapermiso.html"
	form_class = LicenciaPermisoForm
	success_url = reverse_lazy("personalizador:lista-licenciapermisos")

	title = "Registrar Licencia/Permiso"

	def get_title(self):
		return self.title

	def get_initial(self):
		initial = super().get_initial()
		corte_id = self.request.GET.get("saldo_de_corte")
		agente_id = self.request.GET.get("agente")
		if corte_id:
			corte = get_object_or_404(CorteLicencia, pk=corte_id)
			licencia_original = corte.cortelicencia_licencia
			initial["licenciapermiso_saldo_de_corte"] = corte
			initial["licenciapermiso_agente"] = licencia_original.licenciapermiso_agente
			initial["licenciapermiso_tipo"] = licencia_original.licenciapermiso_tipo
		elif agente_id:
			initial["licenciapermiso_agente"] = get_object_or_404(Agente, pk=agente_id)
		initial.setdefault("licenciapermiso_actuacion_ano", timezone.now().year)
		return initial

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		context["title"] = self.get_title()
		return context


@method_decorator(login_required, name="dispatch")
class UpdateLicenciaPermiso(PermissionRequiredMixin, FormsetViewMixin, generic.UpdateView):
	permission_required = "personalizador.change_licenciapermiso"
	formset_name = DevolucionHorasPermisoFormset
	view_type = "update"

	model = LicenciaPermiso
	template_name = "licenciapermiso/update-licenciapermiso.html"
	form_class = LicenciaPermisoForm
	success_url = reverse_lazy("personalizador:lista-licenciapermisos")


@method_decorator(login_required, name="dispatch")
class VerLicenciaPermiso(PermissionRequiredMixin, generic.DetailView):
	permission_required = "personalizador.view_licenciapermiso"

	model = LicenciaPermiso
	template_name = "licenciapermiso/ver-licenciapermiso.html"

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		context["es_licencia_anual"] = self.object.licenciapermiso_tipo.tipolicenciapermiso_nombre in (
			LICENCIA_ANUAL_ORDINARIA_NOMBRE, LICENCIA_ANUAL_INVIERNO_NOMBRE,
		)
		return context


@login_required
@permission_required('personalizador.view_licenciapermiso', raise_exception=True)
def PaginaListaLicenciaPermisos(request):
	template_name = "Lista-licenciapermisos.html"

	return render(request, template_name, {"solo_pendientes": request.GET.get("pendientes") == "1"})


@login_required
@permission_required('personalizador.view_licenciapermiso', raise_exception=True)
def ControlLicenciasAgente(request, pk):
	agente = get_object_or_404(Agente, pk=pk)
	try:
		anio = int(request.GET.get("anio", timezone.now().year))
	except (TypeError, ValueError):
		anio = timezone.now().year

	context = {
		"agente": agente,
		"anio": anio,
		"anios": range(timezone.now().year - 5, timezone.now().year + 1),
		"resumen": resumen_agente(agente, anio),
		"saldos_pendientes": saldos_pendientes_agente(agente),
		"periodo_anual": get_periodo("LOR_ANUAL", anio),
		"periodo_invierno": get_periodo("LOR_INVIERNO", anio),
	}
	return render(request, "licenciapermiso/control-licencias.html", context)


def _licencia_con_actuacion(pk):
	licencia = get_object_or_404(LicenciaPermiso, pk=pk)
	if not licencia.tiene_actuacion:
		raise Http404("La licencia no tiene N° de Actuación Electrónica.")
	return licencia


SIN_ENCABEZADO = (
	"No hay ningún documento base cargado. Subí uno desde "
	"\"Actualizar Encabezado\" antes de generar resoluciones."
)


@login_required
@permission_required("personalizador.change_licenciapermiso", raise_exception=True)
def editar_texto_resolucion_licencia(request, pk):
	"""Revisión/edición de considerandos y Artículo 1º antes de generar el .docx
	(equivalente a secretariador.views.textoactuacionviews.revisar_texto_actuacion,
	sin el Artículo 2º de montos propio de viáticos)."""
	licencia = _licencia_con_actuacion(pk)
	if EncabezadoDocumento.vigente() is None:
		return HttpResponseServerError(SIN_ENCABEZADO)

	if request.method == "POST":
		parrafo_formset = ParrafoFormSet(request.POST, prefix="parrafos")
		articulo_uno_form = ArticuloUnoForm(request.POST, prefix="articulo_uno")
		if parrafo_formset.is_valid() and articulo_uno_form.is_valid():
			licencia.licenciapermiso_texto_resolucion = {
				"parrafos": [form.cleaned_data["texto"] for form in parrafo_formset],
				"articulo_uno": articulo_uno_form.cleaned_data["articulo_uno"],
			}
			licencia.save(update_fields=["licenciapermiso_texto_resolucion"])
			if request.POST.get("accion") == "guardar":
				return redirect(licencia.get_absolute_url())
			return redirect("personalizador:resolucion-licenciapermiso-docx", pk=licencia.pk)
	else:
		parrafos, articulo_uno = resolucion_licencia.texto_vigente(licencia)
		parrafo_formset = ParrafoFormSet(prefix="parrafos", initial=[{"texto": t} for t in parrafos])
		articulo_uno_form = ArticuloUnoForm(prefix="articulo_uno", initial={"articulo_uno": articulo_uno})

	context = {
		"licencia": licencia,
		"visto": resolucion_licencia.visto_texto(licencia),
		"parrafo_formset": parrafo_formset,
		"articulo_uno_form": articulo_uno_form,
		"considerandos_fijos": resolucion_licencia.CONSIDERANDOS_FIJOS_FINALES,
		"articulos_fijos": [(n, t) for n, t in enumerate(resolucion_licencia.ARTICULOS_FIJOS, start=2)],
	}
	return render(request, "licenciapermiso/editar-texto-resolucion.html", context)


@login_required
@permission_required("personalizador.change_licenciapermiso", raise_exception=True)
def resolucion_licencia_docx(request, pk):
	licencia = _licencia_con_actuacion(pk)
	try:
		out = resolucion_licencia.generar_docx(licencia)
	except EncabezadoDocumento.DoesNotExist:
		return HttpResponseServerError(SIN_ENCABEZADO)
	response = HttpResponse(out.read(), content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
	response["Content-Disposition"] = f'attachment; filename="{licencia.actuacion_display}.docx"'
	return response
