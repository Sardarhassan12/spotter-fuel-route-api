from django.urls import path

from apps.planner.api import views

urlpatterns = [
    path("fuel-plans", views.FuelPlanCreateView.as_view(), name="fuel-plan-create"),
    path("fuel-plans/<str:plan_id>", views.FuelPlanDetailView.as_view(), name="fuel-plan-detail"),
]
