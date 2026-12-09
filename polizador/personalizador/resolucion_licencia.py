"""
Texto y documento .docx de la Resolución de Presidencia que aprueba una
licencia/permiso cargada con N° de Actuación Electrónica.

Mismo esquema que las resoluciones de viáticos (secretariador): el cuerpo se
arma párrafo a párrafo con python-docx sobre el documento base vigente
(`EncabezadoDocumento`), reutilizando los helpers de formato de
`secretariador.docx_builder`.

Origen del texto, en orden de prioridad:
1. El texto editado para esa licencia (`licenciapermiso_texto_resolucion`).
2. La plantilla del tipo de licencia (`PlantillaResolucionLicencia`), con sus
   marcadores reemplazados por los datos de la licencia.
3. El texto automático armado acá (`calcular_texto_automatico`).

Considerandos y artículos (del 1º al anteúltimo) son editables; el "Por ello;"
final y el artículo de cierre son fijos.
"""
import io
import re

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH

from secretariador.docx_builder import add_considerando, add_heading_bloque, add_heading_inline
from secretariador.models import EncabezadoDocumento

CONSIDERANDO_CIERRE = "Por ello;"
ARTICULO_CIERRE = "Regístrese, comuníquese y archívese."

CONSIDERANDO_FACULTAD = "Que el suscripto se encuentra facultado para el dictado del presente acto;"
ARTICULO_RRHH = "Por la Dirección de Recursos Humanos, tómese conocimiento y notifíquese a quien corresponda."

REMUNERACION_TEXTO = {
	"SI": "con goce de haberes",
	"NO": "sin goce de haberes",
	"PA": "con goce parcial de haberes",
}

# Marcadores disponibles en las plantillas: nombre -> (descripción, ejemplo).
MARCADORES = {
	"agente": ("Artículo, abreviatura, nombre y DNI", "el agente Sr. Juan Perez – D.N.I. Nº30.111.222"),
	"al_agente": ("Igual que {agente}, precedido de \"a\"", "al agente Sr. Juan Perez – D.N.I. Nº30.111.222 / a la agente ..."),
	"el_la": ("Artículo según el género del agente", "el / la"),
	"nombre": ("Nombre y apellido", "Juan Perez"),
	"dni": ("DNI con puntos", "30.111.222"),
	"tipo": ("Nombre del tipo de licencia", "Asuntos Particulares"),
	"articulo_ley": ("Artículo de la Ley 645-A", "Art. 40 de la Ley Nº645-A (antes Ley Nº3521)"),
	"cantidad": ("Cantidad y unidad", "10 días corridos"),
	"periodo": ("Período", "desde el 01/03/2026 hasta el 10/03/2026 inclusive"),
	"fecha_desde": ("Fecha desde", "01/03/2026"),
	"fecha_hasta": ("Fecha hasta (vacío si no tiene)", "10/03/2026"),
	"remuneracion": ("Goce de haberes", "sin goce de haberes"),
	"actuacion": ("N° de Actuación Electrónica", "E10-2026-123-AE"),
	"motivo": ("Motivo cargado en la licencia", "..."),
}

_MARCADOR_RE = re.compile(r"\{([^{}]*)\}")


def marcadores_invalidos(texto):
	"""Marcadores entre llaves que no existen en MARCADORES (sin repetir, en orden)."""
	vistos = []
	for nombre in _MARCADOR_RE.findall(texto or ""):
		if nombre not in MARCADORES and nombre not in vistos:
			vistos.append(nombre)
	return vistos


def _reemplazar(texto, valores):
	# Reemplazo explícito (no str.format): solo nombres conocidos, sin acceso a
	# atributos ni especificadores de formato.
	return _MARCADOR_RE.sub(lambda m: valores.get(m.group(1), m.group(0)), texto)


def _fecha(d):
	return d.strftime("%d/%m/%Y")


def _dni(agente):
	return "{:,}".format(int(agente.dni)).replace(",", ".")


def _es_masculino(agente):
	return agente.sexo.generoagente_nombre == "Masculino"


def _agente_texto(agente):
	"""'el agente Sr. Juan Perez – D.N.I. Nº30.111.222'"""
	articulo = "el" if _es_masculino(agente) else "la"
	abreviatura = f"{agente.abreviatura} " if agente.abreviatura else ""
	return f"{articulo} agente {abreviatura}{agente.agente_nombres} {agente.agente_apellidos} – D.N.I. Nº{_dni(agente)}"


def _articulo_ley(tipo):
	if tipo.tipolicenciapermiso_articulo:
		return f"{tipo.tipolicenciapermiso_articulo} de la Ley Nº645-A (antes Ley Nº3521)"
	return "la Ley Nº645-A (antes Ley Nº3521)"


def _periodo_texto(licencia):
	desde = licencia.licenciapermiso_fecha_desde
	hasta = licencia.licenciapermiso_fecha_hasta
	if hasta and hasta != desde:
		return f"desde el {_fecha(desde)} hasta el {_fecha(hasta)} inclusive"
	if hasta == desde:
		return f"el día {_fecha(desde)}"
	return f"a partir del {_fecha(desde)}"


def _cantidad_texto(licencia):
	unidad = licencia.licenciapermiso_tipo.get_tipolicenciapermiso_unidad_display().lower()
	cantidad = licencia.licenciapermiso_cantidad
	if cantidad == 1:
		unidad = {"días corridos": "día corrido", "días hábiles": "día hábil", "horas": "hora"}.get(unidad, unidad)
	return f"{cantidad} {unidad}"


