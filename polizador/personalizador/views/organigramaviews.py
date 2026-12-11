from django.contrib.auth.decorators import login_required, permission_required
import json

from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse

from personalizador.models import Directorio, Gerencia, Direccion, Departamento


def _mermaid_label(nombre, cuof=None, ungi=None):
	label = nombre.strip().replace('"', "'")
	if cuof:
		label += f"<br/>CUOF: {cuof.strip()}"
	if ungi:
		label += f"<br/>UNGI: {ungi.strip()}"
	return label


def _build_organigrama_mermaid():
	directorios = {d.id: d for d in Directorio.objects.filter(activo=True)}
	gerencias = {g.id: g for g in Gerencia.objects.filter(activo=True)}
	direcciones = {r.id: r for r in Direccion.objects.filter(activo=True).select_related("direccion_gerencia", "direccion_directorio")}
	departamentos = {
		p.id: p for p in Departamento.objects.filter(activo=True).select_related(
			"departamento_direccion", "departamento_gerencia", "departamento_directorio",
		)
	}

	gerencias_by_directorio = {}
	for g in gerencias.values():
		gerencias_by_directorio.setdefault(g.gerencia_directorio_id, []).append(g)

	direcciones_by_gerencia = {}
	direcciones_directas_by_directorio = {}
	for r in direcciones.values():
		if r.direccion_gerencia_id:
			direcciones_by_gerencia.setdefault(r.direccion_gerencia_id, []).append(r)
		elif r.direccion_directorio_id:
			direcciones_directas_by_directorio.setdefault(r.direccion_directorio_id, []).append(r)

	departamentos_by_direccion = {}
	departamentos_by_gerencia = {}
	departamentos_by_directorio = {}
	for p in departamentos.values():
		if p.departamento_direccion_id:
			departamentos_by_direccion.setdefault(p.departamento_direccion_id, []).append(p)
		elif p.departamento_gerencia_id:
			departamentos_by_gerencia.setdefault(p.departamento_gerencia_id, []).append(p)
		elif p.departamento_directorio_id:
			departamentos_by_directorio.setdefault(p.departamento_directorio_id, []).append(p)

	lines = ["flowchart LR"]

	def departamento_lines(indent, p):
		lines.append(
			f'{indent}P{p.id}["{_mermaid_label(p.departamento_nombre, p.departamento_cuof, p.departamento_ungi)}"]'
		)

	# "Vocal 1" y "Vocal 2" quedan arriba y abajo de IPDUV (en vez de a la
	# misma altura que Presidencia) para no cruzarse con las flechas que
	# salen de Presidencia hacia sus gerencias/direcciones. Para lograrlo se
	# los ubica un rango antes que IPDUV (ambos con línea, sin flecha, hacia
	# ROOT); al ser las dos únicas fuentes de esa columna, mermaid las apila
	# verticalmente y centra IPDUV entre ellas.
	vocales = sorted(
		(did for did, d in directorios.items() if d.directorio_nombre.strip().lower() in ("vocal 1", "vocal 2")),
		key=lambda did: directorios[did].directorio_nombre.strip().lower(),
	)

	if len(vocales) == 2:
		vocal1_id, vocal2_id = vocales
		d1, d2 = directorios[vocal1_id], directorios[vocal2_id]
		lines.append(f'    D{vocal1_id}["{_mermaid_label(d1.directorio_nombre, d1.directorio_cuof, d1.directorio_ungi)}"]')
		lines.append('    ROOT(["IPDUV"])')
		lines.append(f'    D{vocal2_id}["{_mermaid_label(d2.directorio_nombre, d2.directorio_cuof, d2.directorio_ungi)}"]')
		lines.append(f"    D{vocal1_id} --- ROOT")
		lines.append(f"    D{vocal2_id} --- ROOT")
	else:
		lines.append('    ROOT(["IPDUV"])')
		vocales = []

	for did, d in directorios.items():
		if did in vocales:
			continue
		lines.append(f'    D{did}["{_mermaid_label(d.directorio_nombre, d.directorio_cuof, d.directorio_ungi)}"]')
		lines.append(f"    ROOT --> D{did}")

	for did in directorios:
		for g in gerencias_by_directorio.get(did, []):
			lines.append(f'    subgraph SG{g.id}[" "]')
			lines.append(f'        G{g.id}["{_mermaid_label(g.gerencia_nombre, g.gerencia_cuof, g.gerencia_ungi)}"]')
			for r in direcciones_by_gerencia.get(g.id, []):
				lines.append(
					f'        R{r.id}("{_mermaid_label(r.direccion_nombre, r.direccion_cuof, r.direccion_ungi)}")'
				)
				lines.append(f"        G{g.id} --> R{r.id}")
				for p in departamentos_by_direccion.get(r.id, []):
					departamento_lines("        ", p)
					lines.append(f"        R{r.id} --> P{p.id}")
			for p in departamentos_by_gerencia.get(g.id, []):
				departamento_lines("        ", p)
				lines.append(f"        G{g.id} --> P{p.id}")
			lines.append("    end")
			lines.append(f"    D{did} --> G{g.id}")

		directas = direcciones_directas_by_directorio.get(did, [])
		if directas:
			lines.append(f'    subgraph SGD{did}["Dependencia directa"]')
			for r in directas:
				lines.append(
					f'        R{r.id}("{_mermaid_label(r.direccion_nombre, r.direccion_cuof, r.direccion_ungi)}")'
				)
				for p in departamentos_by_direccion.get(r.id, []):
					departamento_lines("        ", p)
					lines.append(f"        R{r.id} --> P{p.id}")
			lines.append("    end")
			for r in directas:
				lines.append(f"    D{did} --> R{r.id}")

		for p in departamentos_by_directorio.get(did, []):
			departamento_lines("    ", p)
			lines.append(f"    D{did} --> P{p.id}")

	lines += [
		"    classDef directorio fill:#C98A2D,stroke:#7A5416,color:#1A1005,font-weight:bold;",
		"    classDef gerencia fill:#2F6FB0,stroke:#173A5E,color:#F5F8FA,font-weight:bold;",
		"    classDef direccion fill:#2F8F72,stroke:#175A44,color:#F5FBF8;",
		"    classDef departamento fill:#EDEAE2,stroke:#9C9587,color:#2A2620;",
		"    classDef root fill:#16232E,stroke:#0A1319,color:#EEF3F7,font-weight:bold;",
		"    classDef sg fill:#E4ECF3,stroke:#B9CBDB,color:#16232E,font-weight:bold;",
		"    class ROOT root;",
	]
	if directorios:
		lines.append("    class " + ",".join(f"D{d}" for d in directorios) + " directorio;")
	if gerencias:
		lines.append("    class " + ",".join(f"G{g}" for g in gerencias) + " gerencia;")
	if direcciones:
		lines.append("    class " + ",".join(f"R{r}" for r in direcciones) + " direccion;")
	if departamentos:
		lines.append("    class " + ",".join(f"P{p}" for p in departamentos) + " departamento;")
	if gerencias:
		lines.append("    class " + ",".join(f"SG{g}" for g in gerencias) + " sg;")

	return "\n".join(lines), {
		"directorios": len(directorios),
		"gerencias": len(gerencias),
		"direcciones": len(direcciones),
		"departamentos": len(departamentos),
	}


