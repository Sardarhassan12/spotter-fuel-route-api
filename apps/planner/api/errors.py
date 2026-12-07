"""The one place where exceptions become RFC 9457 problem+json responses."""

import logging
from typing import Any

from rest_framework import exceptions as drf
from rest_framework.response import Response

from apps.planner import errors
from common.request_context import current_request_id
from providers import errors as provider_errors

logger = logging.getLogger(__name__)

PROBLEM_CONTENT_TYPE = "application/problem+json"

_PROVIDER_PROBLEMS: dict[type[provider_errors.ProviderError], tuple[type[errors.Problem], str]] = {
    provider_errors.NoRoadNearLocation: (
        errors.NoRoadNearLocation,
        "No road was found within 10 km of the start or the finish.",
    ),
    provider_errors.NoRoute: (errors.NoRoute, "No road connects the start and the finish."),
    provider_errors.RouteTooLong: (
        errors.RouteTooLong,
        "The route is longer than the routing provider allows.",
    ),
    provider_errors.RoutingBadResponse: (
        errors.RoutingBadResponse,
        "The routing provider sent an answer that failed validation.",
    ),
    provider_errors.RoutingMisconfigured: (
        errors.RoutingMisconfigured,
        "Routing is temporarily unavailable.",
    ),
    provider_errors.RoutingUnavailable: (
        errors.RoutingUnavailable,
        "The routing provider did not answer; try again shortly.",
    ),
}


def problem_exception_handler(exc: Exception, context: dict[str, Any]) -> Response:
    problem = to_problem(exc)
    body = {
        "type": f"/errors/{problem.code.replace('_', '-')}",
        "title": problem.title,
        "status": problem.status,
        "detail": problem.detail,
        "code": problem.code,
        **problem.extra,
        "request_id": current_request_id(),
    }
    return Response(
        body, status=problem.status, headers=problem.headers, content_type=PROBLEM_CONTENT_TYPE
    )


def to_problem(exc: Exception) -> errors.Problem:
    if isinstance(exc, errors.Problem):
        return exc
    if isinstance(exc, provider_errors.ProviderError):
        return _from_provider(exc)
    if isinstance(exc, drf.ValidationError):
        return errors.ValidationFailed("The request has invalid fields.", errors=exc.detail)
    if isinstance(exc, drf.Throttled):
        return errors.RateLimited(
            "Too many requests; slow down.",
            headers=errors.retry_after(int(getattr(exc, "wait", None) or 1)),
        )
    if isinstance(exc, drf.APIException):
        return _generic(exc)
    logger.exception("unhandled error")
    return errors.Problem("Something went wrong on our side.")


def _from_provider(exc: provider_errors.ProviderError) -> errors.Problem:
    problem_class, detail = next(
        (value for cls, value in _PROVIDER_PROBLEMS.items() if isinstance(exc, cls)),
        (errors.RoutingUnavailable, "Routing failed; try again shortly."),
    )
    if isinstance(exc, provider_errors.RoutingMisconfigured):
        # An operator problem: alert in the logs, keep the client message generic.
        logger.error("routing provider refused our credentials")
    else:
        logger.warning("routing provider error", extra={"error": type(exc).__name__})
    headers = {}
    if isinstance(exc, provider_errors.RoutingUnavailable):
        headers = errors.retry_after(exc.retry_after_seconds)
    return problem_class(detail, headers=headers)


def _generic(exc: drf.APIException) -> errors.Problem:
    """DRF's own errors (404, 405, 415, 401) with stable codes and fixed messages."""
    codes = {
        drf.NotAuthenticated: (401, "invalid_api_key", "A valid X-API-Key header is required."),
        drf.AuthenticationFailed: (401, "invalid_api_key", "A valid X-API-Key header is required."),
        drf.NotFound: (404, "not_found", "Not found."),
        drf.MethodNotAllowed: (405, "method_not_allowed", "Method not allowed."),
        drf.UnsupportedMediaType: (
            415,
            "unsupported_media_type",
            "Send the body as application/json.",
        ),
        drf.NotAcceptable: (406, "not_acceptable", "Only application/json is served."),
        drf.ParseError: (400, "invalid_json", "The body must be UTF-8 JSON."),
    }
    status, code, detail = next(
        (value for cls, value in codes.items() if isinstance(exc, cls)),
        (exc.status_code, "request_error", "The request could not be processed."),
    )
    return errors.HttpProblem(status, code, detail)
