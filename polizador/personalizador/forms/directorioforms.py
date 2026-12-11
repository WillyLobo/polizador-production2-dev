from django import forms
from personalizador import models
from core.widgets import DateHTMLWidget

class DirectorioForm(forms.ModelForm):
	required_css_class = "required"

	class Meta:
		model = models.Directorio
		fields = (
			"directorio_nombre",
			"directorio_cuof",
			"directorio_ungi",
			"activo",
			"fecha_baja",
		)
		widgets = {
			"directorio_nombre": forms.TextInput(attrs={"class": "form-control"}),
			"directorio_cuof": forms.TextInput(attrs={"class": "form-control"}),
			"directorio_ungi": forms.TextInput(attrs={"class": "form-control"}),
			"activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
			"fecha_baja": DateHTMLWidget(attrs={"class": "form-control", "type": "date"}),
		}