@login_required
@permission_required("personalizador.view_directorio", raise_exception=True)
def OrganigramaView(request):
	mermaid_source, counts = _build_organigrama_mermaid()
	return render(request, "organigrama.html", {
		"mermaid_source": mermaid_source,
		"counts": counts,
	})


# --- Vista de edicion: arbol + panel por unidad (htmx) ---

def _puede_editar_estructura(user):
	"""Si el árbol permite arrastrar unidades (cada vista igual controla su permiso)."""
	return any(user.has_perm(f"personalizador.change_{m}") for m in ("gerencia", "direccion", "departamento"))


def _unidad_o_404(nivel, pk):
	from personalizador.organigrama import MODELOS_POR_NIVEL

	modelo = MODELOS_POR_NIVEL.get(nivel)
	unidad = modelo.objects.filter(pk=pk).first() if modelo else None
	if unidad is None:
		raise Http404("Unidad inexistente")
	return unidad


def _exigir(request, accion, nivel):
	from personalizador.organigrama import MODELOS_POR_NIVEL

	if not request.user.has_perm(f"personalizador.{accion}_{MODELOS_POR_NIVEL[nivel]._meta.model_name}"):
		raise PermissionDenied


def _niveles_que_puede_agregar(user, unidad):
	from personalizador.organigrama import MODELOS_POR_NIVEL, niveles_inferiores

	return [
		nivel for nivel in niveles_inferiores(unidad.NIVEL)
		if user.has_perm(f"personalizador.add_{MODELOS_POR_NIVEL[nivel]._meta.model_name}")
	]


