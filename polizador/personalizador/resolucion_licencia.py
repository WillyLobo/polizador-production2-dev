"""
Texto y documento .docx de la Resolución de Presidencia que aprueba una
licencia/permiso cargada con N° de Actuación Electrónica.

Mismo esquema que las resoluciones de viáticos (secretariador): el cuerpo se
arma párrafo a párrafo con python-docx sobre el documento base vigente
(`EncabezadoDocumento`), reutilizando los helpers de formato de
`secretariador.docx_builder`. Los considerandos y el Artículo 1º son
editables desde la web (`licenciapermiso_texto_resolucion`); el resto es fijo.
"""
import io

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH

from secretariador.docx_builder import add_considerando, add_heading_bloque, add_heading_inline
from secretariador.models import EncabezadoDocumento

CONSIDERANDOS_FIJOS_FINALES = [
	"Que el suscripto se encuentra facultado para el dictado del presente acto;",
	"Por ello;",
]

ARTICULOS_FIJOS = [
	"Por la Dirección de Recursos Humanos, tómese conocimiento y notifíquese a quien corresponda.",
	"Regístrese, comuníquese y archívese.",
]

REMUNERACION_TEXTO = {
	"SI": "con goce de haberes",
	"NO": "sin goce de haberes",
	"PA": "con goce parcial de haberes",
}


def _fecha(d):
	return d.strftime("%d/%m/%Y")


def _dni(agente):
	return "{:,}".format(int(agente.dni)).replace(",", ".")


def _es_masculino(agente):
	return agente.sexo.generoagente_nombre == "Masculino"


def _agente_texto(agente):
	"""'el Sr. Juan Perez – D.N.I. Nº30.111.222'"""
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


def visto_texto(licencia):
	return f"La Actuación Electrónica Nº{licencia.actuacion_display}; y "


def calcular_texto(licencia):
	"""Texto por defecto (considerandos y Artículo 1º) armado con los datos
	actuales de la licencia y de su tipo."""
	tipo = licencia.licenciapermiso_tipo
	agente = licencia.licenciapermiso_agente
	remuneracion = REMUNERACION_TEXTO.get(tipo.tipolicenciapermiso_remunerada, "")

	parrafos = [
		f"Que por la misma {_agente_texto(agente)}, solicita licencia por {tipo.tipolicenciapermiso_nombre}, "
		f"prevista en el {_articulo_ley(tipo)}, por el término de {_cantidad_texto(licencia)} {_periodo_texto(licencia)};",
	]
	if tipo.tipolicenciapermiso_requiere_certificado:
		parrafos.append("Que la solicitud se encuentra respaldada por la certificación correspondiente, conforme lo exige la normativa vigente;")
	requisitos = "Que la Dirección de Recursos Humanos informa que " + ("el" if _es_masculino(agente) else "la") + " agente reúne los requisitos exigidos para acceder al beneficio solicitado"
	if tipo.tipolicenciapermiso_antiguedad_meses:
		requisitos += f", contando con la antigüedad mínima de {tipo.tipolicenciapermiso_antiguedad_meses} meses requerida"
	parrafos.append(requisitos + ";")
	if remuneracion:
		parrafos.append(f"Que corresponde otorgar la licencia solicitada {remuneracion};")

	articulo_uno = (
		f"Otórgase a {_agente_texto(agente)}, licencia por {tipo.tipolicenciapermiso_nombre} ({_articulo_ley(tipo)})"
		+ (f", {remuneracion}" if remuneracion else "")
		+ f", por el término de {_cantidad_texto(licencia)} {_periodo_texto(licencia)}, conforme con el Visto y Considerando de la presente."
	)
	return parrafos, articulo_uno


def texto_vigente(licencia):
	"""(parrafos, articulo_uno): el texto editado si existe, si no el calculado."""
	texto = licencia.licenciapermiso_texto_resolucion
	if texto:
		return texto["parrafos"], texto["articulo_uno"]
	return calcular_texto(licencia)


def build_resolucion_licencia_docx(base_docx_file, *, visto, parrafos, articulo_uno):
	doc = Document(base_docx_file)

	add_heading_inline(doc, "VISTO: ", visto)
	add_heading_bloque(doc, "CONSIDERANDO:")
	for parrafo in list(parrafos) + CONSIDERANDOS_FIJOS_FINALES:
		add_considerando(doc, parrafo)

	add_heading_bloque(doc, "EL PRESIDENTE DEL INSTITUTO PROVINCIAL DE DESARROLLO URBANO Y VIVIENDA", jc=WD_ALIGN_PARAGRAPH.CENTER, keep_with_next=True)
	add_heading_bloque(doc, "RESUELVE:", jc=WD_ALIGN_PARAGRAPH.CENTER, before=0, after=0, line=None)

	add_heading_inline(doc, "Artículo 1º: ", articulo_uno, before=240, after=0)
	for numero, texto in enumerate(ARTICULOS_FIJOS, start=2):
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
	parrafos, articulo_uno = texto_vigente(licencia)
	return build_resolucion_licencia_docx(base_docx, visto=visto_texto(licencia), parrafos=parrafos, articulo_uno=articulo_uno)
