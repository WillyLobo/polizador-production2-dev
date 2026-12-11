"""Formularios de las acciones del panel de la vista de edicion del organigrama."""
from django import forms
from django.utils import timezone

from core.widgets import DateHTMLWidget
from personalizador.organigrama import MODELOS_POR_NIVEL, NOMBRES_NIVEL, niveles_inferiores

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


class MoverUnidadForm(forms.Form):
	nuevo_padre = forms.ChoiceField(label="Pasa a depender de")
	motivo = forms.CharField(label="Motivo", max_length=100, required=False, help_text=MOTIVO_HELP,
		widget=forms.TextInput(attrs={"class": "form-control form-control-sm"}))

	def __init__(self, *args, opciones, **kwargs):
		"""opciones: {nivel: [unidades]} (organigrama.padres_posibles)."""
		super().__init__(*args, **kwargs)
		self.unidades = {}
		choices = [("", "---------")]
		for nivel, unidades in opciones.items():
			if not unidades:
				continue
			grupo = []
			for unidad in unidades:
				clave = f"{nivel}-{unidad.pk}"
				self.unidades[clave] = unidad
				grupo.append((clave, str(unidad)))
			choices.append((NOMBRES_NIVEL[nivel], grupo))
		self.fields["nuevo_padre"].choices = choices
		self.fields["nuevo_padre"].widget.attrs["class"] = "form-select form-select-sm"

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