SESION_CARGA = "organigrama_carga"


def _carga_activa(request):
	"""La carga por instrumento abierta por este usuario en esta sesión, si hay."""
	from personalizador.models import CargaOrganigrama

	pk = request.session.get(SESION_CARGA)
	if not pk:
		return None
	carga = CargaOrganigrama.objects.filter(pk=pk, carga_usuario=request.user, carga_fin__isnull=True).select_related(
		"carga_resolucion", "carga_decreto",
	).first()
	if carga is None:
		request.session.pop(SESION_CARGA, None)
	return carga


def _con_carga(vista):
	"""Las acciones del panel guardadas con una carga por instrumento abierta quedan en
	ella: rigen desde su vigencia y llevan el instrumento como motivo."""
	from functools import wraps

	@wraps(vista)
	def envuelta(request, *args, **kwargs):
		from personalizador.organigrama import en_carga

		carga = _carga_activa(request)
		request.carga_organigrama = carga
		if carga is None or request.method != "POST":
			return vista(request, *args, **kwargs)
		with en_carga(carga):
			return vista(request, *args, **kwargs)
	return envuelta


def _precargar_desde_carga(request, form):
	"""En un formulario nuevo, completa motivo, fechas e instrumento con los de la carga abierta."""
	carga = getattr(request, "carga_organigrama", None)
	if carga is None or form is None or form.is_bound:
		return
	valores = {
		"motivo": str(carga.instrumento)[:100], "fecha": carga.carga_vigencia, "desde": carga.carga_vigencia,
		"resolucion": carga.carga_resolucion_id, "decreto": carga.carga_decreto_id,
	}
	for campo, valor in valores.items():
		# Pisa los valores por defecto (ej. la fecha de hoy): con una carga abierta, rige su vigencia.
		if campo in form.fields and valor:
			form.initial[campo] = valor


def _render_panel(request, unidad, mensaje=None, cambio=False):
	"""Panel de la unidad. Con `cambio`, avisa a la pagina (evento htmx) que recargue el arbol."""
	from personalizador.organigrama import ficha_unidad

	ficha = ficha_unidad(unidad.NIVEL, unidad.pk)
	nivel = unidad.NIVEL
	puede_cambiar = request.user.has_perm(f"personalizador.change_{unidad._meta.model_name}")
	ficha.update({
		"mensaje": mensaje,
		"puede_editar": puede_cambiar,
		"puede_mover": puede_cambiar and nivel != "directorio" and unidad.activo,
		"puede_agregar": unidad.activo and bool(_niveles_que_puede_agregar(request.user, unidad)),
		"puede_designar": unidad.activo and request.user.has_perm("personalizador.add_designacionautoridad"),
		"puede_corregir_designacion": request.user.has_perm("personalizador.change_designacionautoridad"),
		"puede_mover_agentes": unidad.activo and request.user.has_perm("personalizador.change_agente"),
		"puede_reestructurar": unidad.activo and puede_cambiar and request.user.has_perm("personalizador.change_agente"),
	})
	respuesta = render(request, "organigrama/_panel.html", ficha)
	if cambio:
		respuesta["HX-Trigger"] = json.dumps({"organigramaCambiado": {"clave": f"{nivel}-{unidad.pk}"}})
	return respuesta


