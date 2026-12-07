from django.urls import include, path

from apps.planner.api.views import readyz
from common.health import healthz

urlpatterns = [
    path("", include("apps.planner.urls")),
    path("healthz", healthz, name="healthz"),
    path("readyz", readyz, name="readyz"),
]
