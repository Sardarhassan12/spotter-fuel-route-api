"""The Leaflet map page behind a plan's signed map_url."""

from typing import Any

from django.conf import settings
from django.core import signing
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from apps.planner import errors, map_tokens, services
from apps.planner.api.throttles import PlanThrottle


@require_GET
def route_map(request: HttpRequest, token: str) -> HttpResponse:
    """Render the plan, recomputing it on a cache miss under the API's throttle and budget."""
    try:
        payload = map_tokens.read_token(token, settings.PLANNER["MAP_TOKEN_MAX_AGE"])
        trip = services.Trip.from_payload(payload)
    except signing.SignatureExpired:
        return _error(request, errors.MapLinkExpired("This map link has expired."))
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        return _error(request, errors.InvalidMapToken("This map link is not valid."))

    throttle = PlanThrottle()
    # A plain Django view: DRF types want its Request, but the throttle only reads META.
    if not throttle.allow_request(request, None):  # type: ignore[arg-type]
        problem = errors.RateLimited(
            "Too many requests; try again shortly.",
            headers=errors.retry_after(int(throttle.wait() or 1)),
        )
        return _error(request, problem)
    try:
        body = services.plan_for(trip).body
    except errors.NoFeasiblePlan as problem:
        return _page(request, trip, _failed_plan_context(problem), status=422)
    except errors.Problem as problem:
        return _error(request, problem)
    return _page(request, trip, _plan_context(body))


def _plan_context(body: dict[str, Any]) -> dict[str, Any]:
    return {
        "stops": body["fuel_stops"],
        "gaps": body["coverage_gaps"],
        "includes_estimates": body["totals"]["includes_estimates"],
        "distance_miles": body["route"]["distance_miles"],
        "total_fuel_cost": body["totals"]["total_fuel_cost_usd"],
        "purchased_fuel_cost": body["totals"]["purchased_fuel_cost_usd"],
        "attribution": body["attribution"],
        "coordinates": body["route"]["geometry"]["coordinates"],
    }


def _failed_plan_context(problem: errors.NoFeasiblePlan) -> dict[str, Any]:
    return {
        "problem": problem.detail,
        "stops": [],
        "gaps": problem.extra["gaps"],
        "attribution": problem.extra["attribution"],
        "coordinates": problem.extra["route"]["geometry"]["coordinates"],
    }


def _page(
    request: HttpRequest, trip: services.Trip, context: dict[str, Any], status: int = 200
) -> HttpResponse:
    stops = context["stops"]
    map_data = {
        "start": trip.start.label,
        "finish": trip.finish.label,
        "route": context.pop("coordinates"),
        "stops": [_map_stop(stop) for stop in stops],
        "gaps": context["gaps"],
    }
    response = render(
        request,
        "planner/map.html",
        {
            **context,
            "start_label": trip.start.label,
            "finish_label": trip.finish.label,
            "map_data": map_data,
        },
        status=status,
    )
    response["Cache-Control"] = "private, no-store"
    return response


def _map_stop(stop: dict[str, Any]) -> dict[str, Any]:
    common = {
        "sequence": stop["sequence"],
        "lat": stop["map_point"]["lat"],
        "lng": stop["map_point"]["lng"],
        "mile": stop["mile_marker"],
        "gallons": stop["gallons"],
        "price": stop["price_per_gallon"],
        "cost": stop["cost"],
    }
    if stop["kind"] == "estimated":
        nearest = stop["nearest_listed_station"]
        return {
            **common,
            "estimated": True,
            "name": "Unlisted station (estimate)",
            "place": f"priced like {nearest['name']}, {nearest['city']}, {nearest['state']}",
            "distance": 0,
        }
    return {
        **common,
        "estimated": False,
        "name": stop["station"]["name"],
        "place": f"{stop['station']['city']}, {stop['station']['state']}",
        "distance": stop["distance_from_route_miles"],
    }


def _error(request: HttpRequest, problem: errors.Problem) -> HttpResponse:
    response = render(
        request,
        "planner/map_error.html",
        {"title": problem.title, "detail": problem.detail},
        status=problem.status,
    )
    for name, value in problem.headers.items():
        response[name] = value
    response["Cache-Control"] = "no-store"
    return response