URL_ACCION = {
	"editar": "personalizador:organigrama-editar-datos",
	"agregar": "personalizador:organigrama-agregar",
	"mover": "personalizador:organigrama-mover",
	"baja": "personalizador:organigrama-baja",
	"reactivar": "personalizador:organigrama-reactivar",
	"designar": "personalizador:organigrama-designar",
	"reestructurar": "personalizador:organigrama-reestructurar",
	"mover-agentes": "personalizador:organigrama-mover-agentes",
}


def _render_accion(request, unidad, titulo, plantilla, contexto):
	"""Formulario de una accion, en el lugar del panel (vuelve al panel al guardar o cancelar)."""
	_precargar_desde_carga(request, contexto.get("form"))
	return render(request, "organigrama/_accion.html", {
		"unidad": unidad, "nivel": unidad.NIVEL, "titulo": titulo, "plantilla": plantilla,
		"url_accion": contexto.pop("url_accion", None) or reverse(URL_ACCION[contexto["accion"]], args=[unidad.NIVEL, unidad.pk]),
		**contexto,
	})


def _errores_de_servicio(form, error):
	for mensaje in error.messages:
		form.add_error(None, mensaje)


@login_required
@permission_required("personalizador.view_directorio", raise_exception=True)
def OrganigramaEditorView(request):
	"""Arbol del organigrama con un panel por unidad, cargado con htmx desde
	OrganigramaUnidadView, donde estan las acciones."""
	from personalizador.organigrama import arbol_organigrama

	from django.utils import timezone

	from personalizador.forms.organigramaforms import DesignarAutoridadForm
	from personalizador.organigrama import inicio_registro_agentes, inicio_registro_organigrama

	incluir_bajas = request.GET.get("bajas") == "1"
	fecha, error_fecha = _fecha_organigrama(request)
	inicio_agentes = inicio_registro_agentes()
	return render(request, "organigrama/editor.html", {
		"raices": arbol_organigrama(incluir_bajas=incluir_bajas, fecha=fecha),
		"incluir_bajas": incluir_bajas,
		"fecha": fecha,
		"error_fecha": error_fecha,
		"fecha_minima": inicio_registro_organigrama(),
		"fecha_maxima": timezone.localdate(),
		"agentes_aproximados": fecha is not None and inicio_agentes is not None and fecha < inicio_agentes,
		"inicio_agentes": inicio_agentes,
		"carga": _carga_activa(request),
		# Una fecha pasada es solo lectura: no se arrastra ni se edita.
		"editable": fecha is None and _puede_editar_estructura(request.user),
		# JS/CSS de django-select2 para los formularios que se cargan en el panel.
		"form_media": DesignarAutoridadForm().media,
	})


def _fecha_organigrama(request):
	"""Fecha pasada pedida con ?fecha=AAAA-MM-DD para ver el organigrama como era ese dia.
	Devuelve (fecha o None, error o None): hoy, una fecha futura o vacia es el organigrama
	actual; una fecha anterior al registro de las unidades no se puede reconstruir."""
	from datetime import date

	from django.utils import timezone

	from personalizador.organigrama import inicio_registro_organigrama

	valor = request.GET.get("fecha")
	if not valor:
		return None, None
	try:
		fecha = date.fromisoformat(valor)
	except ValueError:
		return None, "La fecha no es válida."
	if fecha >= timezone.localdate():
		return None, None
	inicio = inicio_registro_organigrama()
	if inicio is None or fecha < inicio:
		desde = f" (desde el {inicio:%d/%m/%Y})" if inicio else ""
		return None, f"No hay registros del organigrama del {fecha:%d/%m/%Y}: se registra desde que se cargó en el sistema{desde}."
	return fecha, None


@login_required
@permission_required("personalizador.view_directorio", raise_exception=True)
def OrganigramaArbolView(request):
	"""Solo el arbol (fragmento), para recargarlo despues de un cambio."""
	from personalizador.organigrama import arbol_organigrama

	fecha, _error = _fecha_organigrama(request)
	return render(request, "organigrama/_arbol.html", {
		"raices": arbol_organigrama(incluir_bajas=request.GET.get("bajas") == "1", fecha=fecha),
		"fecha": fecha,
		"editable": fecha is None and _puede_editar_estructura(request.user),
	})


