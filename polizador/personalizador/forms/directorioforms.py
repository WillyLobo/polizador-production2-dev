from django import forms
from personalizador import models
from core.widgets import DateHTMLWidget
from personalizador.views.ajaxviews import agentewidget

class DirectorioForm(forms.ModelForm):
	required_css_class = "required"

	class Meta:
		model = models.Directorio
		fields = (
			"directorio_nombre",
			"directorio_autoridad_a_cargo",
			"directorio_autoridad_a_cargo_fk",
			"directorio_cuof",
			"directorio_ungi",
			"activo",
			"fecha_baja",
		)
		widgets = {
			"directorio_nombre": forms.TextInput(attrs={"class": "form-control"}),
			"directorio_autoridad_a_cargo": forms.TextInput(attrs={"class": "form-control"}),
			"directorio_autoridad_a_cargo_fk": agentewidget(attrs={"class": "form-control customSelect2"}),
			"directorio_cuof": forms.TextInput(attrs={"class": "form-control"}),
			"directorio_ungi": forms.TextInput(attrs={"class": "form-control"}),
			"activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
			"fecha_baja": DateHTMLWidget(attrs={"class": "form-control", "type": "date"}),
		}
