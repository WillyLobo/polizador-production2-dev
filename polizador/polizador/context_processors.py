from carga import models
from django.conf import settings
from django.db.models import Sum, F

def debug_mode(request):
    return {"DEBUG": settings.DEBUG}

def user_groups_processor(request):
    """ Crea un contexto con los grupos del usuario para ser usado en los templates permitiendo verificar permisos por grupo."""
    groups = []
    user = request.user
    if user.is_authenticated:
        groups = list(user.groups.values_list('name',flat = True))
    return {'groups': groups}

def imglinks(request):
    return {
        "detalleimglink" : "<i class='bi bi-search' title='Ver Detalle'></i>",
        "editimglink" : "<i class='bi bi-pencil-square' title='Editar'></i>",
        "pdfimglink" : "<i class='bi bi-filetype-pdf' title='Descargar PDF'></i>",
        "eliminarimglink" : "<i class='bi bi-trash3' title='Eliminar'></i>",
        "nofileimglink" : "<i class='bi bi-file-x' title=''></i>",
        "imprimirimglink" : "<i class='bi bi-printer' title='Imprimir'></i>",
        "agregarimglink" : "<i class='bi bi-clipboard-plus' title='Agregar'></i>",
        }


def licencias_pendientes_resolucion(request):
	"""Cantidad de licencias con N° de Actuación que esperan su Resolución de
	Presidencia, para el contador del menú de RRHH. Solo se consulta para quien
	puede editarlas."""
	user = getattr(request, "user", None)
	if not user or not user.is_authenticated or not user.has_perm("personalizador.change_licenciapermiso"):
		return {}
	from personalizador.models import LicenciaPermiso
	return {"licencias_pendientes_resolucion": LicenciaPermiso.objects.pendientes_de_resolucion().count()}