@login_required
@permission_required("personalizador.view_directorio", raise_exception=True)
def OrganigramaUnidadView(request, nivel, pk):
	"""Panel (fragmento HTML) con la ficha de una unidad del organigrama; con ?fecha=, como
	era ese dia (solo lectura)."""
	fecha, _error = _fecha_organigrama(request)
	if fecha is None:
		return _render_panel(request, _unidad_o_404(nivel, pk))

	from personalizador.organigrama import NOMBRES_NIVEL, arbol_organigrama, buscar_nodo, inicio_registro_agentes

	unidad = _unidad_o_404(nivel, pk)
	inicio_agentes = inicio_registro_agentes()
	return render(request, "organigrama/_panel_fecha.html", {
		"unidad_actual": unidad,
		"nivel": nivel,
		"nombre_nivel": NOMBRES_NIVEL[nivel],
		"fecha": fecha,
		"nodo": buscar_nodo(arbol_organigrama(incluir_bajas=True, fecha=fecha), f"{nivel}-{pk}"),
		"agentes_aproximados": inicio_agentes is not None and fecha < inicio_agentes,
		"inicio_agentes": inicio_agentes,
	})


@login_required
@permission_required("personalizador.view_directorio", raise_exception=True)
def OrganigramaHistorialView(request, nivel, pk):
	"""Linea de tiempo de la unidad (fragmento), que el panel carga al abrir su seccion."""
	from personalizador.organigrama import historial_unidad

	return render(request, "organigrama/_historial.html", {"eventos": historial_unidad(_unidad_o_404(nivel, pk))})


@login_required
@permission_required("personalizador.view_directorio", raise_exception=True)
def OrganigramaVacantesView(request):
	"""Unidades activas sin autoridad designada (fragmento para el panel); con ?fecha=, a
	esa fecha."""
	from personalizador.organigrama import vacantes

	fecha, _error = _fecha_organigrama(request)
	return render(request, "organigrama/_vacantes.html", {
		"vacantes": vacantes(fecha=fecha),
		"fecha": fecha,
		"puede_designar": fecha is None and request.user.has_perm("personalizador.add_designacionautoridad"),
	})


@login_required
def OrganigramaCargaView(request):
	"""Abre una carga por instrumento (formulario en el panel)."""
	from django.http import HttpResponse

	from personalizador.forms.organigramaforms import CargaOrganigramaForm
	from personalizador.models import CargaOrganigrama
	from personalizador.organigrama import iniciar_carga

	if not _puede_editar_estructura(request.user):
		raise PermissionDenied
	form = CargaOrganigramaForm(request.POST or None, user=request.user)
	if request.method == "POST" and form.is_valid():
		datos = form.cleaned_data
		try:
			carga = iniciar_carga(
				request.user, vigencia=datos["vigencia"], resolucion=datos["resolucion"],
				decreto=datos["decreto"], texto=datos["texto"],
			)
		except ValidationError as e:
			_errores_de_servicio(form, e)
		else:
			request.session[SESION_CARGA] = carga.pk
			# La pagina entera cambia (aviso de la carga en curso): se recarga.
			respuesta = HttpResponse(status=204)
			respuesta["HX-Refresh"] = "true"
			return respuesta
	return render(request, "organigrama/_carga_iniciar.html", {
		"form": form,
		"anteriores": CargaOrganigrama.objects.select_related("carga_resolucion", "carga_decreto", "carga_usuario")[:8],
	})


@login_required
def OrganigramaCargaTerminarView(request):
	"""Cierra la carga abierta y lleva a su resumen."""
	from django.http import HttpResponse
	from django.shortcuts import redirect

	from personalizador.organigrama import terminar_carga

	if request.method != "POST":
		return redirect("personalizador:organigrama-editar")
	carga = _carga_activa(request)
	request.session.pop(SESION_CARGA, None)
	if carga is None:
		return redirect("personalizador:organigrama-editar")
	terminar_carga(carga)
	destino = reverse("personalizador:organigrama-carga-resumen", args=[carga.pk])
	if request.headers.get("HX-Request"):
		respuesta = HttpResponse(status=204)
		respuesta["HX-Redirect"] = destino
		return respuesta
	return redirect(destino)


