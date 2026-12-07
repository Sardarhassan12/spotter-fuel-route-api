"""Placeholder for the map page; the Leaflet view lands with the route-map branch."""

from django.http import HttpRequest, HttpResponse


def route_map(request: HttpRequest, token: str) -> HttpResponse:
    return HttpResponse(status=501)