def valores_marcadores(licencia):
	tipo = licencia.licenciapermiso_tipo
	agente = licencia.licenciapermiso_agente
	hasta = licencia.licenciapermiso_fecha_hasta
	return {
		"agente": _agente_texto(agente),
		"al_agente": ("al" if _es_masculino(agente) else "a la") + _agente_texto(agente)[len("el" if _es_masculino(agente) else "la"):],
		"el_la": "el" if _es_masculino(agente) else "la",
		"nombre": f"{agente.agente_nombres} {agente.agente_apellidos}",
		"dni": _dni(agente),
		"tipo": tipo.tipolicenciapermiso_nombre,
		"articulo_ley": _articulo_ley(tipo),
		"cantidad": _cantidad_texto(licencia),
		"periodo": _periodo_texto(licencia),
		"fecha_desde": _fecha(licencia.licenciapermiso_fecha_desde),
		"fecha_hasta": _fecha(hasta) if hasta else "",
		"remuneracion": REMUNERACION_TEXTO.get(tipo.tipolicenciapermiso_remunerada, ""),
		"actuacion": licencia.actuacion_display or "",
		"motivo": licencia.licenciapermiso_motivo or "",
	}


def visto_texto(licencia):
	return f"La Actuación Electrónica Nº{licencia.actuacion_display}; y "


def calcular_texto_automatico(licencia):
	"""Texto armado por el sistema para tipos sin plantilla: (considerandos, artículos)."""
	tipo = licencia.licenciapermiso_tipo
	v = valores_marcadores(licencia)

	parrafos = [
		f"Que por la misma {v['agente']}, solicita licencia por {v['tipo']}, "
		f"prevista en el {v['articulo_ley']}, por el término de {v['cantidad']} {v['periodo']};",
	]
	if tipo.tipolicenciapermiso_requiere_certificado:
		parrafos.append("Que la solicitud se encuentra respaldada por la certificación correspondiente, conforme lo exige la normativa vigente;")
	requisitos = f"Que la Dirección de Recursos Humanos informa que {v['el_la']} agente reúne los requisitos exigidos para acceder al beneficio solicitado"
	if tipo.tipolicenciapermiso_antiguedad_meses:
		requisitos += f", contando con la antigüedad mínima de {tipo.tipolicenciapermiso_antiguedad_meses} meses requerida"
	parrafos.append(requisitos + ";")
	if v["remuneracion"]:
		parrafos.append(f"Que corresponde otorgar la licencia solicitada {v['remuneracion']};")
	parrafos.append(CONSIDERANDO_FACULTAD)

	articulo_uno = (
		f"Otórgase {v['al_agente']}, licencia por {v['tipo']} ({v['articulo_ley']})"
		+ (f", {v['remuneracion']}" if v["remuneracion"] else "")
		+ f", por el término de {v['cantidad']} {v['periodo']}, conforme con el Visto y Considerando de la presente."
	)
	return parrafos, [articulo_uno, ARTICULO_RRHH]


def calcular_texto(licencia):
	"""Texto por defecto (sin ediciones de la licencia): plantilla del tipo si
	existe, si no el automático. Devuelve (considerandos, artículos)."""
	from personalizador.models import PlantillaResolucionLicencia

	plantilla = PlantillaResolucionLicencia.objects.filter(plantilla_tipo_id=licencia.licenciapermiso_tipo_id).first()
	if plantilla is None:
		return calcular_texto_automatico(licencia)
	valores = valores_marcadores(licencia)
	return (
		[_reemplazar(b, valores) for b in plantilla.bloques(plantilla.plantilla_considerandos)],
		[_reemplazar(b, valores) for b in plantilla.bloques(plantilla.plantilla_articulos)],
	)


def texto_vigente(licencia):
	"""(considerandos, artículos): el texto editado si existe, si no el por defecto."""
	texto = licencia.licenciapermiso_texto_resolucion
	if texto:
		if "articulos" in texto:
			return texto["parrafos"], texto["articulos"]
		# Formato anterior (solo Artículo 1º editable).
		return texto["parrafos"], [texto["articulo_uno"], ARTICULO_RRHH]
	return calcular_texto(licencia)


def build_resolucion_licencia_docx(base_docx_file, *, visto, parrafos, articulos):
	doc = Document(base_docx_file)

	add_heading_inline(doc, "VISTO: ", visto)
	add_heading_bloque(doc, "CONSIDERANDO:")
	for parrafo in list(parrafos) + [CONSIDERANDO_CIERRE]:
		add_considerando(doc, parrafo)

	add_heading_bloque(doc, "EL PRESIDENTE DEL INSTITUTO PROVINCIAL DE DESARROLLO URBANO Y VIVIENDA", jc=WD_ALIGN_PARAGRAPH.CENTER, keep_with_next=True)
	add_heading_bloque(doc, "RESUELVE:", jc=WD_ALIGN_PARAGRAPH.CENTER, before=0, after=0, line=None)

	for numero, texto in enumerate(list(articulos) + [ARTICULO_CIERRE], start=1):
		add_heading_inline(doc, f"Artículo {numero}º: ", texto, before=240, after=0)

	out = io.BytesIO()
	doc.save(out)
	out.seek(0)
	return out


def generar_docx(licencia):
	"""Devuelve un BytesIO con la resolución, sobre el encabezado vigente.
	Lanza EncabezadoDocumento.DoesNotExist si no hay documento base cargado."""
	encabezado = EncabezadoDocumento.vigente()
	if encabezado is None:
		raise EncabezadoDocumento.DoesNotExist
	with encabezado.encabezadodocumento_archivo.open("rb") as f:
		base_docx = io.BytesIO(f.read())
	parrafos, articulos = texto_vigente(licencia)
	return build_resolucion_licencia_docx(base_docx, visto=visto_texto(licencia), parrafos=parrafos, articulos=articulos)
