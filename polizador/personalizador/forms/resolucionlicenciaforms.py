from django import forms

from personalizador import models


class BloqueTextoForm(forms.Form):
	"""Un considerando o un artículo editable de la resolución de una licencia."""
	texto = forms.CharField(label="", widget=forms.Textarea(attrs={"rows": 3, "class": "form-control"}))


# Se pueden agregar (JS con empty_form) y quitar (DELETE) bloques.
BloqueTextoFormSet = forms.formset_factory(BloqueTextoForm, extra=0, can_delete=True)


def textos_de_formset(formset):
	return [
		form.cleaned_data["texto"] for form in formset
		if form.cleaned_data and not form.cleaned_data.get("DELETE")
	]


# Texto de ejemplo que se muestra como placeholder (guía, no se guarda): un
# bloque por párrafo, separados por una línea en blanco, con marcadores.
EJEMPLO_CONSIDERANDOS = (
	"Ej.:\n"
	"Que por la misma {agente}, solicita licencia por {tipo}, prevista en el {articulo_ley}, "
	"por el término de {cantidad} {periodo};\n"
	"\n"
	"Que la Dirección de Recursos Humanos informa que {el_la} agente reúne los requisitos "
	"exigidos para acceder al beneficio solicitado;\n"
	"\n"
	"Que el suscripto se encuentra facultado para el dictado del presente acto;"
)
EJEMPLO_ARTICULOS = (
	"Ej.:\n"
	"Otórgase {al_agente}, licencia por {tipo} ({articulo_ley}), {remuneracion}, "
	"por el término de {cantidad} {periodo}, conforme con el Visto y Considerando de la presente.\n"
	"\n"
	"Por la Dirección de Recursos Humanos, tómese conocimiento y notifíquese a quien corresponda."
)


class PlantillaResolucionLicenciaForm(forms.ModelForm):
	required_css_class = "required"

	class Meta:
		model = models.PlantillaResolucionLicencia
		fields = (
			"plantilla_tipo",
			"plantilla_considerandos",
			"plantilla_articulos",
		)
		widgets = {
			"plantilla_tipo": forms.Select(attrs={"class": "form-control customSelect2"}),
			"plantilla_considerandos": forms.Textarea(attrs={"class": "form-control", "rows": 12, "placeholder": EJEMPLO_CONSIDERANDOS}),
			"plantilla_articulos": forms.Textarea(attrs={"class": "form-control", "rows": 8, "placeholder": EJEMPLO_ARTICULOS}),
		}

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		# Solo tipos que se aprueban por resolución (más el actual, por si se desmarcó).
		qs = models.TipoLicenciaPermiso.objects.filter(tipolicenciapermiso_requiere_resolucion=True)
		if self.instance.pk:
			qs = qs | models.TipoLicenciaPermiso.objects.filter(pk=self.instance.plantilla_tipo_id)
		self.fields["plantilla_tipo"].queryset = qs.distinct()
