"""Formularios de las acciones del panel de la vista de edicion del organigrama."""
from django import forms
from django.utils import timezone

from carga.forms.mixins import AddRelatedPermissionMixin
from core.widgets import DateHTMLWidget
from personalizador.models import Agente, DesignacionAutoridad
from personalizador.organigrama import MODELOS_POR_NIVEL, NOMBRES_NIVEL, niveles_inferiores, validar_designacion
from personalizador.views.ajaxviews import agenteactivowidget, decretoagentewidget, resolucionagentewidget
from secretariador.models import InstrumentosLegalesDecretos, InstrumentosLegalesResoluciones

MOTIVO_HELP = "Opcional. Queda en el historial (ej. Resolución 1234/2026)."


def form_datos_unidad(nivel):
	"""ModelForm con los datos propios de una unidad (sin dependencia, autoridad ni estado,
	que tienen su propia accion)."""
	modelo = MODELOS_POR_NIVEL[nivel]
	campos = [f"{nivel}_nombre", f"{nivel}_cuof", f"{nivel}_ungi"]
	widgets = {campo: forms.TextInput(attrs={"class": "form-control form-control-sm"}) for campo in campos}
	if any(f.name == f"{nivel}_responsabilidadprimaria" for f in modelo._meta.get_fields()):
		campos.append(f"{nivel}_responsabilidadprimaria")
		widgets[f"{nivel}_responsabilidadprimaria"] = forms.Textarea(attrs={"class": "form-control form-control-sm", "rows": 4})
	return forms.modelform_factory(modelo, fields=campos, widgets=widgets)


class AgregarDependienteForm(forms.Form):
	nivel = forms.ChoiceField(label="Tipo de unidad")
	nombre = forms.CharField(label="Nombre", max_length=200, widget=forms.TextInput(attrs={"class": "form-control form-control-sm"}))
	cuof = forms.CharField(label="CUOF", max_length=10, widget=forms.TextInput(attrs={"class": "form-control form-control-sm"}))
	ungi = forms.CharField(label="UNGI", max_length=10, required=False, widget=forms.TextInput(attrs={"class": "form-control form-control-sm"}))

	def __init__(self, *args, padre, niveles_permitidos, **kwargs):
		super().__init__(*args, **kwargs)
		self.fields["nivel"].choices = [
			(nivel, NOMBRES_NIVEL[nivel]) for nivel in niveles_inferiores(padre.NIVEL) if nivel in niveles_permitidos
		]
		self.fields["nivel"].widget.attrs["class"] = "form-select form-select-sm"


def _elegir_unidad(campo, opciones):
	"""Carga en `campo` (ChoiceField) las unidades de `opciones` ({nivel: [unidades]}),
	agrupadas por nivel, con valores "nivel-pk". Devuelve {valor: unidad}."""
	unidades = {}
	choices = [("", "---------")]
	for nivel, lista in opciones.items():
		if not lista:
			continue
		grupo = []
		for unidad in lista:
			clave = f"{nivel}-{unidad.pk}"
			unidades[clave] = unidad
			grupo.append((clave, str(unidad)))
		choices.append((NOMBRES_NIVEL[nivel], grupo))
	campo.choices = choices
	campo.widget.attrs["class"] = "form-select form-select-sm"
	return unidades


class MoverUnidadForm(forms.Form):
	nuevo_padre = forms.ChoiceField(label="Pasa a depender de")
	motivo = forms.CharField(label="Motivo", max_length=100, required=False, help_text=MOTIVO_HELP,
		widget=forms.TextInput(attrs={"class": "form-control form-control-sm"}))

	def __init__(self, *args, opciones, **kwargs):
		"""opciones: {nivel: [unidades]} (organigrama.padres_posibles)."""
		super().__init__(*args, **kwargs)
		self.unidades = _elegir_unidad(self.fields["nuevo_padre"], opciones)

	def clean_nuevo_padre(self):
		return self.unidades[self.cleaned_data["nuevo_padre"]]


class BajaUnidadForm(forms.Form):
	fecha = forms.DateField(label="Fecha de baja", widget=DateHTMLWidget(attrs={"class": "form-control form-control-sm", "type": "date"}))
	motivo = forms.CharField(label="Motivo", max_length=100, required=False, help_text=MOTIVO_HELP,
		widget=forms.TextInput(attrs={"class": "form-control form-control-sm"}))

	def __init__(self, *args, **kwargs):
		kwargs.setdefault("initial", {"fecha": timezone.localdate()})
		super().__init__(*args, **kwargs)


class MotivoForm(forms.Form):
	motivo = forms.CharField(label="Motivo", max_length=100, required=False, help_text=MOTIVO_HELP,
		widget=forms.TextInput(attrs={"class": "form-control form-control-sm"}))


INSTRUMENTO_HELP = "Resolución o decreto que dispone la designación (uno u otro). Se puede cargar después."


