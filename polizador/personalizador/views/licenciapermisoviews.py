from collections import Counter
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.db import transaction
from django.utils.decorators import method_decorator
from django.http import Http404, HttpResponse, HttpResponseServerError
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views import generic

from personalizador.models import LicenciaPermiso, Agente, CorteLicencia, PeriodoLicenciaAgente, PlantillaResolucionLicencia
from personalizador.forms.licenciapermisoforms import LicenciaPermisoForm, DevolucionHorasPermisoFormset
from personalizador.licencias import (
	antiguedad_meses, cupo_congelado, cupos_desactualizados, dias_usados, resumen_agente, saldos_pendientes_agente, get_periodo,
	periodo_anual_vigente, tipo_anual_invierno,
	LICENCIA_ANUAL_ORDINARIA_NOMBRE, LICENCIA_ANUAL_INVIERNO_NOMBRE,
)
from personalizador import resolucion_licencia
from personalizador.forms.resolucionlicenciaforms import BloqueTextoFormSet, textos_de_formset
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
		"cupo": cupo_congelado(agente, anio),
	}
	return render(request, "licenciapermiso/control-licencias.html", context)


@login_required
@permission_required("personalizador.change_periodolicenciaagente", raise_exception=True)
def PaginaListaCuposDesactualizados(request):
	"""Agentes cuyo cupo congelado no coincide con su legajo, para actualizarlos."""
	filas = cupos_desactualizados()
	por_anio = sorted(Counter(fila["anio"] for fila in filas).items(), reverse=True)
	try:
		anio = int(request.GET["anio"])
	except (KeyError, ValueError):
		anio = None
	return render(request, "licenciapermiso/lista-cupos-desactualizados.html", {
		"filas": [fila for fila in filas if anio is None or fila["anio"] == anio],
		"por_anio": por_anio,
		"total": len(filas),
		"anio": anio,
		"origen": "listado-anio" if anio else "listado",
	})


@login_required
@permission_required("personalizador.change_periodolicenciaagente", raise_exception=True)
def recalcular_cupo_agente(request, pk, anio):
	"""Reemplaza el cupo congelado de un período Anual por el que corresponde al legajo
	actual. El GET muestra ambos valores; el POST aplica solo el valor que se confirmó."""
	agente = get_object_or_404(Agente, pk=pk)
	# Desde el listado de cupos desactualizados se vuelve al listado (con su filtro de
	# año), para seguir con el próximo agente. El form postea a la misma URL, con `origen`.
	origen = request.GET.get("origen")
	if origen in ("listado", "listado-anio"):
		volver = reverse("personalizador:lista-cupos-desactualizados")
		if origen == "listado-anio":
			volver += f"?anio={anio}"
	else:
		volver = f"{reverse('personalizador:control-licencias-agente', args=[agente.pk])}?anio={anio}"

	if request.method == "POST":
		with transaction.atomic():
			# Bloquea la fila para que dos confirmaciones simultáneas no se pisen.
			list(PeriodoLicenciaAgente.objects.select_for_update().filter(
				periodolicenciaagente_agente=agente, periodolicenciaagente_periodo__periodolicencia_anio=anio))
			cupo = cupo_congelado(agente, anio)
			if cupo and cupo["desactualizado"]:
				confirmado = (request.POST.get("guardado"), request.POST.get("calculado"))
				if confirmado != (str(cupo["guardado"]), str(cupo["calculado"])):
					messages.warning(request, "Los datos cambiaron desde que se abrió la página. Revise los valores y confirme de nuevo.")
					return redirect(request.get_full_path())
				snapshot = cupo["snapshot"]
				snapshot.periodolicenciaagente_dias_correspondientes = cupo["calculado"]
				snapshot.save()
				messages.success(request, f"Cupo {anio} de {agente.agente_apellidoynombre_coma} actualizado: de {cupo['guardado']} a {cupo['calculado']} días.")
				return redirect(volver)
	else:
		cupo = cupo_congelado(agente, anio)

	if not cupo or not cupo["desactualizado"]:
		if not agente.fecha_ingreso:
			messages.error(request, "El agente no tiene cargada la fecha de ingreso: cárguela en su ficha antes de recalcular el cupo.")
		else:
			messages.info(request, f"El cupo {anio} ya está actualizado.")
		return redirect(volver)

	tipo_anual, _ = tipo_anual_invierno()
	usados = dias_usados(agente, tipo_anual, anio) if tipo_anual else 0
	anios, meses = divmod(antiguedad_meses(agente, date(anio, 12, 31)), 12)
	return render(request, "licenciapermiso/recalcular-cupo.html", {
		"agente": agente,
		"anio": anio,
		"cupo": cupo,
		"usados": usados,
		"disponibles_guardado": cupo["guardado"] - usados,
		"disponibles_calculado": cupo["calculado"] - usados,
		"antiguedad_anios": anios,
		"antiguedad_meses": meses,
		"periodo_anterior": anio < periodo_anual_vigente(),
		"volver": volver,
	})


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
	"""Revisión/edición de considerandos y artículos (del 1º al anteúltimo) antes de
	generar el .docx. El "Por ello;" y el artículo de cierre son fijos."""
	licencia = _licencia_con_actuacion(pk)
	if EncabezadoDocumento.vigente() is None:
		return HttpResponseServerError(SIN_ENCABEZADO)

	if request.method == "POST" and request.POST.get("accion") == "restablecer":
		licencia.licenciapermiso_texto_resolucion = None
		licencia.save(update_fields=["licenciapermiso_texto_resolucion"])
		return redirect("personalizador:resolucion-licenciapermiso-texto", pk=licencia.pk)

	error = None
	if request.method == "POST":
		parrafo_formset = BloqueTextoFormSet(request.POST, prefix="parrafos")
		articulo_formset = BloqueTextoFormSet(request.POST, prefix="articulos")
		if parrafo_formset.is_valid() and articulo_formset.is_valid():
			parrafos = textos_de_formset(parrafo_formset)
			articulos = textos_de_formset(articulo_formset)
			if not parrafos or not articulos:
				error = "La resolución necesita al menos un considerando y el Artículo 1º."
			else:
				licencia.licenciapermiso_texto_resolucion = {"parrafos": parrafos, "articulos": articulos}
				licencia.save(update_fields=["licenciapermiso_texto_resolucion"])
				if request.POST.get("accion") == "guardar":
					return redirect(licencia.get_absolute_url())
				return redirect("personalizador:resolucion-licenciapermiso-docx", pk=licencia.pk)
	else:
		parrafos, articulos = resolucion_licencia.texto_vigente(licencia)
		parrafo_formset = BloqueTextoFormSet(prefix="parrafos", initial=[{"texto": t} for t in parrafos])
		articulo_formset = BloqueTextoFormSet(prefix="articulos", initial=[{"texto": t} for t in articulos])

	tiene_plantilla = PlantillaResolucionLicencia.objects.filter(plantilla_tipo_id=licencia.licenciapermiso_tipo_id).exists()
	context = {
		"licencia": licencia,
		"visto": resolucion_licencia.visto_texto(licencia),
		"parrafo_formset": parrafo_formset,
		"articulo_formset": articulo_formset,
		"considerando_cierre": resolucion_licencia.CONSIDERANDO_CIERRE,
		"articulo_cierre": resolucion_licencia.ARTICULO_CIERRE,
		"tiene_plantilla": tiene_plantilla,
		"error": error,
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
