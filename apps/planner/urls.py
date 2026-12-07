from django.urls import include, path

from apps.planner import views

app_name = "planner"

urlpatterns = [
    path("api/v1/", include("apps.planner.api.urls")),
    path("maps/<str:token>", views.route_map, name="map"),
]
