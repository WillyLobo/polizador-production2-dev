from django import forms
from django.core.exceptions import ValidationError
from secretariador.models import InstrumentosLegalesMemorandum, InstrumentosLegalesDecretos, InstrumentosLegalesResoluciones
from carga.views.ajaxviews import (
	localidadmultiplewidget,
	)
from core.widgets import DateHTMLWidget, CustomCheckboxInput
from core.mixins import BaseFormMixin
from datetime import datetime

class InstrumentosLegalesMemorandumForm(BaseFormMixin, forms.ModelForm):
    class Meta:
        model = InstrumentosLegalesMemorandum
        fields = (
            "instrumentolegalmemorandum_tipo",
            "instrumentolegalmemorandum_numero",
            "instrumentolegalmemorandum_ano",
            "instrumentolegalmemorandum_fecha_aprobacion",
            "instrumentolegalmemorandum_descripcion",
            "instrumentolegalmemorandum",
            "instrumentolegalmemorandum_document"
        )
        widgets = {
            "instrumentolegalmemorandum_tipo":forms.Select(attrs={
                "class":"form-control customSelect2"
            }),
            "instrumentolegalmemorandum_numero":forms.TextInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegalmemorandum_ano":forms.TextInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegalmemorandum_fecha_aprobacion":DateHTMLWidget(attrs={
                "type":"date",
                "class":"form-control",
                "autocomplete":"off"
                }),
            "instrumentolegalmemorandum_descripcion":forms.TextInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegalmemorandum":forms.ClearableFileInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegalmemorandum_document":forms.Textarea(attrs={
                "class":"form-control",
                "rows":10,
                "cols":50,
                "readonly":"readonly"
            }),
        }

    def __init__(self, *args, **kwargs):
        super(type(self), self).__init__(*args, **kwargs)
        self.fields['instrumentolegalmemorandum_tipo'].initial = "P"
        self.fields['instrumentolegalmemorandum_ano'].initial = datetime.now().year

class InstrumentosLegalesDecretosForm(BaseFormMixin, forms.ModelForm):
    class Meta:
        model = InstrumentosLegalesDecretos
        fields = (
            "instrumentolegaldecretos_tipo",
            "instrumentolegaldecretos_numero",
            "instrumentolegaldecretos_ano",
            "instrumentolegaldecretos_fecha_aprobacion",
            "instrumentolegaldecretos_descripcion",
            "instrumentolegaldecretos",
            "instrumentolegaldecretos_document",
            "instrumentolegaldecretos_establece_licencia_anual",
            "instrumentolegaldecretos_establece_licencia_invierno",
        )
        widgets = {
            "instrumentolegaldecretos_tipo":forms.Select(attrs={
                "class":"form-control customSelect2"
            }),
            "instrumentolegaldecretos_numero":forms.TextInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegaldecretos_ano":forms.TextInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegaldecretos_fecha_aprobacion":DateHTMLWidget(attrs={
                "type":"date",
                "class":"form-control",
                "autocomplete":"off"
                }),
            "instrumentolegaldecretos_descripcion":forms.TextInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegaldecretos":forms.ClearableFileInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegaldecretos_document":forms.Textarea(attrs={
                "class":"form-control",
                "rows":10,
                "cols":50,
                "readonly":"readonly"
            }),
            "instrumentolegaldecretos_establece_licencia_anual":CustomCheckboxInput(attrs={
                "class":"form-check-input"
            }),
            "instrumentolegaldecretos_establece_licencia_invierno":CustomCheckboxInput(attrs={
                "class":"form-check-input"
            }),
        }

    def __init__(self, *args, **kwargs):
        super(type(self), self).__init__(*args, **kwargs)
        self.fields['instrumentolegaldecretos_tipo'].initial = "P"
        self.fields['instrumentolegaldecretos_ano'].initial = datetime.now().year

class ResolucionUnicaMixin:
    """Valida unique_resolucion_1 aunque el acta este vacia o no figure en el form.

    Las Resoluciones de Presidencia se guardan con acta="", y Django excluye ese campo de la
    validacion del modelo (blank=False), con lo que saltea la constraint entera y el duplicado
    termina en un IntegrityError (500). El acta se reincorpora solo para las constraints."""

    def validate_constraints(self):
        exclude = self._get_validation_exclusions()
        if "instrumentolegalresoluciones_acta" not in self.errors:
            exclude.discard("instrumentolegalresoluciones_acta")
        try:
            self.instance.validate_constraints(exclude=exclude)
        except ValidationError as e:
            self._update_errors(e)

