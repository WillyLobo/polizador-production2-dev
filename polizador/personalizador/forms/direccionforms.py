from django import forms
from personalizador import models
from core.widgets import DateHTMLWidget
from personalizador.views.ajaxviews import directoriowidget, gerenciawidget

class DireccionForm(forms.ModelForm):
	required_css_class = "required"

	class Meta:
		model = models.Direccion
		fields = (
			"direccion_directorio",
			"direccion_gerencia",
			"direccion_nombre",
			"direccion_cuof",
			"direccion_ungi",
			"direccion_responsabilidadprimaria",
			"activo",
			"fecha_baja",
		)
		widgets = {
			"direccion_directorio": directoriowidget(attrs={"class": "form-control customSelect2"}),
			"direccion_gerencia": gerenciawidget(attrs={"class": "form-control customSelect2"}),
			"direccion_nombre": forms.TextInput(attrs={"class": "form-control"}),
			"direccion_cuof": forms.TextInput(attrs={"class": "form-control"}),
			"direccion_ungi": forms.TextInput(attrs={"class": "form-control"}),
			"direccion_responsabilidadprimaria": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
			"activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
			"fecha_baja": DateHTMLWidget(attrs={"class": "form-control", "type": "date"}),
		}
