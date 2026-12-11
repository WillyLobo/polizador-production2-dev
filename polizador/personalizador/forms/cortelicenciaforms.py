from django import forms

from personalizador import models
from core.widgets import DateHTMLWidget

class CorteLicenciaForm(forms.ModelForm):
	required_css_class = "required"

	class Meta:
		model = models.CorteLicencia
		fields = (
			"cortelicencia_licencia",
			"cortelicencia_fecha_reintegro",
			"cortelicencia_dias_gozados",
			"cortelicencia_dias_pendientes",
			"cortelicencia_fecha_vencimiento",
			"cortelicencia_motivo",
			"cortelicencia_nota_jurisdiccion",
			"cortelicencia_nota_numero",
			"cortelicencia_nota_ano",
			"cortelicencia_adjunto",
		)
		# "Fecha de Reintegro" confundía: se interpretaba como el día en que el agente
		# vuelve a trabajar, pero los días gozados se cuentan hasta esta fecha inclusive.
		labels = {
			"cortelicencia_fecha_reintegro": "Fecha hasta",
		}
		help_texts = {
			"cortelicencia_fecha_reintegro": "Último día de licencia que el agente gozó (inclusive).",
			"cortelicencia_dias_gozados": "Días efectivamente usados hasta la fecha hasta (inclusive).",
		}
		widgets = {
			"cortelicencia_licencia": forms.HiddenInput(),
			"cortelicencia_fecha_reintegro": DateHTMLWidget(attrs={"class": "form-control", "type": "date"}),
			"cortelicencia_dias_gozados": forms.NumberInput(attrs={"class": "form-control"}),
			"cortelicencia_dias_pendientes": forms.NumberInput(attrs={"class": "form-control"}),
			"cortelicencia_fecha_vencimiento": DateHTMLWidget(attrs={"class": "form-control", "type": "date"}),
			"cortelicencia_motivo": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
			"cortelicencia_nota_jurisdiccion": forms.TextInput(attrs={"class": "form-control"}),
			"cortelicencia_nota_numero": forms.NumberInput(attrs={"class": "form-control"}),
			"cortelicencia_nota_ano": forms.NumberInput(attrs={"class": "form-control"}),
		}