class InstrumentosLegalesResolucionesPresidenciaForm(ResolucionUnicaMixin, BaseFormMixin, forms.ModelForm):
    class Meta:
        model = InstrumentosLegalesResoluciones
        fields = (
            "instrumentolegalresoluciones_tipo",
            "instrumentolegalresoluciones_numero",
            "instrumentolegalresoluciones_ano",
            "instrumentolegalresoluciones_fecha_aprobacion",
            "instrumentolegalresoluciones_descripcion",
            "instrumentolegalresoluciones",
            "instrumentolegalresoluciones_document",
            "instrumentolegalresoluciones_estado_escaneo",
            "instrumentolegalresoluciones_ad_referendum",
        )
        widgets = {
            "instrumentolegalresoluciones_tipo":forms.Select(attrs={
                "class":"form-control customSelect2"
            }),
            "instrumentolegalresoluciones_numero":forms.TextInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegalresoluciones_ano":forms.TextInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegalresoluciones_fecha_aprobacion":DateHTMLWidget(attrs={
                "type":"date",
                "class":"form-control",
                "autocomplete":"off"
                }),
            "instrumentolegalresoluciones_descripcion":forms.TextInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegalresoluciones":forms.ClearableFileInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegalresoluciones_document":forms.Textarea(attrs={
                "class":"form-control",
                "rows":10,
                "cols":50,
                "readonly":"readonly"
            }),
            "instrumentolegalresoluciones_estado_escaneo":forms.Select(attrs={
                "class":"form-control customSelect2"
            }),
            "instrumentolegalresoluciones_ad_referendum":CustomCheckboxInput(attrs={
                "class":"form-check-input"
            }),
        }

    def __init__(self, *args, **kwargs):
        super(type(self), self).__init__(*args, **kwargs)
        self.fields['instrumentolegalresoluciones_tipo'].initial = "P"
        self.fields['instrumentolegalresoluciones_ano'].initial = datetime.now().year

class InstrumentosLegalesResolucionesDirectorioForm(BaseFormMixin, forms.ModelForm):
    class Meta:
        model = InstrumentosLegalesResoluciones
        fields = (
            "instrumentolegalresoluciones_tipo",
            "instrumentolegalresoluciones_numero",
            "instrumentolegalresoluciones_acta",
            "instrumentolegalresoluciones_ano",
            "instrumentolegalresoluciones_fecha_aprobacion",
            "instrumentolegalresoluciones_descripcion",
            "instrumentolegalresoluciones",
            "instrumentolegalresoluciones_document",
            "instrumentolegalresoluciones_estado_escaneo",
        )
        widgets = {
            "instrumentolegalresoluciones_tipo":forms.Select(attrs={
                "class":"form-control customSelect2"
            }),
            "instrumentolegalresoluciones_numero":forms.TextInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegalresoluciones_acta":forms.TextInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegalresoluciones_ano":forms.TextInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegalresoluciones_fecha_aprobacion":DateHTMLWidget(attrs={
                "type":"date",
                "class":"form-control",
                "autocomplete":"off"
                }),
            "instrumentolegalresoluciones_descripcion":forms.TextInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegalresoluciones":forms.ClearableFileInput(attrs={
                "class":"form-control"
            }),
            "instrumentolegalresoluciones_document":forms.Textarea(attrs={
                "class":"form-control",
                "rows":10,
                "cols":50,
                "readonly":"readonly"
            }),
            "instrumentolegalresoluciones_estado_escaneo":forms.Select(attrs={
                "class":"form-control customSelect2"
            }),
        }

    def __init__(self, *args, **kwargs):
        super(type(self), self).__init__(*args, **kwargs)
        self.fields['instrumentolegalresoluciones_tipo'].initial = "D"
        self.fields['instrumentolegalresoluciones_ano'].initial = datetime.now().year