@login_required
@permission_required("personalizador.view_directorio", raise_exception=True)
def OrganigramaCargaResumenView(request, pk):
	"""Lo cargado con una carga por instrumento, para revisarlo contra el instrumento."""
	from personalizador.models import CargaOrganigrama
	from personalizador.organigrama import resumen_carga

	carga = CargaOrganigrama.objects.filter(pk=pk).select_related("carga_resolucion", "carga_decreto", "carga_usuario").first()
	if carga is None:
		raise Http404("Carga inexistente")
	return render(request, "organigrama/carga_resumen.html", {"carga": carga, **resumen_carga(carga)})


@login_required
@_con_carga
def OrganigramaEditarDatosView(request, nivel, pk):
	from personalizador.forms.organigramaforms import form_datos_unidad

	unidad = _unidad_o_404(nivel, pk)
	_exigir(request, "change", nivel)
	Form = form_datos_unidad(nivel)
	form = Form(request.POST or None, instance=unidad)
	if request.method == "POST" and form.is_valid():
		unidad = form.save(commit=False)
		unidad._change_reason = "Edición de datos desde el organigrama"
		unidad.save()
		return _render_panel(request, unidad, "Datos guardados.", cambio=True)
	return _render_accion(request, unidad, "Editar datos", "organigrama/_form_campos.html", {"form": form, "accion": "editar"})


@login_required
@_con_carga
def OrganigramaAgregarView(request, nivel, pk):
	from personalizador.forms.organigramaforms import AgregarDependienteForm
	from personalizador.organigrama import crear_dependiente

	padre = _unidad_o_404(nivel, pk)
	permitidos = _niveles_que_puede_agregar(request.user, padre)
	if not permitidos:
		raise PermissionDenied
	form = AgregarDependienteForm(request.POST or None, padre=padre, niveles_permitidos=permitidos)
	if request.method == "POST" and form.is_valid():
		try:
			nueva = crear_dependiente(
				padre, form.cleaned_data["nivel"], nombre=form.cleaned_data["nombre"],
				cuof=form.cleaned_data["cuof"], ungi=form.cleaned_data["ungi"],
			)
		except ValidationError as e:
			_errores_de_servicio(form, e)
		else:
			return _render_panel(request, nueva, f"Creada, dependiente de {padre}.", cambio=True)
	return _render_accion(request, padre, "Agregar dependiente", "organigrama/_form_campos.html", {"form": form, "accion": "agregar"})


@login_required
@_con_carga
def OrganigramaMoverView(request, nivel, pk):
	from personalizador.forms.organigramaforms import MoverUnidadForm
	from personalizador.organigrama import impacto_de_mover, mover_unidad, padres_posibles

	unidad = _unidad_o_404(nivel, pk)
	_exigir(request, "change", nivel)
	# ?nuevo_padre=nivel-pk preselecciona el destino (al soltar una unidad sobre otra en el árbol).
	form = MoverUnidadForm(request.POST or None, initial={"nuevo_padre": request.GET.get("nuevo_padre")}, opciones=padres_posibles(unidad))
	if request.method == "POST" and form.is_valid():
		try:
			mover_unidad(unidad, form.cleaned_data["nuevo_padre"], motivo=form.cleaned_data["motivo"])
		except ValidationError as e:
			_errores_de_servicio(form, e)
		else:
			return _render_panel(request, unidad, f"Ahora depende de {form.cleaned_data['nuevo_padre']}.", cambio=True)
	return _render_accion(request, unidad, "Cambiar dependencia", "organigrama/_form_mover.html", {
		"form": form, "accion": "mover", "impacto": impacto_de_mover(unidad), "padre_actual": unidad.unidad_padre(),
	})


