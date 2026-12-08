"""Thin views: validate, call one service, return."""

import re
from typing import Any

from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_safe
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.planner import errors, services
from apps.planner.api.serializers import FuelPlanRequestSerializer
from apps.planner.api.throttles import PlanThrottle
from apps.stations import index as station_index

PLAN_ID = re.compile(r"^fp_[0-9a-f]{24}$")


class FuelPlanCreateView(APIView):
    throttle_classes = [PlanThrottle]

    def post(self, request: Request) -> Response:
        serializer = FuelPlanRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data: dict[str, Any] = serializer.validated_data
        options = data.get("options", {})
        result = services.plan_trip(
            services.PlanRequest(
                start=data["start"],
                finish=data["finish"],
                start_fuel_miles=options.get("start_fuel_miles"),
                corridor_miles=options.get("corridor_miles"),
                strict=options.get("strict", False),
            )
        )
        return Response(
            result.body,
            headers={
                "Server-Timing": result.timer.server_timing_header(),
                "Cache-Control": "no-store",
            },
        )


class FuelPlanDetailView(APIView):
    throttle_classes = [PlanThrottle]

    def get(self, request: Request, plan_id: str) -> Response:
        plan = services.cached_plan(plan_id) if PLAN_ID.match(plan_id) else None
        if plan is None:
            raise errors.PlanNotFound(
                "The plan is not cached any more; POST the same request again to rebuild it."
            )
        return Response(plan, headers={"Cache-Control": "no-store"})


@require_safe
def readyz(request: HttpRequest) -> JsonResponse:
    """Ready once a price batch is current and its station index is in memory."""
    try:
        index = station_index.get_index()
    except station_index.DataNotLoaded:
        return JsonResponse({"status": "not_ready", "reason": "data_not_loaded"}, status=503)
    return JsonResponse(
        {
            "status": "ready",
            "stations": len(index.records),
            "price_batch": index.batch_sha256[:12],
        }
    )