class InstrumentosLegalesResolucionesPopupForm(ResolucionUnicaMixin, BaseFormMixin, forms.ModelForm):
    """Alta rapida de una Resolucion (Presidencia o Directorio) desde el boton "+" de un
    select2 (ej. instrumentos del Agente). El PDF es opcional: si no se sube, lo completa
    sync_resoluciones_sgt."""
    class Meta:
        model = InstrumentosLegalesResoluciones
        fields = (
            "instrumentolegalresoluciones_tipo",
            "instrumentolegalresoluciones_numero",
            "instrumentolegalresoluciones_acta",
            "instrumentolegalresoluciones_ano",
            "instrumentolegalresoluciones_fecha_aprobacion",
            "instrumentolegalresoluciones_descripcion",
            "instrumentolegalresoluciones",
        )
        widgets = {
            "instrumentolegalresoluciones_tipo": forms.Select(attrs={"class": "form-control"}),
            "instrumentolegalresoluciones_numero": forms.TextInput(attrs={"class": "form-control"}),
            "instrumentolegalresoluciones_acta": forms.TextInput(attrs={"class": "form-control"}),
            "instrumentolegalresoluciones_ano": forms.TextInput(attrs={"class": "form-control"}),
            "instrumentolegalresoluciones_fecha_aprobacion": DateHTMLWidget(attrs={"type": "date", "class": "form-control", "autocomplete": "off"}),
            "instrumentolegalresoluciones_descripcion": forms.TextInput(attrs={"class": "form-control"}),
            "instrumentolegalresoluciones": forms.ClearableFileInput(attrs={"class": "form-control"}),
        }
        help_texts = {
            "instrumentolegalresoluciones_acta": "Solo para Resoluciones de Directorio.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["instrumentolegalresoluciones_tipo"].initial = "P"
        self.fields["instrumentolegalresoluciones_ano"].initial = datetime.now().year
        self.fields["instrumentolegalresoluciones_acta"].required = False
        self.fields["instrumentolegalresoluciones_descripcion"].required = False

    def clean(self):
        cleaned_data = super().clean()
        tipo = cleaned_data.get("instrumentolegalresoluciones_tipo")
        acta = (cleaned_data.get("instrumentolegalresoluciones_acta") or "").strip()
        if tipo == "D":
            if not acta:
                self.add_error("instrumentolegalresoluciones_acta", "El acta es obligatoria para las Resoluciones de Directorio.")
            elif acta.isdigit():
                acta = acta.zfill(2)  # Las actas cargadas se guardan con 2 digitos ("09").
        else:
            # Presidencia no lleva acta: es lo que esperan el matcher y sync_resoluciones_sgt.
            acta = ""
        cleaned_data["instrumentolegalresoluciones_acta"] = acta
        return cleaned_data

class InstrumentosLegalesDecretosPopupForm(BaseFormMixin, forms.ModelForm):
    """Alta rapida de un Decreto desde el boton "+" de un select2. PDF opcional (ver
    InstrumentosLegalesResolucionesPopupForm)."""
    class Meta:
        model = InstrumentosLegalesDecretos
        fields = (
            "instrumentolegaldecretos_tipo",
            "instrumentolegaldecretos_numero",
            "instrumentolegaldecretos_ano",
            "instrumentolegaldecretos_fecha_aprobacion",
            "instrumentolegaldecretos_descripcion",
            "instrumentolegaldecretos",
        )
        widgets = {
            "instrumentolegaldecretos_tipo": forms.Select(attrs={"class": "form-control"}),
            "instrumentolegaldecretos_numero": forms.TextInput(attrs={"class": "form-control"}),
            "instrumentolegaldecretos_ano": forms.TextInput(attrs={"class": "form-control"}),
            "instrumentolegaldecretos_fecha_aprobacion": DateHTMLWidget(attrs={"type": "date", "class": "form-control", "autocomplete": "off"}),
            "instrumentolegaldecretos_descripcion": forms.TextInput(attrs={"class": "form-control"}),
            "instrumentolegaldecretos": forms.ClearableFileInput(attrs={"class": "form-control"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["instrumentolegaldecretos_tipo"].initial = "P"
        self.fields["instrumentolegaldecretos_ano"].initial = datetime.now().year
        self.fields["instrumentolegaldecretos_descripcion"].initial = ""
        self.fields["instrumentolegaldecretos_descripcion"].required = False
