from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from gdu.oapif import api as gdu_oapif, opciones_item_desconocido
from django.contrib.auth import views as auth_views
from django.views.generic.base import TemplateView
from carga.views.inspeccionviews import InspeccionHomeView
from django.contrib.auth.decorators import login_required
from core.views_vincular_ad import PasswordSetBloqueadoView, SinCuentaRedView, VincularADView
from core.views import (
    DashboardChangesView,
    DashboardView,
    FormValidationErrorListView,
    HistorialView,
    KnowledgeBaseIndexView,
    KnowledgeBasePageView,
    KnowledgeBaseSearchView,
    ManagementCommandRunDetailView,
    ManagementCommandRunKillView,
    ManagementCommandRunLogView,
    ManagementCommandsView,
    SchemaDocsView,
    TodoCreateView,
    TodoDeleteView,
    TodoListView,
    TodoStatusUpdateView,
    TodoUpdateView,
    schema_docs_asset,
)

urlpatterns = [
    path("", TemplateView.as_view(template_name="index.html")),
    # Antes del include de allauth: Django resuelve en orden, asi que esta
    # sombrea a account_set_password para los usuarios que ya entran solo
    # por LDAP (ver PasswordSetBloqueadoView). Para el resto delega en la
    # vista original de allauth.
    path("accounts/password/set/", PasswordSetBloqueadoView.as_view(), name="account_set_password"),
    path("accounts/", include('allauth.urls')),
    path("obra/", include("carga.urls")),
    path("viaticos/", include("secretariador.urls")),
    path("personal/", include("personalizador.urls")),
    path("necesidades/", include("necesidades.urls")),
    # OGC API - Features de gdu (edición desde QGIS), antes del include de gdu/
    path("gdu/oapif/collections/<str:collection_id>/items/unknown_id", opciones_item_desconocido),
    path("gdu/oapif/", gdu_oapif.urls),
    path("gdu/", include("gdu.urls")),
    #path("api/", include("api.urls")),
    path("v1/api/", include(("api.urls", "api"), namespace="api-1.0")),
    path('admin/', admin.site.urls),
    path("select2/", include("django_select2.urls")),
    path("home/", InspeccionHomeView.as_view(), name="home"),
    path("historial/<str:app_label>/<str:model_name>/<str:pk>/", HistorialView.as_view(), name="historial"),
    path("cuenta/vincular-red/", VincularADView.as_view(), name="vincular_ad"),
    path("cuenta/sin-cuenta-red/", SinCuentaRedView.as_view(), name="vincular_ad_sin_cuenta"),
    path("administracion/dashboard/", DashboardView.as_view(), name="dashboard"),
    path("administracion/dashboard/cambios/<str:app_label>/", DashboardChangesView.as_view(), name="dashboard_cambios"),
    path("administracion/errores-validacion/", FormValidationErrorListView.as_view(), name="form_validation_errors"),
    path("administracion/schema/", SchemaDocsView.as_view(), name="schema_docs"),
    path("administracion/schema/<path:path>", schema_docs_asset, name="schema_docs_asset"),
    path("administracion/comandos/", ManagementCommandsView.as_view(), name="management_commands"),
    path("administracion/conocimiento/", KnowledgeBaseIndexView.as_view(), name="knowledge_base"),
    # Antes que el <path:page_path> de abajo, que si no se la come.
    path("administracion/conocimiento/buscar/", KnowledgeBaseSearchView.as_view(), name="knowledge_base_search"),
    path(
        "administracion/conocimiento/<path:page_path>/",
        KnowledgeBasePageView.as_view(),
        name="knowledge_base_page",
    ),
    path(
        "administracion/comandos/<int:pk>/",
        ManagementCommandRunDetailView.as_view(),
        name="management_command_run_detail",
    ),
    path(
        "administracion/comandos/<int:pk>/log/",
        ManagementCommandRunLogView.as_view(),
        name="management_command_run_log",
    ),
    path(
        "administracion/comandos/<int:pk>/kill/",
        ManagementCommandRunKillView.as_view(),
        name="management_command_run_kill",
    ),
    path("administracion/tareas/", TodoListView.as_view(), name="todo_list"),
    path("administracion/tareas/nueva/", TodoCreateView.as_view(), name="todo_create"),
    path("administracion/tareas/<int:pk>/editar/", TodoUpdateView.as_view(), name="todo_update"),
    path("administracion/tareas/<int:pk>/eliminar/", TodoDeleteView.as_view(), name="todo_delete"),
    path("administracion/tareas/<int:pk>/estado/", TodoStatusUpdateView.as_view(), name="todo_status_update"),
]
if settings.HIJACK_HABILITADO:
    urlpatterns += [path("hijack/", include("hijack.urls"))]

if settings.DEBUG:
    # Cambia MEDIA_URL y MEDIA_ROOT si debug=True
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

if "debug_toolbar" in settings.INSTALLED_APPS:
    urlpatterns += [path("__debug__/", include("debug_toolbar.urls"))]
