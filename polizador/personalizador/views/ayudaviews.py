from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.utils.decorators import method_decorator
from django.views import generic

from personalizador.resolucion_licencia import MARCADORES, CONSIDERANDO_CIERRE, ARTICULO_CIERRE


@method_decorator(login_required, name="dispatch")
class ManualPlantillasResolucionLicenciaView(PermissionRequiredMixin, generic.TemplateView):
	permission_required = "personalizador.view_plantillaresolucionlicencia"
	template_name = "ayuda/manual-plantillas-resolucion-licencia.html"

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		# Misma fuente que la tabla del formulario de plantillas, para que el
		# manual no se desactualice si se agregan marcadores.
		context["marcadores"] = [(f"{{{nombre}}}", desc, ejemplo) for nombre, (desc, ejemplo) in MARCADORES.items()]
		context["considerando_cierre"] = CONSIDERANDO_CIERRE
		context["articulo_cierre"] = ARTICULO_CIERRE
		return context


@method_decorator(login_required, name="dispatch")
class ManualOrganigramaView(PermissionRequiredMixin, generic.TemplateView):
	permission_required = "personalizador.view_directorio"
	template_name = "ayuda/manual-organigrama.html"
