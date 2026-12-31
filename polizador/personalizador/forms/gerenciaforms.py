from django import forms
from personalizador import models
from core.widgets import DateHTMLWidget
from personalizador.views.ajaxviews import directoriowidget

class GerenciaForm(forms.ModelForm):
	required_css_class = "required"

	class Meta:
		model = models.Gerencia
		fields = (
			"gerencia_directorio",
			"gerencia_nombre",
			"gerencia_cuof",
			"gerencia_ungi",
			"gerencia_responsabilidadprimaria",
			"activo",
			"fecha_baja",
		)
		widgets = {
			"gerencia_directorio": directoriowidget(attrs={"class": "form-control customSelect2"}),
			"gerencia_nombre": forms.TextInput(attrs={"class": "form-control"}),
			"gerencia_cuof": forms.TextInput(attrs={"class": "form-control"}),
			"gerencia_ungi": forms.TextInput(attrs={"class": "form-control"}),
			"gerencia_responsabilidadprimaria": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
			"activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
			"fecha_baja": DateHTMLWidget(attrs={"class": "form-control", "type": "date"}),
		}
