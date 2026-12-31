from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import ProtectedError, RestrictedError
from ninja import NinjaAPI
from ninja.security import SessionAuth

api = NinjaAPI(
    auth=SessionAuth(),
    docs_decorator=staff_member_required,
    title="Polizador API",
    description="API para el sistema Polizador de gestión de viáticos y obras.",
    version="1.0.0",
    urls_namespace="api-1.0",
)


@api.exception_handler(ProtectedError)
@api.exception_handler(RestrictedError)
def delete_bloqueado(request, exc):
    # on_delete=PROTECT/RESTRICT: el registro tiene dependencias (ej. una Oficina con
    # agentes asignados). 409 con el detalle en vez de un 500.
    objetos = exc.protected_objects if isinstance(exc, ProtectedError) else exc.restricted_objects
    bloqueantes = sorted({str(obj._meta.verbose_name_plural) for obj in objetos})
    return api.create_response(
        request,
        {"detail": f"No se puede eliminar: tiene registros asociados ({', '.join(bloqueantes)}). Reasígnelos o elimínelos primero."},
        status=409,
    )


@api.get("__version__", auth=None)
def get_version(request):
    return {"version": "1.0.0"}


# Each app owns its own Router; mounted here at the API root so URL paths are unchanged.
from api.views.carga_views import router as carga_router
from api.views.secretariador_views import router as secretariador_router
from api.views.personalizador_views import router as personalizador_router
from api.views.select2_views import router as select2_router
from api.views.dashboard_views import router as dashboard_router
from api.views.gdu_views import router as gdu_router
from api.views.core_views import router as core_router

api.add_router("", carga_router)
api.add_router("", secretariador_router)
api.add_router("", personalizador_router)
api.add_router("", select2_router)
api.add_router("", dashboard_router)
api.add_router("", gdu_router)
api.add_router("", core_router)