@login_required
@_con_carga
def OrganigramaBajaView(request, nivel, pk):
	from personalizador.forms.organigramaforms import BajaUnidadForm
	from personalizador.organigrama import dar_de_baja

	unidad = _unidad_o_404(nivel, pk)
	_exigir(request, "change", nivel)
	bloqueos = unidad.bloqueos_baja() if unidad.activo else []
	form = BajaUnidadForm(request.POST or None)
	if request.method == "POST" and not bloqueos and form.is_valid():
		try:
			dar_de_baja(unidad, fecha=form.cleaned_data["fecha"], motivo=form.cleaned_data["motivo"])
		except ValidationError as e:
			_errores_de_servicio(form, e)
		else:
			return _render_panel(request, unidad, "Unidad dada de baja.", cambio=True)
	return _render_accion(request, unidad, "Dar de baja", "organigrama/_form_baja.html", {
		"form": form, "accion": "baja", "bloqueos": bloqueos, "sin_guardar": bool(bloqueos),
	})


@login_required
@_con_carga
def OrganigramaReactivarView(request, nivel, pk):
	from personalizador.forms.organigramaforms import MotivoForm
	from personalizador.organigrama import reactivar

	unidad = _unidad_o_404(nivel, pk)
	_exigir(request, "change", nivel)
	form = MotivoForm(request.POST or None)
	if request.method == "POST" and form.is_valid():
		try:
			reactivar(unidad, motivo=form.cleaned_data["motivo"])
		except ValidationError as e:
			_errores_de_servicio(form, e)
		else:
			return _render_panel(request, unidad, "Unidad reactivada.", cambio=True)
	return _render_accion(request, unidad, "Reactivar", "organigrama/_form_campos.html", {"form": form, "accion": "reactivar"})


@login_required
@permission_required("personalizador.add_designacionautoridad", raise_exception=True)
@_con_carga
def OrganigramaDesignarView(request, nivel, pk):
	from personalizador.forms.organigramaforms import DesignarAutoridadForm
	from personalizador.models import DesignacionAutoridad
	from personalizador.organigrama import designar_autoridad

	unidad = _unidad_o_404(nivel, pk)
	form = DesignarAutoridadForm(request.POST or None, unidad=unidad, user=request.user)
	if request.method == "POST" and form.is_valid():
		datos = form.cleaned_data
		try:
			designacion = designar_autoridad(
				unidad, datos["agente"], caracter=datos["caracter"], desde=datos["desde"],
				resolucion=datos["resolucion"], decreto=datos["decreto"], observaciones=datos["observaciones"],
			)
		except ValidationError as e:
			_errores_de_servicio(form, e)
		else:
			agente = designacion.designacion_agente
			agente.refresh_from_db()
			mensaje = f"{agente.agente_nombreyapellido} queda a cargo desde {datos['desde']:%d/%m/%Y}."
			oficina = unidad.oficina_principal()
			if datos["caracter"] != DesignacionAutoridad.CARACTER_TITULAR and oficina and agente.cargo_interno_id == oficina.pk:
				mensaje += " Se le cargó la designación temporal en esta unidad."
			return _render_panel(request, unidad, mensaje, cambio=True)
	return _render_accion(request, unidad, "Designar a cargo", "organigrama/_form_designar.html", {
		"form": form, "accion": "designar", "vigente": unidad.designacion_vigente(),
	})


@login_required
@permission_required("personalizador.change_designacionautoridad", raise_exception=True)
def OrganigramaInstrumentoDesignacionView(request, pk):
	from personalizador.forms.organigramaforms import InstrumentoDesignacionForm
	from personalizador.models import DesignacionAutoridad

	designacion = DesignacionAutoridad.objects.filter(pk=pk).first()
	if designacion is None:
		raise Http404("Designación inexistente")
	unidad = designacion.unidad
	form = InstrumentoDesignacionForm(request.POST or None, instance=designacion, user=request.user)
	if request.method == "POST" and form.is_valid():
		designacion = form.save(commit=False)
		designacion._change_reason = "Corrección de instrumento desde el organigrama"
		designacion.save()
		return _render_panel(request, unidad, "Instrumento guardado.")
	return _render_accion(request, unidad, f"Instrumento de la designación de {designacion.designacion_agente.agente_nombreyapellido}", "organigrama/_form_campos.html", {
		"form": form, "accion": "instrumento",
		"url_accion": reverse("personalizador:organigrama-instrumento-designacion", args=[designacion.pk]),
	})


