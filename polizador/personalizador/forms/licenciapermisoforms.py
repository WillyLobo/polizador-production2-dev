from django import forms
from django.forms.models import inlineformset_factory

from personalizador import models
from personalizador.views.ajaxviews import (
	agentewidget, tipolicenciapermisowidget,
	instrumentoresolucionpresidenciawidget, instrumentodecretowidget, instrumentomemorandumwidget,
	cortelicenciawidget,
)
from core.widgets import DateHTMLWidget

class LicenciaPermisoForm(forms.ModelForm):
	required_css_class = "required"

	class Meta:
		model = models.LicenciaPermiso
		fields = (
			"licenciapermiso_agente",
			"licenciapermiso_tipo",
			"licenciapermiso_actuacion_jurisdiccion",
			"licenciapermiso_actuacion_ano",
			"licenciapermiso_actuacion_numero",
			"licenciapermiso_fecha_otorgamiento",
			"licenciapermiso_fecha_desde",
			"licenciapermiso_fecha_hasta",
			"licenciapermiso_cantidad",
			"licenciapermiso_motivo",
			"licenciapermiso_saldo_de_corte",
			"licenciapermiso_instrumento_resolucion",
			"licenciapermiso_instrumento_decreto",
			"licenciapermiso_instrumento_memorandum",
			"licenciapermiso_adjunto",
			"licenciapermiso_anulada",
		)
		widgets = {
			"licenciapermiso_agente": agentewidget(attrs={"class": "form-control customSelect2"}),
			"licenciapermiso_tipo": tipolicenciapermisowidget(attrs={"class": "form-control customSelect2"}),
			"licenciapermiso_actuacion_jurisdiccion": forms.TextInput(attrs={"class": "form-control"}),
			"licenciapermiso_actuacion_ano": forms.NumberInput(attrs={"class": "form-control"}),
			"licenciapermiso_actuacion_numero": forms.NumberInput(attrs={"class": "form-control"}),
			"licenciapermiso_fecha_otorgamiento": DateHTMLWidget(attrs={"class": "form-control", "type": "date"}),
			"licenciapermiso_fecha_desde": DateHTMLWidget(attrs={"class": "form-control", "type": "date"}),
			"licenciapermiso_fecha_hasta": DateHTMLWidget(attrs={"class": "form-control", "type": "date"}),
			"licenciapermiso_cantidad": forms.NumberInput(attrs={"class": "form-control"}),
			"licenciapermiso_motivo": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
			"licenciapermiso_saldo_de_corte": cortelicenciawidget(attrs={"class": "form-control customSelect2"}),
			"licenciapermiso_instrumento_resolucion": instrumentoresolucionpresidenciawidget(attrs={"class": "form-control customSelect2"}),
			"licenciapermiso_instrumento_decreto": instrumentodecretowidget(attrs={"class": "form-control customSelect2"}),
			"licenciapermiso_instrumento_memorandum": instrumentomemorandumwidget(attrs={"class": "form-control customSelect2"}),
			"licenciapermiso_anulada": forms.CheckboxInput(attrs={"class": "form-check-input"}),
		}

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		# Con la Resolución ya vinculada, los datos que ella aprueba quedan
		# bloqueados (la regla de fondo está en LicenciaPermiso.clean).
		instancia = self.instance
		if instancia.pk and instancia.tiene_actuacion and instancia.licenciapermiso_instrumento_resolucion_id:
			for campo in models.CAMPOS_RESOLUCION_LICENCIA:
				nombre = campo.removesuffix("_id")
				if nombre in self.fields:
					self.fields[nombre].disabled = True
					self.fields[nombre].help_text = "Bloqueado: la licencia ya tiene su Resolución. Quite la resolución para corregirlo."

	def clean(self):
		cleaned_data = super().clean()
		fecha_desde = cleaned_data.get("licenciapermiso_fecha_desde")
		fecha_hasta = cleaned_data.get("licenciapermiso_fecha_hasta")
		if fecha_desde and fecha_hasta and fecha_hasta < fecha_desde:
			self.add_error("licenciapermiso_fecha_hasta", "No puede ser anterior a la fecha desde.")
		return cleaned_data

class DevolucionHorasPermisoForm(forms.ModelForm):
	class Meta:
		model = models.DevolucionHorasPermiso
		fields = (
			"devolucionhoras_fecha",
			"devolucionhoras_cantidad",
			"devolucionhoras_observaciones",
		)
		widgets = {
			"devolucionhoras_fecha": DateHTMLWidget(attrs={"class": "form-control", "type": "date"}),
			"devolucionhoras_cantidad": forms.NumberInput(attrs={"class": "form-control"}),
			"devolucionhoras_observaciones": forms.TextInput(attrs={"class": "form-control"}),
		}

DevolucionHorasPermisoFormset = inlineformset_factory(
	parent_model=models.LicenciaPermiso,
	model=models.DevolucionHorasPermiso,
	form=DevolucionHorasPermisoForm,
	fk_name="devolucionhoras_licencia",
	extra=1,
	can_delete=True,
)
