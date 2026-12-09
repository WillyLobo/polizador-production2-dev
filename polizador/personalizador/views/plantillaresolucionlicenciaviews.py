from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.utils.decorators import method_decorator
from django.shortcuts import render
from django.views import generic
from django.urls import reverse_lazy

from personalizador.models import PlantillaResolucionLicencia, TipoLicenciaPermiso
from personalizador.forms.resolucionlicenciaforms import PlantillaResolucionLicenciaForm
from personalizador.resolucion_licencia import MARCADORES, CONSIDERANDO_CIERRE, ARTICULO_CIERRE
from core.mixins import DeleteRelatedObjectsMixin


class PlantillaContextMixin:
	title = ""

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		context["title"] = self.title
		context["marcadores"] = [(f"{{{nombre}}}", desc, ejemplo) for nombre, (desc, ejemplo) in MARCADORES.items()]
		context["considerando_cierre"] = CONSIDERANDO_CIERRE
		context["articulo_cierre"] = ARTICULO_CIERRE
		return context


@method_decorator(login_required, name="dispatch")
class CrearPlantillaResolucionLicencia(PermissionRequiredMixin, PlantillaContextMixin, generic.CreateView):
	permission_required = "personalizador.add_plantillaresolucionlicencia"

	model = PlantillaResolucionLicencia
	template_name = "plantillaresolucionlicencia/form-plantillaresolucionlicencia.html"
	form_class = PlantillaResolucionLicenciaForm
	success_url = reverse_lazy("personalizador:lista-plantillaresolucionlicencias")
	title = "Nueva Plantilla de Resolución de Licencia"

	def get_initial(self):
		initial = super().get_initial()
		tipo_id = self.request.GET.get("tipo")
		if tipo_id:
			initial["plantilla_tipo"] = TipoLicenciaPermiso.objects.filter(pk=tipo_id).first()
		return initial


@method_decorator(login_required, name="dispatch")
class UpdatePlantillaResolucionLicencia(PermissionRequiredMixin, PlantillaContextMixin, generic.UpdateView):
	permission_required = "personalizador.change_plantillaresolucionlicencia"

	model = PlantillaResolucionLicencia
	template_name = "plantillaresolucionlicencia/form-plantillaresolucionlicencia.html"
	form_class = PlantillaResolucionLicenciaForm
	success_url = reverse_lazy("personalizador:lista-plantillaresolucionlicencias")
	title = "Editar Plantilla de Resolución de Licencia"


@method_decorator(login_required, name="dispatch")
class EliminarPlantillaResolucionLicencia(PermissionRequiredMixin, DeleteRelatedObjectsMixin, generic.DeleteView):
	permission_required = "personalizador.delete_plantillaresolucionlicencia"

	model = PlantillaResolucionLicencia
	template_name = "generic/confirm_delete.html"
	success_url = reverse_lazy("personalizador:lista-plantillaresolucionlicencias")


@login_required
@permission_required("personalizador.view_plantillaresolucionlicencia", raise_exception=True)
def PaginaListaPlantillaResolucionLicencias(request):
	context = {
		"plantillas": PlantillaResolucionLicencia.objects.select_related("plantilla_tipo"),
		"tipos_sin_plantilla": TipoLicenciaPermiso.objects.filter(
			tipolicenciapermiso_requiere_resolucion=True, plantilla_resolucion__isnull=True,
		),
	}
	return render(request, "Lista-plantillaresolucionlicencias.html", context)