@login_required
@permission_required("personalizador.change_agente", raise_exception=True)
@_con_carga
def OrganigramaMoverAgentesView(request, nivel, pk):
	"""Traslada a otra unidad los agentes elegidos en la lista del panel."""
	from personalizador.forms.organigramaforms import MoverAgentesForm
	from personalizador.models import Agente
	from personalizador.organigrama import mover_agentes, unidades_activas

	origen = _unidad_o_404(nivel, pk)
	opciones = unidades_activas(excluir=[(nivel, origen.pk)])
	if request.method == "POST":
		form = MoverAgentesForm(request.POST, opciones=opciones)
	else:
		# ?destino=nivel-pk preselecciona el destino (al soltar agentes sobre una unidad del árbol).
		form = MoverAgentesForm(initial={"agentes": request.GET.getlist("agentes"), "destino": request.GET.get("destino")}, opciones=opciones)
	if request.method == "POST" and form.is_valid():
		destino = form.cleaned_data["destino"]
		try:
			movidos = mover_agentes(form.cleaned_data["agentes"], destino, motivo=form.cleaned_data["motivo"])
		except ValidationError as e:
			_errores_de_servicio(form, e)
		else:
			return _render_panel(request, origen, f"{len(movidos)} agente(s) trasladado(s) a {destino}.", cambio=True)
	ids = request.POST.getlist("agentes") if request.method == "POST" else request.GET.getlist("agentes")
	elegidos = Agente.objects.filter(pk__in=[i for i in ids if str(i).isdigit()]).order_by("agente_apellidos", "agente_nombres")
	return _render_accion(request, origen, "Trasladar agentes", "organigrama/_form_mover_agentes.html", {
		"form": form, "accion": "mover-agentes", "elegidos": elegidos,
	})


@login_required
@permission_required("personalizador.change_agente", raise_exception=True)
@_con_carga
def OrganigramaReestructurarView(request, nivel, pk):
	"""Fusiona la unidad en otra: le pasa sus agentes y la da de baja."""
	from personalizador.forms.organigramaforms import ReestructurarUnidadForm
	from personalizador.organigrama import agentes_afectados, claves_de_la_rama, reestructurar_unidad, unidades_activas

	origen = _unidad_o_404(nivel, pk)
	_exigir(request, "change", nivel)
	form = ReestructurarUnidadForm(request.POST or None, opciones=unidades_activas(excluir=claves_de_la_rama(origen)))
	if request.method == "POST" and form.is_valid():
		destino = form.cleaned_data["destino"]
		try:
			resultado = reestructurar_unidad(origen, destino, motivo=form.cleaned_data["motivo"], fecha=form.cleaned_data["fecha"])
		except ValidationError as e:
			_errores_de_servicio(form, e)
		else:
			mensaje = (
				f"{origen} absorbida por {destino}: {len(resultado.agentes_movidos)} agente(s) y "
				f"{len(resultado.designaciones_movidas)} designación(es) temporal(es) trasladados."
			)
			for unidad, bloqueos in resultado.unidades_que_siguen_activas:
				mensaje += f" {unidad} sigue activa porque tiene {'; '.join(bloqueos)}."
			return _render_panel(request, destino, mensaje, cambio=True)
	oficinas = list(origen.oficinas_propias().filter(activo=True))
	agentes = list(agentes_afectados(oficinas))
	ids = {o.pk for o in oficinas}
	dependientes = [u for queryset in origen.dependientes_directos() for u in queryset.filter(activo=True)]
	return _render_accion(request, origen, "Reestructurar / fusionar", "organigrama/_form_reestructurar.html", {
		"form": form, "accion": "reestructurar",
		"agentes_habituales": [a for a in agentes if a.oficina_id in ids],
		"agentes_designados": [a for a in agentes if a.cargo_interno_id in ids],
		"dependientes_activos": dependientes,
		"vigente": origen.designacion_vigente(),
	})