class DesignarAutoridadForm(AddRelatedPermissionMixin, forms.Form):
	agente = forms.ModelChoiceField(
		label="Agente", queryset=Agente.objects.filter(activo=True),
		widget=agenteactivowidget(attrs={"class": "form-control", "data-placeholder": "Buscar por apellido o nombre"}),
	)
	caracter = forms.ChoiceField(label="Carácter", choices=DesignacionAutoridad.CARACTER_CHOICES)
	desde = forms.DateField(label="Desde", widget=DateHTMLWidget(attrs={"class": "form-control form-control-sm", "type": "date"}))
	resolucion = forms.ModelChoiceField(
		label="Resolución", required=False, queryset=InstrumentosLegalesResoluciones.objects.all(),
		widget=resolucionagentewidget(attrs={"class": "form-control", "data-placeholder": "Buscar resolución (ej. 1234/2026)"}), help_text=INSTRUMENTO_HELP,
	)
	decreto = forms.ModelChoiceField(
		label="Decreto", required=False, queryset=InstrumentosLegalesDecretos.objects.all(),
		widget=decretoagentewidget(attrs={"class": "form-control", "data-placeholder": "Buscar decreto (ej. 1234/2026)"}),
	)
	observaciones = forms.CharField(label="Observaciones", required=False, widget=forms.Textarea(attrs={"class": "form-control form-control-sm", "rows": 2}))

	def __init__(self, *args, unidad=None, **kwargs):
		super().__init__(*args, **kwargs)
		self.unidad = unidad
		self.fields["caracter"].widget.attrs["class"] = "form-select form-select-sm"
		self.fields["caracter"].help_text = (
			"Interino o a cargo: si el agente es de otra oficina, se le carga la designación temporal en esta unidad."
		)

	def clean(self):
		datos = super().clean()
		if self.unidad is not None and datos.get("agente") and datos.get("desde"):
			validar_designacion(
				self.unidad, datos["agente"], desde=datos["desde"],
				resolucion=datos.get("resolucion"), decreto=datos.get("decreto"),
			)
		return datos


class InstrumentoDesignacionForm(AddRelatedPermissionMixin, forms.ModelForm):
	"""Corrige el instrumento y las observaciones de una designacion ya cargada (ej. las
	importadas, que no tienen instrumento)."""

	class Meta:
		model = DesignacionAutoridad
		fields = ["designacion_resolucion", "designacion_decreto", "designacion_observaciones"]
		widgets = {
			"designacion_resolucion": resolucionagentewidget(attrs={"class": "form-control", "data-placeholder": "Buscar resolución (ej. 1234/2026)"}),
			"designacion_decreto": decretoagentewidget(attrs={"class": "form-control", "data-placeholder": "Buscar decreto (ej. 1234/2026)"}),
			"designacion_observaciones": forms.Textarea(attrs={"class": "form-control form-control-sm", "rows": 2}),
		}
		help_texts = {"designacion_resolucion": "Una resolución o un decreto, no ambos."}


class ReestructurarUnidadForm(forms.Form):
	destino = forms.ChoiceField(label="Unidad que la absorbe")
	motivo = forms.CharField(label="Motivo / instrumento", max_length=100,
		help_text="Queda en el historial de cada agente y de la unidad. Ej.: Resolución 1234/2026.",
		widget=forms.TextInput(attrs={"class": "form-control form-control-sm"}))
	fecha = forms.DateField(label="Fecha", widget=DateHTMLWidget(attrs={"class": "form-control form-control-sm", "type": "date"}))

	def __init__(self, *args, opciones, **kwargs):
		kwargs.setdefault("initial", {"fecha": timezone.localdate()})
		super().__init__(*args, **kwargs)
		self.unidades = _elegir_unidad(self.fields["destino"], opciones)

	def clean_destino(self):
		return self.unidades[self.cleaned_data["destino"]]


class MoverAgentesForm(forms.Form):
	agentes = forms.ModelMultipleChoiceField(queryset=Agente.objects.filter(activo=True), widget=forms.MultipleHiddenInput,
		error_messages={"required": "Elegí al menos un agente de la lista."})
	destino = forms.ChoiceField(label="Pasan a")
	motivo = forms.CharField(label="Motivo", max_length=100, required=False, help_text=MOTIVO_HELP,
		widget=forms.TextInput(attrs={"class": "form-control form-control-sm"}))

	def __init__(self, *args, opciones, **kwargs):
		super().__init__(*args, **kwargs)
		self.unidades = _elegir_unidad(self.fields["destino"], opciones)

	def clean_destino(self):
		return self.unidades[self.cleaned_data["destino"]]


class CargaOrganigramaForm(AddRelatedPermissionMixin, forms.Form):
	resolucion = forms.ModelChoiceField(
		label="Resolución", required=False, queryset=InstrumentosLegalesResoluciones.objects.all(),
		widget=resolucionagentewidget(attrs={"class": "form-control", "data-placeholder": "Buscar resolución (ej. 1234/2026)"}),
	)
	decreto = forms.ModelChoiceField(
		label="Decreto", required=False, queryset=InstrumentosLegalesDecretos.objects.all(),
		widget=decretoagentewidget(attrs={"class": "form-control", "data-placeholder": "Buscar decreto (ej. 1234/2026)"}),
	)
	texto = forms.CharField(
		label="Otro instrumento", max_length=200, required=False,
		widget=forms.TextInput(attrs={"class": "form-control form-control-sm", "placeholder": "Ej. Decreto Provincial 821/2026"}),
		help_text="Si no está cargado en el sistema.",
	)
	vigencia = forms.DateField(
		label="Vigencia desde", widget=DateHTMLWidget(attrs={"class": "form-control form-control-sm", "type": "date"}),
		help_text="Los cambios que cargues rigen desde este día.",
	)

	def clean(self):
		datos = super().clean()
		if bool(datos.get("resolucion")) + bool(datos.get("decreto")) + bool((datos.get("texto") or "").strip()) != 1:
			raise forms.ValidationError("Indicá un instrumento: una resolución, un decreto u otro (texto), uno solo.")
		if datos.get("vigencia") and datos["vigencia"] > timezone.localdate():
			self.add_error("vigencia", "La vigencia no puede ser posterior a hoy.")
		return datos
