"""Problems the API reports with a stable code (RFC 9457 problem details).

Each class is one row of the error table in the README. Messages are written for API
clients and never include raw input, upstream text or internals.
"""

from typing import Any


class Problem(Exception):
    status = 500
    code = "internal_error"
    title = "Internal error"

    def __init__(self, detail: str, *, headers: dict[str, str] | None = None, **extra: Any):
        super().__init__(detail)
        self.detail = detail
        self.headers = headers or {}
        self.extra = extra


class InvalidJson(Problem):
    status, code, title = 400, "invalid_json", "Request body is not valid JSON"


class BodyTooLarge(Problem):
    status, code, title = 413, "body_too_large", "Request body is too large"


class ValidationFailed(Problem):
    status, code, title = 422, "validation_error", "Request failed validation"


class RateLimited(Problem):
    status, code, title = 429, "rate_limited", "Rate limit exceeded"


class HttpProblem(Problem):
    """Framework-level errors (404, 405, 415, 401) with a stable code."""

    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.title = status, code, detail.rstrip(".")


class LocationNotFound(Problem):
    status, code, title = 422, "location_not_found", "Location not found"


class AmbiguousLocation(Problem):
    status, code, title = 422, "ambiguous_location", "Location is ambiguous"


class LocationOutsideUsa(Problem):
    status, code, title = 422, "location_outside_usa", "Location is outside the contiguous USA"


class NoRoadNearLocation(Problem):
    status, code, title = 422, "no_road_near_location", "No road near the location"


class NoRoute(Problem):
    status, code, title = 422, "no_route", "No driving route between the locations"


class RouteTooLong(Problem):
    status, code, title = 422, "route_too_long", "Route is longer than the provider allows"


class RouteLeavesUsa(Problem):
    status, code, title = 422, "route_leaves_usa", "Route leaves the USA"


class InsufficientStartFuel(Problem):
    status, code, title = 422, "insufficient_start_fuel", "Starting fuel cannot reach a station"


class NoFeasiblePlan(Problem):
    status, code, title = 422, "no_feasible_plan", "No safe fuel plan on this route"


class RoutingBadResponse(Problem):
    status, code, title = 502, "routing_bad_response", "Routing provider sent an invalid answer"


class RoutingUnavailable(Problem):
    status, code, title = 503, "routing_unavailable", "Routing provider is unavailable"


class UpstreamBudgetExhausted(Problem):
    status, code, title = 503, "upstream_budget_exhausted", "Routing budget is used up for now"


class RoutingMisconfigured(Problem):
    status, code, title = 503, "routing_misconfigured", "Routing is not available"


class DataNotLoaded(Problem):
    status, code, title = 503, "data_not_loaded", "Fuel prices are not loaded"


class PlanNotFound(Problem):
    status, code, title = 404, "plan_not_found", "Plan not found or expired"


class InvalidMapToken(Problem):
    status, code, title = 400, "invalid_map_token", "Map link is invalid"


class MapLinkExpired(Problem):
    status, code, title = 410, "map_link_expired", "Map link has expired"


def retry_after(seconds: int) -> dict[str, str]:
    return {"Retry-After": str(max(1, int(seconds)))}
